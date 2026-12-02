
import os
import re
import sqlite3
import tempfile

from pathlib import Path

from datetime import (
    date,
    time,
    datetime,
    timezone
)

from zoneinfo import ZoneInfo

from icalendar import Calendar, Event

from servicemate.schemas.actions import (
    ToolResult,
    ToolStatus
)

from servicemate.tools.database import (
    get_connection
)

from servicemate.tools.recovery import (
    reconcile_booking
)


# ==========================================
# CONFIGURATION
# ==========================================

BASE_DIR = Path(__file__).resolve().parents[2]

EXPORT_DIR = BASE_DIR / "exports"

OFFICE_TIMEZONE = ZoneInfo("Asia/Kolkata")


# ==========================================
# VA07 - TIMEZONE CONVERSION
# ==========================================

def convert_ist_to_utc(booking_date, booking_time):

    parsed_date = date.fromisoformat(
        str(booking_date)
    )

    parsed_time = time.fromisoformat(
        str(booking_time)
    )

    if parsed_time.tzinfo is not None:

        raise ValueError(
            "Database time must be local office time."
        )

    local_datetime = datetime.combine(
        parsed_date,
        parsed_time,
        tzinfo=OFFICE_TIMEZONE
    )

    return local_datetime.astimezone(
        timezone.utc
    )


# ==========================================
# VA07 - STABLE EVENT ID
# ==========================================

def generate_event_uid(booking_id):

    return (
        f"booking-{booking_id}"
        "@servicemate.local"
    )


# ==========================================
# VA07 - SAFE FILENAME
# ==========================================

def generate_filename(booking_id):

    booking_id = str(booking_id)

    if not re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}",
        booking_id
    ):

        raise ValueError(
            "Invalid booking identifier."
        )

    return f"booking_{booking_id}.ics"


# ==========================================
# VA07 - READ COMMITTED BOOKING
# ==========================================

def get_committed_booking(
    booking_id,
    employee_id,
    db_path=None
):

    conn = get_connection(db_path)

    try:

        conn.execute(
            "PRAGMA query_only = ON"
        )

        booking = conn.execute(
            """
            SELECT
                b.booking_id,
                b.employee_id,
                b.booking_date,
                b.start_time,
                b.end_time,
                b.status,
                r.room_name,
                r.floor,
                r.capacity,
                r.equipment

            FROM bookings b

            JOIN rooms r
                ON b.room_id = r.room_id

            WHERE b.booking_id = ?
              AND b.employee_id = ?
            """,
            (
                str(booking_id),
                employee_id
            )
        ).fetchone()

        if booking is None:

            return None

        return dict(booking)

    finally:

        conn.close()


# ==========================================
# VA07 - BUILD ICALENDAR DOCUMENT
# ==========================================

def build_calendar(booking):

    if booking["status"] != "CONFIRMED":

        raise ValueError(
            "Only confirmed bookings can be exported."
        )

    start_utc = convert_ist_to_utc(
        booking["booking_date"],
        booking["start_time"]
    )

    end_utc = convert_ist_to_utc(
        booking["booking_date"],
        booking["end_time"]
    )

    if end_utc <= start_utc:

        raise ValueError(
            "Meeting end must be after meeting start."
        )

    # Create calendar container.
    calendar = Calendar()

    calendar.add(
        "prodid",
        "-//ServiceMate Group 111//Calendar Export//EN"
    )

    calendar.add(
        "version",
        "2.0"
    )

    calendar.add(
        "calscale",
        "GREGORIAN"
    )

    # Create calendar event.
    event = Event()

    event.add(
        "uid",
        generate_event_uid(
            booking["booking_id"]
        )
    )

    event.add(
        "dtstamp",
        datetime.now(timezone.utc)
    )

    event.add(
        "dtstart",
        start_utc
    )

    event.add(
        "dtend",
        end_utc
    )

    event.add(
        "summary",
        f"Meeting room booking - {booking['room_name']}"
    )

    event.add(
        "location",
        (
            f"{booking['room_name']}, "
            f"Floor {booking['floor']}"
        )
    )

    description = (
        "ServiceMate - Group 111\n"
        f"Booking ID: {booking['booking_id']}\n"
        f"Room: {booking['room_name']}\n"
        f"Floor: {booking['floor']}\n"
        f"Room capacity: {booking['capacity']}\n"
        f"Equipment: {booking['equipment']}\n"
        "Booking status: CONFIRMED"
    )

    event.add(
        "description",
        description
    )

    event.add(
        "status",
        "CONFIRMED"
    )

    event.add(
        "transp",
        "OPAQUE"
    )

    event.add(
        "class",
        "PRIVATE"
    )

    calendar.add_component(event)

    return calendar


# ==========================================
# VA07 - ATOMIC FILE SAVE
# ==========================================

