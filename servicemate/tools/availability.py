
import sqlite3

from datetime import datetime
from zoneinfo import ZoneInfo

from pydantic import ValidationError

from servicemate.office_policy import next_booking_day
from servicemate.schemas.actions import (
    AvailabilityInput,
    ToolResult,
    ToolStatus
)

from servicemate.tools.database import (
    get_connection
)


def check_availability(request, db_path=None):

    # Step 1: Validate before accessing SQLite
    try:
        request = AvailabilityInput.model_validate(
            request
        )

    except ValidationError as error:

        return ToolResult(
            status=ToolStatus.INVALID_INPUT,
            message="Invalid availability request.",
            data={
                "errors": [
                    {
                        "field": ".".join(
                            map(str, item["loc"])
                        ),
                        "message": item["msg"]
                    }
                    for item in error.errors()
                ]
            }
        )

    # Step 2: Convert values to database format
    booking_date = request.booking_date.isoformat()

    start_time = request.start_time.strftime(
        "%H:%M"
    )

    end_time = request.end_time.strftime(
        "%H:%M"
    )

    required_equipment = set(
        request.equipment
    )

    conn = None

    try:

        # Step 3: Connect to SQLite
        conn = get_connection(db_path)

        # Step 4: Validate requested room existence
        if request.room_name:

            existing_room = conn.execute("""
                SELECT room_id
                FROM rooms
                WHERE room_name = ? COLLATE NOCASE
            """, (
                request.room_name,
            )).fetchone()

            if existing_room is None:

                return ToolResult(
                    status=ToolStatus.INVALID_INPUT,
                    message="Requested room does not exist."
                )

        # Step 5: Build availability query
        query = """
            SELECT r.*
            FROM rooms r

            WHERE r.status = 'AVAILABLE'

              AND r.capacity >= ?

              AND NOT EXISTS (
                  SELECT 1
                  FROM bookings b

                  WHERE b.room_id = r.room_id

                    AND b.booking_date = ?

                    AND b.status = 'CONFIRMED'

                    AND b.start_time < ?

                    AND b.end_time > ?
              )
        """

        params = [
            request.capacity,
            booking_date,
            end_time,
            start_time
        ]

        # Step 6: Optional named-room filtering
        if request.room_name:

            query += """
                AND r.room_name = ? COLLATE NOCASE
            """

            params.append(
                request.room_name
            )

        # Step 7: Consistent room ordering
        query += """
            ORDER BY r.capacity, r.room_id
        """

        rows = conn.execute(
            query,
            params
        ).fetchall()

        # Step 8: Check required equipment
        candidates = []

        for row in rows:

            room = dict(row)

            available_equipment = {
                item.strip().casefold()

                for item in room["equipment"].split(",")

                if item.strip()
            }

            if required_equipment.issubset(
                available_equipment
            ):

                candidates.append(room)

        # Step 9: Return structured result
        return ToolResult(
            status=ToolStatus.SUCCESS,

            message=(
                f"{len(candidates)} suitable rooms found."
                if candidates
                else "No suitable rooms available."
            ),

            data={
                "booking_date": booking_date,
                "start_time": start_time,
                "end_time": end_time,
                "count": len(candidates),
                "rooms": candidates
            }
        )

    except sqlite3.OperationalError as error:

        # Retryable database contention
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

        # Unexpected schema or configuration errors
        # must not be silently treated as transient.
        raise

    finally:

        if conn is not None:
            conn.close()


if __name__ == "__main__":

    tomorrow = next_booking_day(datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date())

    request = {
        "booking_date": tomorrow,
        "start_time": "11:00",
        "duration_hours": 2,
        "capacity": 8,
        "equipment": ["Projector"]
    }

    result = check_availability(request)

    print(
        result.model_dump_json(indent=2)
    )
