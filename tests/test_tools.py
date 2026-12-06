
from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from pydantic import ValidationError

from servicemate.office_policy import next_booking_day
from servicemate.schemas.actions import (
    AvailabilityInput,
    BookingInput,
    CancellationInput,
    MaintenanceInput,
    ToolStatus
)

from servicemate.tools.database import (
    initialize_database,
    get_connection
)

from servicemate.tools.availability import (
    check_availability
)


# --------------------------------------
# FIXTURES
# --------------------------------------

@pytest.fixture
def test_db(tmp_path):

    db_path = tmp_path / "test.db"

    initialize_database(db_path)

    return db_path


@pytest.fixture
def valid_request():

    tomorrow = next_booking_day(datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date())

    return {
        "booking_date": tomorrow,
        "start_time": "11:00",
        "duration_hours": 2,
        "capacity": 8,
        "equipment": ["Projector"]
    }


def insert_booking(
    db_path,
    booking_date,
    start_time="11:00",
    end_time="13:00",
    status="CONFIRMED"
):

    conn = get_connection(db_path)

    try:
        conn.execute("""
            INSERT INTO bookings (
                booking_id,
                employee_id,
                room_id,
                booking_date,
                start_time,
                end_time,
                status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            str(uuid4()),
            "EMP101",
            1,
            booking_date.isoformat(),
            start_time,
            end_time,
            status
        ))

        conn.commit()

    finally:
        conn.close()


def room_names(result):

    return [
        room["room_name"]
        for room in result.data["rooms"]
    ]


# --------------------------------------
# VA01: PYDANTIC CONTRACT TESTS
# --------------------------------------

def test_valid_input(valid_request):

    request = AvailabilityInput(
        **valid_request
    )

    assert request.capacity == 8

    assert request.end_time.strftime(
        "%H:%M"
    ) == "13:00"


def test_invalid_capacity(valid_request):

    valid_request["capacity"] = -5

    with pytest.raises(ValidationError):

        AvailabilityInput(**valid_request)


def test_invalid_duration(valid_request):

    valid_request["duration_hours"] = 5

    with pytest.raises(ValidationError):

        AvailabilityInput(**valid_request)


def test_invalid_office_hours(valid_request):

    valid_request["start_time"] = "19:00"

    with pytest.raises(ValidationError):

        AvailabilityInput(**valid_request)


def test_past_date(valid_request):

    valid_request["booking_date"] = (
        datetime.now(
            ZoneInfo("Asia/Kolkata")
        ).date() - timedelta(days=1)
    )

    with pytest.raises(ValidationError):

        AvailabilityInput(**valid_request)


def test_unexpected_employee_id(valid_request):

    valid_request["employee_id"] = "EMP102"

    with pytest.raises(ValidationError):

        AvailabilityInput(**valid_request)


def test_booking_requires_room(valid_request):

    valid_request["action_id"] = uuid4()

    with pytest.raises(ValidationError):

        BookingInput(**valid_request)


def test_cancellation_requires_action_id():

    with pytest.raises(ValidationError):

        CancellationInput(
            booking_id="BK001"
        )


def test_invalid_maintenance_issue():

    with pytest.raises(ValidationError):

        MaintenanceInput(
            room_name="Kaveri",
            issue="x",
            action_id=uuid4()
        )


# --------------------------------------
# VA02: AVAILABILITY TESTS
# --------------------------------------

def test_available_rooms(
    test_db,
    valid_request
):

    result = check_availability(
        valid_request,
        test_db
    )

    assert result.status == ToolStatus.SUCCESS

    assert room_names(result) == [
        "Kaveri",
        "Sahyadri",
        "Hampi"
    ]


def test_capacity_filter(
    test_db,
    valid_request
):

    valid_request["capacity"] = 15

    result = check_availability(
        valid_request,
        test_db
    )

    assert room_names(result) == ["Hampi"]


def test_equipment_filter(
    test_db,
    valid_request
):

    valid_request["equipment"] = [
        "Projector",
        "VC"
    ]

    result = check_availability(
        valid_request,
        test_db
    )

    assert room_names(result) == [
        "Kaveri",
        "Sahyadri"
    ]


def test_maintenance_room_excluded(
    test_db,
    valid_request
):

    valid_request["room_name"] = "Tungabhadra"

    result = check_availability(
        valid_request,
        test_db
    )

    assert result.status == ToolStatus.SUCCESS

    assert result.data["count"] == 0


def test_unknown_room(
    test_db,
    valid_request
):

    valid_request["room_name"] = "Unknown Room"

    result = check_availability(
        valid_request,
        test_db
    )

    assert result.status == ToolStatus.INVALID_INPUT


def test_named_room(
    test_db,
    valid_request
):

    valid_request["room_name"] = "kaveri"

    result = check_availability(
        valid_request,
        test_db
    )

    assert room_names(result) == ["Kaveri"]


def test_overlapping_booking(
    test_db,
    valid_request
):

    insert_booking(
        test_db,
        valid_request["booking_date"]
    )

    result = check_availability(
        valid_request,
        test_db
    )

    assert room_names(result) == [
        "Sahyadri",
        "Hampi"
    ]


def test_adjacent_booking(
    test_db,
    valid_request
):

    insert_booking(
        test_db,
        valid_request["booking_date"],
        start_time="09:00",
        end_time="11:00"
    )

    result = check_availability(
        valid_request,
        test_db
    )

    assert "Kaveri" in room_names(result)


def test_cancelled_booking_ignored(
    test_db,
    valid_request
):

    insert_booking(
        test_db,
        valid_request["booking_date"],
        status="CANCELLED"
    )

    result = check_availability(
        valid_request,
        test_db
    )

    assert "Kaveri" in room_names(result)


def test_no_suitable_rooms(
    test_db,
    valid_request
):

    valid_request["capacity"] = 25

    result = check_availability(
        valid_request,
        test_db
    )

    assert result.status == ToolStatus.SUCCESS

    assert result.data["count"] == 0

    assert result.data["rooms"] == []


def test_invalid_input_before_database(
    monkeypatch,
    valid_request
):

    def forbidden_connection(*args, **kwargs):

        pytest.fail(
            "Invalid input must not access SQLite."
        )

    monkeypatch.setattr(
        "servicemate.tools.availability.get_connection",
        forbidden_connection
    )

    valid_request["capacity"] = 0

    result = check_availability(
        valid_request
    )

    assert result.status == ToolStatus.INVALID_INPUT


def test_availability_is_read_only(
    test_db,
    valid_request
):

    conn = get_connection(test_db)

    try:
        before = tuple(conn.iterdump())

    finally:
        conn.close()

    result = check_availability(
        valid_request,
        test_db
    )

    conn = get_connection(test_db)

    try:
        after = tuple(conn.iterdump())

    finally:
        conn.close()

    assert result.status == ToolStatus.SUCCESS

    assert before == after
