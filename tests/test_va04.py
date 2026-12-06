
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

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


# ==========================================
# TEST FIXTURES
# ==========================================

@pytest.fixture
def db_path(tmp_path):

    path = tmp_path / "va04_test.db"

    initialize_database(path)

    return path


@pytest.fixture
def owner():

    return SessionContext(
        employee_id="EMP101"
    )


@pytest.fixture
def other_employee():

    return SessionContext(
        employee_id="EMP102"
    )


@pytest.fixture
def tomorrow():

    return next_booking_day(datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date())


@pytest.fixture
def existing_booking(db_path, owner, tomorrow):

    request = BookingInput(
        action_id=uuid4(),
        room_name="Kaveri",
        booking_date=tomorrow,
        start_time="11:00",
        duration_hours=1,
        capacity=8,
        equipment=["Projector"]
    )

    record_confirmed_booking(
        request, owner, db_path
    )

    result = book_room(
        request, owner, db_path
    )

    assert result.status == ToolStatus.SUCCESS

    return result.data["booking_id"]


def count_rows(db_path, table):

    assert table in (
        "bookings",
        "maintenance_tickets",
        "action_receipts"
    )

    conn = get_connection(db_path)

    try:

        return conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

    finally:

        conn.close()


def booking_status(db_path, booking_id):

    conn = get_connection(db_path)

    try:

        row = conn.execute("""
            SELECT status
            FROM bookings
            WHERE booking_id = ?
        """, (booking_id,)).fetchone()

        return row["status"]

    finally:

        conn.close()


def make_cancellation(booking_id):

    return CancellationInput(
        action_id=uuid4(),
        booking_id=booking_id
    )


def make_ticket():

    return MaintenanceInput(
        action_id=uuid4(),
        room_name="Kaveri",
        issue="Projector is not working."
    )


# ==========================================
# CANCELLATION TESTS
# ==========================================

# TEST 1: Owner cancellation
def test_owner_cancellation(
    db_path, owner, existing_booking
):

    request = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        request, owner, db_path
    )

    result = cancel_booking(
        request, owner, db_path
    )

    assert result.status == ToolStatus.SUCCESS

    assert booking_status(
        db_path, existing_booking
    ) == "CANCELLED"

    assert count_rows(db_path, "bookings") == 1

    assert count_rows(
        db_path, "action_receipts"
    ) == 2


# TEST 2: Non-owner cancellation
def test_non_owner_cancellation(
    db_path, other_employee, existing_booking
):

    request = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        request, other_employee, db_path
    )

    result = cancel_booking(
        request, other_employee, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert booking_status(
        db_path, existing_booking
    ) == "CONFIRMED"

    assert count_rows(
        db_path, "action_receipts"
    ) == 1


# TEST 3: Cancellation without approval
def test_unconfirmed_cancellation(
    db_path, owner, existing_booking
):

    request = make_cancellation(existing_booking)

    result = cancel_booking(
        request, owner, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert booking_status(
        db_path, existing_booking
    ) == "CONFIRMED"


# TEST 4: Cancellation replay
def test_cancellation_replay(
    db_path, owner, existing_booking
):

    request = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        request, owner, db_path
    )

    first = cancel_booking(
        request, owner, db_path
    )

    second = cancel_booking(
        request, owner, db_path
    )

    assert first.status == ToolStatus.SUCCESS
    assert second == first

    assert count_rows(db_path, "bookings") == 1

    assert count_rows(
        db_path, "action_receipts"
    ) == 2


# TEST 5: New action on cancelled booking
def test_already_cancelled_booking(
    db_path, owner, existing_booking
):

    first = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        first, owner, db_path
    )

    assert cancel_booking(
        first, owner, db_path
    ).status == ToolStatus.SUCCESS

    second = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        second, owner, db_path
    )

    result = cancel_booking(
        second, owner, db_path
    )

    assert result.status == ToolStatus.CONFLICT

    assert count_rows(
        db_path, "action_receipts"
    ) == 2


# TEST 6: Unknown booking
def test_unknown_booking(db_path, owner):

    request = make_cancellation(
        "BK-DOES-NOT-EXIST"
    )

    record_confirmed_cancellation(
        request, owner, db_path
    )

    result = cancel_booking(
        request, owner, db_path
    )

    assert result.status == ToolStatus.INVALID_INPUT

    assert count_rows(db_path, "bookings") == 0

    assert count_rows(
        db_path, "action_receipts"
    ) == 0


# TEST 7: Modified cancellation
def test_modified_cancellation(
    db_path, owner, existing_booking
):

    request = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        request, owner, db_path
    )

    modified = request.model_dump()

    modified["booking_id"] = "BK-OTHER"

    result = cancel_booking(
        modified, owner, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert booking_status(
        db_path, existing_booking
    ) == "CONFIRMED"


# TEST 8: Cancelled room becomes available
def test_cancelled_room_available(
    db_path, owner, existing_booking, tomorrow
):

    availability_request = {
        "room_name": "Kaveri",
        "booking_date": tomorrow,
        "start_time": "11:00",
        "duration_hours": 1,
        "capacity": 8
    }

    before = check_availability(
        availability_request, db_path
    )

    assert before.status == ToolStatus.SUCCESS
    assert before.data["count"] == 0

    request = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        request, owner, db_path
    )

    assert cancel_booking(
        request, owner, db_path
    ).status == ToolStatus.SUCCESS

    after = check_availability(
        availability_request, db_path
    )

    assert after.status == ToolStatus.SUCCESS
    assert after.data["count"] == 1


