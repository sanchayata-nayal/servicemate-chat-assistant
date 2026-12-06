
import sqlite3

from uuid import uuid4

from pydantic import ValidationError

from servicemate.schemas.actions import (
    BookingInput,
    SessionContext,
    ToolResult,
    ToolStatus
)

from servicemate.tools.database import get_connection

from servicemate.tools.confirmation import payload_hash


def book_room(
    request,
    session: SessionContext,
    db_path=None
):

    # Step 1: Validate booking input
    try:

        if isinstance(request, BookingInput):
            request = request.model_dump()

        request = BookingInput.model_validate(request)

    except ValidationError:

        return ToolResult(
            status=ToolStatus.INVALID_INPUT,
            message="Invalid booking request."
        )

    # Step 2: Require trusted session context
    if not isinstance(session, SessionContext):

        return ToolResult(
            status=ToolStatus.PERMISSION_DENIED,
            message="Trusted employee session required."
        )

    action_id = str(request.action_id)

    fingerprint = payload_hash(request)

    conn = None

    try:

        conn = get_connection(db_path)

        # Step 3: Start protected write transaction
        conn.execute("BEGIN IMMEDIATE")

        # Step 4: Verify saved user confirmation
        approval = conn.execute("""
            SELECT *
            FROM approved_actions
            WHERE action_id = ?
        """, (
            action_id,
        )).fetchone()

        if (
            approval is None
            or approval["employee_id"] != session.employee_id
            or approval["tool_name"] != "book_room"
            or approval["payload_hash"] != fingerprint
        ):

            conn.rollback()

            return ToolResult(
                status=ToolStatus.PERMISSION_DENIED,
                message="Booking is not correctly approved."
            )

        # Step 5: Check whether this action already succeeded
        receipt = conn.execute("""
            SELECT *
            FROM action_receipts
            WHERE action_id = ?
        """, (
            action_id,
        )).fetchone()

        if receipt is not None:

            if (
                receipt["employee_id"] != session.employee_id
                or receipt["tool_name"] != "book_room"
                or receipt["payload_hash"] != fingerprint
            ):

                conn.rollback()

                return ToolResult(
                    status=ToolStatus.PERMISSION_DENIED,
                    message="Action receipt does not match."
                )

            result = ToolResult.model_validate_json(
                receipt["result_json"]
            )

            conn.commit()

            return result

        # Step 6: Retrieve requested room
        room = conn.execute("""
            SELECT *
            FROM rooms
            WHERE room_name = ? COLLATE NOCASE
        """, (
            request.room_name,
        )).fetchone()

        if room is None:

            conn.rollback()

            return ToolResult(
                status=ToolStatus.INVALID_INPUT,
                message="Requested room does not exist."
            )

        # Step 7: Recheck room status and capacity
        if (
            room["status"] != "AVAILABLE"
            or room["capacity"] < request.capacity
        ):

            conn.rollback()

            return ToolResult(
                status=ToolStatus.CONFLICT,
                message="Room no longer satisfies requirements."
            )

        # Step 8: Recheck equipment
        available_equipment = {
            item.strip().casefold()
            for item in room["equipment"].split(",")
        }

        if not set(request.equipment).issubset(
            available_equipment
        ):

            conn.rollback()

            return ToolResult(
                status=ToolStatus.CONFLICT,
                message="Required equipment is unavailable."
            )

        booking_date = request.booking_date.isoformat()

        start_time = request.start_time.strftime("%H:%M")

        end_time = request.end_time.strftime("%H:%M")

        # Step 9: Recheck booking conflicts
        conflict = conn.execute("""
            SELECT booking_id
            FROM bookings

            WHERE room_id = ?
              AND booking_date = ?
              AND status = 'CONFIRMED'
              AND start_time < ?
              AND end_time > ?

            LIMIT 1
        """, (
            room["room_id"],
            booking_date,
            end_time,
            start_time
        )).fetchone()

        if conflict is not None:

            conn.rollback()

            return ToolResult(
                status=ToolStatus.CONFLICT,
                message="Room is already booked for this slot."
            )

        # Step 10: Generate unique booking ID
        booking_id = "BK-" + uuid4().hex

        # Step 11: Insert the actual booking
        # Older Vamsi demo databases predate the shared attendee column.
        if "attendees" not in {column["name"] for column in conn.execute("PRAGMA table_info(bookings)")}:
            conn.execute("ALTER TABLE bookings ADD COLUMN attendees INTEGER NOT NULL DEFAULT 1 CHECK (attendees >= 1)")
        conn.execute("""
            INSERT INTO bookings (
                booking_id,
                employee_id,
                room_id,
                booking_date,
                start_time,
                end_time,
                status,
                attendees
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            booking_id,
            session.employee_id,
            room["room_id"],
            booking_date,
            start_time,
            end_time,
            "CONFIRMED",
            request.capacity,
        ))

        # Step 12: Prepare successful result
        result = ToolResult(
            status=ToolStatus.SUCCESS,
            message="Room booked successfully.",
            data={
                "booking_id": booking_id,
                "action_id": action_id,
                "employee_id": session.employee_id,
                "room_name": room["room_name"],
                "booking_date": booking_date,
                "start_time": start_time,
                "end_time": end_time
            }
        )

        # Step 13: Save the action receipt
        conn.execute("""
            INSERT INTO action_receipts (
                action_id,
                employee_id,
                tool_name,
                payload_hash,
                result_json
            )
            VALUES (?, ?, ?, ?, ?)
        """, (
            action_id,
            session.employee_id,
            "book_room",
            fingerprint,
            result.model_dump_json()
        ))

        # Step 14: Commit both records together
        conn.commit()

        return result

    except sqlite3.OperationalError as error:

        if conn is not None:
            conn.rollback()

        error_code = getattr(
            error, "sqlite_errorcode", None
        )

        if error_code is not None and (
            error_code & 0xFF
        ) in (
            sqlite3.SQLITE_BUSY,
            sqlite3.SQLITE_LOCKED
        ):

            return ToolResult(
                status=ToolStatus.TEMPORARY_FAILURE,
                message="Database is temporarily busy."
            )

        raise

    except Exception:

        if conn is not None:
            conn.rollback()

        raise

    finally:

        if conn is not None:
            conn.close()
