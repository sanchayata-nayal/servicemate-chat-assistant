
from datetime import (
    datetime,
    timezone,
    timedelta
)

from pathlib import Path

import pytest

from icalendar import Calendar

from servicemate.schemas.actions import (
    SessionContext,
    ToolResult,
    ToolStatus
)

from servicemate.tools.database import (
    initialize_database,
    get_connection
)

from servicemate.tools.confirmation import (
    record_confirmed_booking
)

from servicemate.tools.booking import (
    book_room
)

from servicemate.tools.reliability import (
    FailureInjector,
    ReliabilityController
)

from servicemate.tools.recovery import (
    RecoveryController
)

from servicemate.tools.calendar_export import (
    convert_ist_to_utc,
    generate_event_uid,
    generate_filename,
    export_booking_calendar
)

from scripts.demo_va06 import (
    make_request,
    fixture_payload_hash
)


# ==========================================
# COMMON TEST FIXTURES
# ==========================================

@pytest.fixture
def db_path(tmp_path):

    path = tmp_path / "va07_test.db"

    initialize_database(path)

    return path


@pytest.fixture
def export_dir(tmp_path):

    return tmp_path / "exports"


@pytest.fixture
def approved_booking(db_path):

    request = make_request()

    session = SessionContext(
        employee_id="EMP101"
    )

    record_confirmed_booking(
        request,
        session,
        db_path
    )

    approved_hash = fixture_payload_hash(
        request,
        db_path
    )

    return (
        request,
        session,
        approved_hash
    )


@pytest.fixture
def successful_booking(
    db_path,
    approved_booking
):

    request, session, approved_hash = (
        approved_booking
    )

    result = book_room(
        request,
        session,
        db_path
    )

    assert result.status == ToolStatus.SUCCESS

    return (
        result,
        request,
        session,
        approved_hash
    )


def perform_export(
    successful_booking,
    db_path,
    export_dir
):

    result, request, session, approved_hash = (
        successful_booking
    )

    return export_booking_calendar(
        result,
        request,
        session,
        approved_hash,
        db_path,
        export_dir
    )


def read_event(file_path):

    calendar = Calendar.from_ical(
        Path(file_path).read_bytes()
    )

    events = calendar.walk("VEVENT")

    assert len(events) == 1

    return calendar, events[0]


# ==========================================
# TEST 1: IST to UTC conversion
# ==========================================

def test_ist_to_utc_conversion():

    result = convert_ist_to_utc(
        "2026-12-02",
        "11:00"
    )

    assert result == datetime(
        2026, 12, 2,
        5, 30,
        tzinfo=timezone.utc
    )


# ==========================================
# TEST 2: Stable calendar UID
# ==========================================

def test_stable_calendar_uid():

    first = generate_event_uid("BK001")

    second = generate_event_uid("BK001")

    assert first == second

    assert first != generate_event_uid(
        "BK002"
    )


# ==========================================
# TEST 3: Unsafe filename rejected
# ==========================================

def test_unsafe_filename_rejected():

    with pytest.raises(ValueError):

        generate_filename(
            "../outside"
        )


# ==========================================
# TEST 4: Valid calendar structure
# ==========================================

def test_valid_calendar_structure(
    successful_booking,
    db_path,
    export_dir
):

    result = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    assert result.status == ToolStatus.SUCCESS

    calendar, event = read_event(
        result.data["file_path"]
    )

    assert str(
        calendar["VERSION"]
    ) == "2.0"

    assert "UID" in event

    assert "DTSTAMP" in event

    assert "DTSTART" in event

    assert "DTEND" in event

    assert "SUMMARY" in event

    assert str(
        event["STATUS"]
    ) == "CONFIRMED"


# ==========================================
# TEST 5: Correct event start and end
# ==========================================

def test_correct_event_times(
    successful_booking,
    db_path,
    export_dir
):

    _, request, _, _ = successful_booking

    result = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    _, event = read_event(
        result.data["file_path"]
    )

    expected_start = convert_ist_to_utc(
        request.booking_date.isoformat(),
        request.start_time.isoformat()
    )

    expected_end = convert_ist_to_utc(
        request.booking_date.isoformat(),
        request.end_time.isoformat()
    )

    assert event.decoded(
        "DTSTART"
    ) == expected_start

    assert event.decoded(
        "DTEND"
    ) == expected_end

    assert (
        expected_end - expected_start
        == timedelta(hours=1)
    )


