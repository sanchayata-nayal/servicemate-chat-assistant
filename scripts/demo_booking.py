
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory

from servicemate.office_policy import next_booking_day
from servicemate.schemas.actions import (
    BookingInput,
    SessionContext
)

from servicemate.tools.database import (
    initialize_database,
    get_connection
)

from servicemate.tools.confirmation import (
    record_confirmed_booking
)

from servicemate.tools.booking import book_room


def main(db_path):

    initialize_database(db_path)

    tomorrow = next_booking_day(datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date())

    session = SessionContext(
        employee_id="EMP101"
    )

    request = BookingInput(
        action_id=uuid4(),
        room_name="Kaveri",
        booking_date=tomorrow,
        start_time="11:00",
        duration_hours=1,
        capacity=8,
        equipment=["Projector"]
    )

    print("\nPROPOSED BOOKING")
    print(request.model_dump_json(indent=2))

    # Attempt without confirmation
    print("\nTEST 1: Unconfirmed booking")

    result = book_room(
        request,
        session,
        db_path
    )

    print(result.model_dump_json(indent=2))

    # Explicit confirmation
    answer = input(
        "\nConfirm this exact booking? (yes/no): "
    ).strip().lower()

    if answer != "yes":

        print("Booking cancelled by user.")
        return

    record_confirmed_booking(
        request,
        session,
        db_path
    )

    print("\nTEST 2: Confirmed booking")

    first = book_room(
        request,
        session,
        db_path
    )

    print(first.model_dump_json(indent=2))

    print("\nTEST 3: Replay same action")

    second = book_room(
        request,
        session,
        db_path
    )

    print(second.model_dump_json(indent=2))

    conn = get_connection(db_path)

    try:

        booking_count = conn.execute(
            "SELECT COUNT(*) FROM bookings"
        ).fetchone()[0]

        receipt_count = conn.execute(
            "SELECT COUNT(*) FROM action_receipts"
        ).fetchone()[0]

        print("\nDATABASE VERIFICATION")
        print("Total bookings:", booking_count)
        print("Total receipts:", receipt_count)

    finally:

        conn.close()


if __name__ == "__main__":

    with TemporaryDirectory() as folder:

        db_path = Path(folder) / "demo.db"

        main(db_path)
