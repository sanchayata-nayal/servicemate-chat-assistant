
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from servicemate.office_policy import next_booking_day
from servicemate.schemas.actions import (
    BookingInput,
    SessionContext,
    ToolStatus
)

from servicemate.tools.database import (
    initialize_database,
    get_connection
)

from servicemate.tools.confirmation import (
    record_confirmed_booking
)

from servicemate.tools.booking import book_room


@pytest.fixture
def db_path(tmp_path):

    path = tmp_path / "booking_test.db"

    initialize_database(path)

    return path


@pytest.fixture
def session():

    return SessionContext(
        employee_id="EMP101"
    )


@pytest.fixture
def request_data():

    tomorrow = next_booking_day(datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date())

    return {
        "action_id": uuid4(),
        "room_name": "Kaveri",
        "booking_date": tomorrow,
        "start_time": "11:00",
        "duration_hours": 1,
        "capacity": 8,
        "equipment": ["Projector"]
    }


def row_count(db_path, table):

    assert table in (
        "bookings",
        "action_receipts"
    )

    conn = get_connection(db_path)

    try:

        return conn.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]

    finally:

        conn.close()


# TEST 1: Confirmed booking succeeds
def test_confirmed_booking(
    db_path, session, request_data
):

    request = BookingInput(**request_data)

    record_confirmed_booking(
        request, session, db_path
    )

    result = book_room(
        request, session, db_path
    )

    assert result.status == ToolStatus.SUCCESS

    assert row_count(db_path, "bookings") == 1

    assert row_count(
        db_path, "action_receipts"
    ) == 1


# TEST 2: Unconfirmed booking rejected
def test_unconfirmed_booking(
    db_path, session, request_data
):

    result = book_room(
        request_data, session, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert row_count(db_path, "bookings") == 0


# TEST 3: Replay does not duplicate booking
def test_booking_replay(
    db_path, session, request_data
):

    request = BookingInput(**request_data)

    record_confirmed_booking(
        request, session, db_path
    )

    first = book_room(
        request, session, db_path
    )

    second = book_room(
        request, session, db_path
    )

    assert first.status == ToolStatus.SUCCESS

    assert second.status == ToolStatus.SUCCESS

    assert (
        first.data["booking_id"]
        == second.data["booking_id"]
    )

    assert row_count(db_path, "bookings") == 1

    assert row_count(
        db_path, "action_receipts"
    ) == 1


# TEST 4: Modified confirmed request rejected
def test_modified_approval(
    db_path, session, request_data
):

    request = BookingInput(**request_data)

    record_confirmed_booking(
        request, session, db_path
    )

    modified = dict(request_data)

    modified["room_name"] = "Hampi"

    result = book_room(
        modified, session, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert row_count(db_path, "bookings") == 0


# TEST 5: Different employee cannot use approval
def test_wrong_employee(
    db_path, session, request_data
):

    request = BookingInput(**request_data)

    record_confirmed_booking(
        request, session, db_path
    )

    other_employee = SessionContext(
        employee_id="EMP102"
    )

    result = book_room(
        request, other_employee, db_path
    )

    assert result.status == ToolStatus.PERMISSION_DENIED

    assert row_count(db_path, "bookings") == 0


# TEST 6: Maintenance room cannot be booked
def test_maintenance_booking(
    db_path, session, request_data
):

    request_data["room_name"] = "Tungabhadra"

    request = BookingInput(**request_data)

    record_confirmed_booking(
        request, session, db_path
    )

    result = book_room(
        request, session, db_path
    )

    assert result.status == ToolStatus.CONFLICT

    assert row_count(db_path, "bookings") == 0


# TEST 7: Existing booking causes conflict
def test_booking_conflict(
    db_path, session, request_data
):

    first = BookingInput(**request_data)

    record_confirmed_booking(
        first, session, db_path
    )

    result1 = book_room(
        first, session, db_path
    )

    assert result1.status == ToolStatus.SUCCESS

    request_data["action_id"] = uuid4()

    second = BookingInput(**request_data)

    record_confirmed_booking(
        second, session, db_path
    )

    result2 = book_room(
        second, session, db_path
    )

    assert result2.status == ToolStatus.CONFLICT

    assert row_count(db_path, "bookings") == 1


# TEST 8: Concurrent booking protection
def test_concurrent_booking(
    db_path, request_data
):

    session1 = SessionContext(
        employee_id="EMP101"
    )

    session2 = SessionContext(
        employee_id="EMP102"
    )

    first = BookingInput(**request_data)

    second_data = dict(request_data)

    second_data["action_id"] = uuid4()

    second = BookingInput(**second_data)

    record_confirmed_booking(
        first, session1, db_path
    )

    record_confirmed_booking(
        second, session2, db_path
    )

    barrier = Barrier(2)

    def compete(request, session):

        barrier.wait(timeout=5)

        return book_room(
            request, session, db_path
        )

    with ThreadPoolExecutor(
        max_workers=2
    ) as executor:

        future1 = executor.submit(
            compete, first, session1
        )

        future2 = executor.submit(
            compete, second, session2
        )

        result1 = future1.result(timeout=10)

        result2 = future2.result(timeout=10)

    statuses = [
        result1.status,
        result2.status
    ]

    assert statuses.count(
        ToolStatus.SUCCESS
    ) == 1

    assert statuses.count(
        ToolStatus.CONFLICT
    ) == 1

    assert row_count(db_path, "bookings") == 1

    assert row_count(
        db_path, "action_receipts"
    ) == 1