# ==========================================
# TEST 6: Successful file generation
# ==========================================

def test_successful_calendar_export(
    successful_booking,
    db_path,
    export_dir
):

    result = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    assert result.status == ToolStatus.SUCCESS

    assert result.data["exported"] is True

    assert result.data["verified"] is True

    path = Path(
        result.data["file_path"]
    )

    assert path.exists()

    assert path.suffix == ".ics"

    assert path.stat().st_size > 0

    assert result.data["mime_type"] == (
        "text/calendar"
    )


# ==========================================
# TEST 7: Correct room and booking details
# ==========================================

def test_calendar_uses_database_details(
    successful_booking,
    db_path,
    export_dir
):

    booking_result, _, _, _ = (
        successful_booking
    )

    result = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    _, event = read_event(
        result.data["file_path"]
    )

    assert str(
        event["SUMMARY"]
    ) == "Meeting room booking - Kaveri"

    assert str(
        event["LOCATION"]
    ) == "Kaveri, Floor 3"

    assert booking_result.data[
        "booking_id"
    ] in str(
        event["DESCRIPTION"]
    )

    assert "Room capacity: 8" in str(
        event["DESCRIPTION"]
    )


# ==========================================
# TEST 8: Repeated export remains stable
# ==========================================

def test_repeated_export_same_file_and_uid(
    successful_booking,
    db_path,
    export_dir
):

    first = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    second = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    assert first.status == ToolStatus.SUCCESS

    assert second.status == ToolStatus.SUCCESS

    assert first.data["file_path"] == (
        second.data["file_path"]
    )

    assert first.data["calendar_uid"] == (
        second.data["calendar_uid"]
    )

    assert len(
        list(export_dir.glob("*.ics"))
    ) == 1

    assert not list(
        export_dir.glob("*.tmp")
    )


# ==========================================
# TEST 9: Failed booking cannot export
# ==========================================

def test_failed_booking_no_export(
    approved_booking,
    db_path,
    export_dir
):

    request, session, approved_hash = (
        approved_booking
    )

    # Check every unsuccessful tool status
    # without increasing the pytest test count.
    for status in ToolStatus:

        if status == ToolStatus.SUCCESS:

            continue

        failed = ToolResult(
            status=status,
            message="Booking unsuccessful."
        )

        result = export_booking_calendar(
            failed,
            request,
            session,
            approved_hash,
            db_path,
            export_dir
        )

        assert result.status != ToolStatus.SUCCESS

        assert result.data["exported"] is False

        assert not list(
            export_dir.glob("*.ics")
        )


# ==========================================
# TEST 10: Fake success without receipt
# ==========================================

def test_missing_receipt_no_export(
    approved_booking,
    db_path,
    export_dir
):

    request, session, approved_hash = (
        approved_booking
    )

    fake_success = ToolResult(
        status=ToolStatus.SUCCESS,

        message="Unverified success.",

        data={
            "booking_id": "FAKE001"
        }
    )

    result = export_booking_calendar(
        fake_success,
        request,
        session,
        approved_hash,
        db_path,
        export_dir
    )

    assert result.status == ToolStatus.UNCERTAIN

    assert result.data["exported"] is False

    assert not list(
        export_dir.glob("*.ics")
    )


# ==========================================
# TEST 11: Unauthorized employee
# ==========================================

def test_unauthorized_employee_no_export(
    successful_booking,
    db_path,
    export_dir
):

    booking_result, request, _, approved_hash = (
        successful_booking
    )

    unauthorized_session = SessionContext(
        employee_id="EMP102"
    )

    result = export_booking_calendar(
        booking_result,
        request,
        unauthorized_session,
        approved_hash,
        db_path,
        export_dir
    )

    assert (
        result.status
        == ToolStatus.PERMISSION_DENIED
    )

    assert result.data["exported"] is False

    assert not list(
        export_dir.glob("*.ics")
    )