# ==========================================
# MAINTENANCE TESTS
# ==========================================

# TEST 9: Valid maintenance ticket
def test_create_maintenance_ticket(
    db_path, owner
):

    request = make_ticket()

    record_confirmed_maintenance(
        request, owner, db_path
    )

    result = raise_maintenance_ticket(
        request, owner, db_path
    )

    assert result.status == ToolStatus.SUCCESS

    assert result.data["ticket_id"].startswith("MT-")

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 1

    assert count_rows(
        db_path, "action_receipts"
    ) == 1


# TEST 10: Unconfirmed ticket
def test_unconfirmed_maintenance(
    db_path, owner
):

    result = raise_maintenance_ticket(
        make_ticket(), owner, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 0


# TEST 11: Maintenance replay
def test_maintenance_replay(
    db_path, owner
):

    request = make_ticket()

    record_confirmed_maintenance(
        request, owner, db_path
    )

    first = raise_maintenance_ticket(
        request, owner, db_path
    )

    second = raise_maintenance_ticket(
        request, owner, db_path
    )

    assert first.status == ToolStatus.SUCCESS

    assert second == first

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 1

    assert count_rows(
        db_path, "action_receipts"
    ) == 1


# TEST 12: Invalid room
def test_maintenance_unknown_room(
    db_path, owner
):

    request = MaintenanceInput(
        action_id=uuid4(),
        room_name="UnknownRoom",
        issue="Projector is not working."
    )

    record_confirmed_maintenance(
        request, owner, db_path
    )

    result = raise_maintenance_ticket(
        request, owner, db_path
    )

    assert result.status == ToolStatus.INVALID_INPUT

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 0


# TEST 13: Invalid issue description
def test_invalid_maintenance_description(
    db_path, owner
):

    result = raise_maintenance_ticket(
        {
            "action_id": uuid4(),
            "room_name": "Kaveri",
            "issue": "x"
        },
        owner,
        db_path
    )

    assert result.status == ToolStatus.INVALID_INPUT

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 0


# TEST 14: Modified approved issue
def test_modified_maintenance_request(
    db_path, owner
):

    request = make_ticket()

    record_confirmed_maintenance(
        request, owner, db_path
    )

    modified = request.model_dump()

    modified["issue"] = "Air conditioner is broken."

    result = raise_maintenance_ticket(
        modified, owner, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 0


# TEST 15: Verify saved ticket by ID
def test_ticket_database_verification(
    db_path, owner
):

    request = make_ticket()

    record_confirmed_maintenance(
        request, owner, db_path
    )

    result = raise_maintenance_ticket(
        request, owner, db_path
    )

    assert result.status == ToolStatus.SUCCESS

    conn = get_connection(db_path)

    try:

        row = conn.execute("""
            SELECT t.*, r.room_name
            FROM maintenance_tickets t
            JOIN rooms r
              ON t.room_id = r.room_id
            WHERE t.ticket_id = ?
        """, (
            result.data["ticket_id"],
        )).fetchone()

        assert row is not None

        assert row["employee_id"] == "EMP101"

        assert row["room_name"] == "Kaveri"

        assert row["issue"] == request.issue

        assert row["status"] == "OPEN"

    finally:

        conn.close()


# TEST 16: Concurrent replay of same ticket
def test_concurrent_maintenance_replay(
    db_path, owner
):

    request = make_ticket()

    record_confirmed_maintenance(
        request, owner, db_path
    )

    barrier = Barrier(2)

    def worker():

        barrier.wait(timeout=5)

        return raise_maintenance_ticket(
            request, owner, db_path
        )

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        first = executor.submit(worker)
        second = executor.submit(worker)

        result1 = first.result(timeout=10)
        result2 = second.result(timeout=10)

    assert result1.status == ToolStatus.SUCCESS

    assert result2 == result1

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 1

    assert count_rows(
        db_path, "action_receipts"
    ) == 1


# ==========================================
# ATOMIC TRANSACTION TESTS
# ==========================================

# TEST 17: Cancellation rollback
def test_cancellation_rollback(
    db_path, owner, existing_booking, monkeypatch
):

    request = make_cancellation(existing_booking)

    record_confirmed_cancellation(
        request, owner, db_path
    )

    def fail_receipt(*args, **kwargs):

        raise RuntimeError("Forced receipt failure")

    monkeypatch.setattr(
        "servicemate.tools.cancellation.save_action_receipt",
        fail_receipt
    )

    with pytest.raises(
        RuntimeError,
        match="Forced receipt failure"
    ):

        cancel_booking(
            request, owner, db_path
        )

    assert booking_status(
        db_path, existing_booking
    ) == "CONFIRMED"

    assert count_rows(
        db_path, "action_receipts"
    ) == 1


# TEST 18: Maintenance rollback
def test_maintenance_rollback(
    db_path, owner, monkeypatch
):

    request = make_ticket()

    record_confirmed_maintenance(
        request, owner, db_path
    )

    def fail_receipt(*args, **kwargs):

        raise RuntimeError("Forced receipt failure")

    monkeypatch.setattr(
        "servicemate.tools.maintenance.save_action_receipt",
        fail_receipt
    )

    with pytest.raises(
        RuntimeError,
        match="Forced receipt failure"
    ):

        raise_maintenance_ticket(
            request, owner, db_path
        )

    assert count_rows(
        db_path, "maintenance_tickets"
    ) == 0

    assert count_rows(
        db_path, "action_receipts"
    ) == 0
