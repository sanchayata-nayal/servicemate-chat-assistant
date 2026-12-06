
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4
from pathlib import Path
from tempfile import TemporaryDirectory

from servicemate.office_policy import next_booking_day
from servicemate.schemas.actions import (
    BookingInput,
    CancellationInput,
    MaintenanceInput,
    SessionContext,
    ToolStatus
)

from servicemate.tools.database import (
    initialize_database,
    get_connection
)

from servicemate.tools.confirmation import (
    record_confirmed_booking,
    record_confirmed_cancellation,
    record_confirmed_maintenance
)

from servicemate.tools.booking import book_room

from servicemate.tools.cancellation import (
    cancel_booking
)

from servicemate.tools.maintenance import (
    raise_maintenance_ticket
)

from servicemate.tools.availability import (
    check_availability
)


def show_result(title, result):

    print("\n" + "=" * 60)
    print(title)
    print("=" * 60)

    print(result.model_dump_json(indent=2))


def main(db_path):

    initialize_database(db_path)

    tomorrow = next_booking_day(datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date())

    owner = SessionContext(
        employee_id="EMP101"
    )

    other_employee = SessionContext(
        employee_id="EMP102"
    )

    # Create booking proposal
    booking_request = BookingInput(
        action_id=uuid4(),
        room_name="Kaveri",
        booking_date=tomorrow,
        start_time="11:00",
        duration_hours=1,
        capacity=8,
        equipment=["Projector"]
    )

    print("\nBOOKING PROPOSAL")
    print(booking_request.model_dump_json(indent=2))

    if input("Confirm booking? (yes/no): ").strip().lower() != "yes":
        return

    record_confirmed_booking(
        booking_request,
        owner,
        db_path
    )

    booking = book_room(
        booking_request,
        owner,
        db_path
    )

    show_result("TEST 1: CREATE BOOKING", booking)

    assert booking.status == ToolStatus.SUCCESS

    booking_id = booking.data["booking_id"]

    # Simulate another employee approving
    # an attempted cancellation of this booking
    unauthorized_request = CancellationInput(
        action_id=uuid4(),
        booking_id=booking_id
    )

    record_confirmed_cancellation(
        unauthorized_request,
        other_employee,
        db_path
    )

    denied = cancel_booking(
        unauthorized_request,
        other_employee,
        db_path
    )

    show_result(
        "TEST 2: UNAUTHORIZED CANCELLATION",
        denied
    )

    assert denied.status == ToolStatus.PERMISSION_DENIED

    # Owner's cancellation proposal
    cancellation_request = CancellationInput(
        action_id=uuid4(),
        booking_id=booking_id
    )

    print("\nCANCELLATION PROPOSAL")
    print(cancellation_request.model_dump_json(indent=2))

    if input("Confirm cancellation? (yes/no): ").strip().lower() != "yes":
        return

    record_confirmed_cancellation(
        cancellation_request,
        owner,
        db_path
    )

    cancelled = cancel_booking(
        cancellation_request,
        owner,
        db_path
    )

    show_result(
        "TEST 3: OWNER CANCELLATION",
        cancelled
    )

    assert cancelled.status == ToolStatus.SUCCESS

    # Replay cancellation
    replay = cancel_booking(
        cancellation_request,
        owner,
        db_path
    )

    show_result(
        "TEST 4: CANCELLATION REPLAY",
        replay
    )

    assert replay == cancelled

    # Check released room
    availability = check_availability(
        {
            "room_name": "Kaveri",
            "booking_date": tomorrow,
            "start_time": "11:00",
            "duration_hours": 1,
            "capacity": 8
        },
        db_path
    )

    show_result(
        "TEST 5: ROOM AVAILABLE AGAIN",
        availability
    )

    assert availability.data["count"] == 1

    # Maintenance proposal
    maintenance_request = MaintenanceInput(
        action_id=uuid4(),
        room_name="Kaveri",
        issue="Projector is not working."
    )

    print("\nMAINTENANCE PROPOSAL")
    print(maintenance_request.model_dump_json(indent=2))

    if input("Confirm ticket? (yes/no): ").strip().lower() != "yes":
        return

    record_confirmed_maintenance(
        maintenance_request,
        owner,
        db_path
    )

    ticket = raise_maintenance_ticket(
        maintenance_request,
        owner,
        db_path
    )

    show_result(
        "TEST 6: MAINTENANCE TICKET",
        ticket
    )

    assert ticket.status == ToolStatus.SUCCESS

    # Replay maintenance request
    ticket_replay = raise_maintenance_ticket(
        maintenance_request,
        owner,
        db_path
    )

    show_result(
        "TEST 7: MAINTENANCE REPLAY",
        ticket_replay
    )

    assert ticket_replay == ticket

    # Verify final database
    conn = get_connection(db_path)

    try:

        print("\nFINAL DATABASE VERIFICATION")

        bookings = conn.execute("""
            SELECT booking_id, employee_id, status
            FROM bookings
        """).fetchall()

        tickets = conn.execute("""
            SELECT ticket_id, employee_id, issue, status
            FROM maintenance_tickets
        """).fetchall()

        receipts = conn.execute("""
            SELECT action_id, tool_name
            FROM action_receipts
        """).fetchall()

        print("\nBookings:")

        for row in bookings:
            print(dict(row))

        print("\nMaintenance tickets:")

        for row in tickets:
            print(dict(row))

        print("\nAction receipts:")

        for row in receipts:
            print(dict(row))

        print("\nTotal bookings:", len(bookings))
        print("Total tickets:", len(tickets))
        print("Total receipts:", len(receipts))

        assert len(bookings) == 1
        assert bookings[0]["status"] == "CANCELLED"

        assert len(tickets) == 1
        assert len(receipts) == 3

        print("\nVA04 DEMONSTRATION PASSED")

    finally:

        conn.close()


if __name__ == "__main__":

    with TemporaryDirectory() as folder:

        db_path = Path(folder) / "va04_demo.db"

        main(db_path)