# ==========================================
# TEST 12: Cancelled booking cannot export
# ==========================================

def test_cancelled_booking_no_export(
    successful_booking,
    db_path,
    export_dir
):

    booking_result, _, _, _ = (
        successful_booking
    )

    # Modify only the temporary test DB.
    conn = get_connection(db_path)

    try:

        conn.execute(
            """
            UPDATE bookings
            SET status = 'CANCELLED'
            WHERE booking_id = ?
            """,
            (
                booking_result.data[
                    "booking_id"
                ],
            )
        )

        conn.commit()

    finally:

        conn.close()

    result = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    assert result.status == ToolStatus.CONFLICT

    assert result.data["exported"] is False

    assert not list(
        export_dir.glob("*.ics")
    )


# ==========================================
# TEST 13: Changed booking ID rejected
# ==========================================

def test_mismatched_booking_id_rejected(
    successful_booking,
    db_path,
    export_dir
):

    booking_result, request, session, approved_hash = (
        successful_booking
    )

    modified = booking_result.model_copy(
        update={
            "data": {
                **booking_result.data,

                "booking_id": "OTHER_BOOKING"
            }
        }
    )

    result = export_booking_calendar(
        modified,
        request,
        session,
        approved_hash,
        db_path,
        export_dir
    )

    assert (
        result.status
        == ToolStatus.INVALID_INPUT
    )

    assert result.data["exported"] is False

    assert not list(
        export_dir.glob("*.ics")
    )


# ==========================================
# TEST 14: Filesystem failure
# ==========================================

def test_filesystem_failure(
    successful_booking,
    db_path,
    export_dir,
    monkeypatch
):

    def fail_save(*args, **kwargs):

        raise OSError(
            "Simulated disk failure."
        )

    monkeypatch.setattr(
        "servicemate.tools.calendar_export."
        "save_calendar_file",

        fail_save
    )

    result = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    assert (
        result.status
        == ToolStatus.TEMPORARY_FAILURE
    )

    assert result.data["exported"] is False

    assert not list(
        export_dir.glob("*.ics")
    )


# ==========================================
# TEST 15: Database remains unchanged
# ==========================================

def test_calendar_export_is_database_read_only(
    successful_booking,
    db_path,
    export_dir
):

    conn = get_connection(db_path)

    try:

        before = tuple(
            conn.iterdump()
        )

    finally:

        conn.close()

    result = perform_export(
        successful_booking,
        db_path,
        export_dir
    )

    assert result.status == ToolStatus.SUCCESS

    conn = get_connection(db_path)

    try:

        after = tuple(
            conn.iterdump()
        )

    finally:

        conn.close()

    assert before == after


# ==========================================
# TEST 16: VA06 reconciled booking export
# ==========================================

def test_reconciled_booking_calendar_export(
    approved_booking,
    db_path,
    export_dir
):

    request, session, approved_hash = (
        approved_booking
    )

    reliability = ReliabilityController(
        injector=FailureInjector(
            scripted_failures=[False]
        ),

        base_delay=0
    )

    recovery = RecoveryController(
        reliability_controller=reliability
    )

    booking_result = recovery.execute_booking(
        request,
        session,
        approved_hash,

        lambda: book_room(
            request,
            session,
            db_path
        ),

        db_path,

        lose_response_after_commit=True
    )

    assert (
        booking_result.status
        == ToolStatus.SUCCESS
    )

    assert (
        booking_result.data["reconciled"]
        is True
    )

    result = export_booking_calendar(
        booking_result,
        request,
        session,
        approved_hash,
        db_path,
        export_dir
    )

    assert result.status == ToolStatus.SUCCESS

    assert result.data["exported"] is True

    assert Path(
        result.data["file_path"]
    ).exists()

    conn = get_connection(db_path)

    try:

        booking_count = conn.execute(
            "SELECT COUNT(*) FROM bookings"
        ).fetchone()[0]

        receipt_count = conn.execute(
            "SELECT COUNT(*) FROM action_receipts"
        ).fetchone()[0]

    finally:

        conn.close()

    assert booking_count == 1

    assert receipt_count == 1