def save_calendar_file(
    calendar,
    booking_id,
    export_dir=None
):

    directory = Path(
        export_dir
        if export_dir is not None
        else EXPORT_DIR
    )

    filename = generate_filename(
        booking_id
    )

    directory.mkdir(
        parents=True,
        exist_ok=True
    )

    destination = directory / filename

    temporary_path = None

    try:

        # Write to a temporary file first.
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=directory,
            suffix=".tmp",
            delete=False
        ) as temporary_file:

            temporary_path = Path(
                temporary_file.name
            )

            temporary_file.write(
                calendar.to_ical()
            )

        # Replace destination only after
        # the complete file has been written.
        os.replace(
            temporary_path,
            destination
        )

        return destination.resolve()

    finally:

        if (
            temporary_path is not None
            and temporary_path.exists()
        ):

            temporary_path.unlink()


# ==========================================
# VA07 - MAIN CALENDAR EXPORT TOOL
# ==========================================

def export_booking_calendar(
    booking_result,
    request,
    session,
    approved_payload_hash,
    db_path=None,
    export_dir=None
):

    # 1. Reject unsuccessful booking outcomes.
    if booking_result.status != ToolStatus.SUCCESS:

        return ToolResult(
            status=booking_result.status,

            message=(
                "Calendar export unavailable because "
                "the booking was not successfully verified."
            ),

            data={
                "exported": False
            }
        )

    # 2. Independently verify action receipt.
    verified = reconcile_booking(
        request,
        session,
        approved_payload_hash,
        db_path
    )

    if verified.status != ToolStatus.SUCCESS:

        return ToolResult(
            status=verified.status,

            message=(
                "Calendar export rejected because "
                "the booking could not be verified."
            ),

            data={
                "exported": False
            }
        )

    # 3. Obtain verified booking identifier.
    booking_id = verified.data.get(
        "booking_id"
    )

    if (
        not booking_id
        or booking_result.data.get("booking_id")
        != booking_id
    ):

        return ToolResult(
            status=ToolStatus.INVALID_INPUT,

            message=(
                "Booking result does not match "
                "the verified action receipt."
            ),

            data={
                "exported": False
            }
        )

    try:

        # 4. Read actual committed booking.
        booking = get_committed_booking(
            booking_id,
            session.employee_id,
            db_path
        )

        if booking is None:

            return ToolResult(
                status=ToolStatus.UNCERTAIN,

                message=(
                    "Committed booking could not "
                    "be located."
                ),

                data={
                    "exported": False
                }
            )

        # 5. Check current booking status.
        if booking["status"] != "CONFIRMED":

            return ToolResult(
                status=ToolStatus.CONFLICT,

                message=(
                    "The booking is no longer active. "
                    "Calendar export is unavailable."
                ),

                data={
                    "exported": False
                }
            )

        # 6. Recheck approved room and time.
        expected_start = request.start_time.strftime(
            "%H:%M"
        )

        expected_end = request.end_time.strftime(
            "%H:%M"
        )

        if (
            booking["room_name"].casefold()
            != request.room_name.casefold()

            or booking["booking_date"]
            != request.booking_date.isoformat()

            or booking["start_time"]
            not in (
                expected_start,
                expected_start + ":00"
            )

            or booking["end_time"]
            not in (
                expected_end,
                expected_end + ":00"
            )
        ):

            return ToolResult(
                status=ToolStatus.UNCERTAIN,

                message=(
                    "Committed booking details "
                    "could not be verified."
                ),

                data={
                    "exported": False
                }
            )

        # 7. Build calendar document.
        calendar = build_calendar(
            booking
        )

        # 8. Save calendar file.
        file_path = save_calendar_file(
            calendar,
            booking_id,
            export_dir
        )

        # 9. Return structured success.
        return ToolResult(
            status=ToolStatus.SUCCESS,

            message=(
                "Calendar file generated successfully."
            ),

            data={
                "exported": True,

                "verified": True,

                "booking_id": booking_id,

                "action_id": str(
                    request.action_id
                ),

                "room_name":
                    booking["room_name"],

                "booking_date":
                    booking["booking_date"],

                "start_time":
                    booking["start_time"],

                "end_time":
                    booking["end_time"],

                "calendar_uid":
                    generate_event_uid(
                        booking_id
                    ),

                "file_name":
                    file_path.name,

                "file_path":
                    str(file_path),

                "mime_type":
                    "text/calendar"
            }
        )

    except (
        sqlite3.Error,
        OSError
    ):

        return ToolResult(
            status=ToolStatus.TEMPORARY_FAILURE,

            message=(
                "Calendar export could not be completed. "
                "Your booking has not been modified."
            ),

            data={
                "exported": False
            }
        )

    except (
        ValueError,
        KeyError,
        TypeError
    ):

        return ToolResult(
            status=ToolStatus.UNCERTAIN,

            message=(
                "Calendar export rejected because "
                "stored booking details are invalid."
            ),

            data={
                "exported": False
            }
        )
