
from uuid import uuid4

import pytest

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

from servicemate.tools.booking import book_room

from servicemate.tools.reliability import (
    FailureInjector,
    ReliabilityController
)

from servicemate.tools.recovery import (
    RecoveryController,
    LostResponseAfterCommit,
    simulate_lost_response,
    reconcile_booking,
    uncertain_result,
    handle_booking_conflict,
    RECEIPT_RESULT_COLUMN
)

from scripts.demo_va06 import (
    make_request,
    fixture_payload_hash,
    database_snapshot
)


# ==========================================
# COMMON TEST FIXTURES
# ==========================================

@pytest.fixture
def db_path(tmp_path):

    path = tmp_path / "va06_test.db"

    initialize_database(path)

    return path


@pytest.fixture
def confirmed_request(db_path):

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

    return request, session, approved_hash


def make_recovery(
    script=None,
    reconciler=reconcile_booking
):

    reliability = ReliabilityController(
        injector=FailureInjector(
            scripted_failures=(
                script
                if script is not None
                else [False]
            )
        ),
        base_delay=0,
        sleep_fn=lambda _: None
    )

    return RecoveryController(
        reliability_controller=reliability,
        reconciler=reconciler
    )


def counts(db_path):

    snapshot = database_snapshot(db_path)

    return (
        snapshot["booking_count"],
        snapshot["receipt_count"]
    )


# ==========================================
# TEST 1: Lost response simulation
# ==========================================

def test_lost_response_after_success():

    calls = []

    def operation():

        calls.append(1)

        return ToolResult(
            status=ToolStatus.SUCCESS,
            message="Committed."
        )

    with pytest.raises(LostResponseAfterCommit):

        simulate_lost_response(operation)

    assert len(calls) == 1


# ==========================================
# TEST 2: Conflict is not a lost response
# ==========================================

def test_conflict_not_simulated_as_lost_response():

    def operation():

        return ToolResult(
            status=ToolStatus.CONFLICT,
            message="Room unavailable."
        )

    result = simulate_lost_response(operation)

    assert result.status == ToolStatus.CONFLICT


# ==========================================
# TEST 3: Fresh proposal required
# ==========================================

def test_conflict_requires_fresh_confirmation():

    action_id = uuid4()

    result = ToolResult(
        status=ToolStatus.CONFLICT,
        message="Room unavailable."
    )

    recovered = handle_booking_conflict(
        result,
        action_id
    )

    assert recovered.status == ToolStatus.CONFLICT

    assert recovered.data[
        "requires_fresh_proposal"
    ] is True

    assert recovered.data[
        "requires_confirmation"
    ] is True

    assert recovered.data[
        "retry_same_booking"
    ] is False

    assert recovered.data[
        "next_action"
    ] == "CHECK_AVAILABILITY"


# ==========================================
# TEST 4: Normal booking remains successful
# ==========================================

def test_normal_booking(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    recovery = make_recovery()

    result = recovery.execute_booking(
        request,
        session,
        approved_hash,
        lambda: book_room(
            request,
            session,
            db_path
        ),
        db_path
    )

    assert result.status == ToolStatus.SUCCESS

    assert counts(db_path) == (1, 1)

    assert recovery.trace[-1][
        "event"
    ] == "BOOKING_SUCCESS"


# ==========================================
# TEST 5: Real conflict creates no new rows
# ==========================================

def test_booking_conflict_zero_new_writes(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    competitor = SessionContext(
        employee_id="EMP102"
    )

    competing_request = make_request()

    record_confirmed_booking(
        competing_request,
        competitor,
        db_path
    )

    first = book_room(
        competing_request,
        competitor,
        db_path
    )

    assert first.status == ToolStatus.SUCCESS

    before = counts(db_path)

    recovery = make_recovery()

    result = recovery.execute_booking(
        request,
        session,
        approved_hash,
        lambda: book_room(
            request,
            session,
            db_path
        ),
        db_path
    )

    assert result.status == ToolStatus.CONFLICT

    assert counts(db_path) == before

    assert before == (1, 1)

    assert result.data[
        "requires_fresh_proposal"
    ] is True

    assert (
        recovery.reliability.injector.total_attempts
        == 1
    )


# ==========================================
# TEST 6: Lost response is reconciled
# ==========================================

def test_lost_response_reconciles_one_booking(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    recovery = make_recovery()

    backend_calls = []

    def operation():

        backend_calls.append(1)

        return book_room(
            request,
            session,
            db_path
        )

    result = recovery.execute_booking(
        request,
        session,
        approved_hash,
        operation,
        db_path,
        lose_response_after_commit=True
    )

    assert result.status == ToolStatus.SUCCESS

    assert result.data["verified"] is True

    assert result.data["reconciled"] is True

    assert len(backend_calls) == 1

    assert counts(db_path) == (1, 1)

    events = [
        item["event"]
        for item in recovery.trace
    ]

    assert "RESPONSE_LOST_AFTER_COMMIT" in events

    assert "RECONCILIATION_SUCCESS" in events

    assert all(
        item["action_id"] == str(request.action_id)
        for item in recovery.trace
    )


# ==========================================
# TEST 7: Reconciliation is read-only
# ==========================================

def test_reconciliation_is_read_only(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    original = book_room(
        request,
        session,
        db_path
    )

    assert original.status == ToolStatus.SUCCESS

    conn = get_connection(db_path)

    try:

        before = tuple(conn.iterdump())

    finally:

        conn.close()

    first = reconcile_booking(
        request,
        session,
        approved_hash,
        db_path
    )

    second = reconcile_booking(
        request,
        session,
        approved_hash,
        db_path
    )

    conn = get_connection(db_path)

    try:

        after = tuple(conn.iterdump())

    finally:

        conn.close()

    assert first.status == ToolStatus.SUCCESS

    assert second.status == ToolStatus.SUCCESS

    assert first.data["booking_id"] == (
        original.data["booking_id"]
    )

    assert second.data["booking_id"] == (
        original.data["booking_id"]
    )

    assert before == after

    assert counts(db_path) == (1, 1)


# ==========================================
# TEST 8: Missing receipt
# ==========================================

def test_missing_receipt_returns_uncertain(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    # Confirmed, but booking not executed.
    result = reconcile_booking(
        request,
        session,
        approved_hash,
        db_path
    )

    assert result.status == ToolStatus.UNCERTAIN

    assert result.data["verified"] is False

    assert result.data["reason"] == (
        "ACTION_RECEIPT_NOT_FOUND"
    )

    assert counts(db_path) == (0, 0)


# ==========================================
# TEST 9: Unauthorized employee
# ==========================================

def test_other_employee_cannot_reconcile(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    original = book_room(
        request,
        session,
        db_path
    )

    assert original.status == ToolStatus.SUCCESS

    unauthorized_session = SessionContext(
        employee_id="EMP102"
    )

    result = reconcile_booking(
        request,
        unauthorized_session,
        approved_hash,
        db_path
    )

    assert (
        result.status
        == ToolStatus.PERMISSION_DENIED
    )

    assert "booking_id" not in result.data

    assert counts(db_path) == (1, 1)


# ==========================================
# TEST 10: Incorrect approved hash
# ==========================================

def test_changed_payload_hash_rejected(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    original = book_room(
        request,
        session,
        db_path
    )

    assert original.status == ToolStatus.SUCCESS

    wrong_hash = (
        "0" * 64
        if approved_hash != "0" * 64
        else "1" * 64
    )

    result = reconcile_booking(
        request,
        session,
        wrong_hash,
        db_path
    )

    assert result.status == ToolStatus.INVALID_INPUT

    assert counts(db_path) == (1, 1)


# ==========================================
# TEST 11: Corrupted receipt
# ==========================================

def test_corrupted_receipt_returns_uncertain(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    original = book_room(
        request,
        session,
        db_path
    )

    assert original.status == ToolStatus.SUCCESS

    # Deliberately corrupt only the isolated
    # temporary test database.
    conn = get_connection(db_path)

    try:

        conn.execute(
            f"""
            UPDATE action_receipts
            SET {RECEIPT_RESULT_COLUMN} = ?
            WHERE action_id = ?
            """,
            (
                "INVALID JSON",
                str(request.action_id)
            )
        )

        conn.commit()

    finally:

        conn.close()

    result = reconcile_booking(
        request,
        session,
        approved_hash,
        db_path
    )

    assert result.status == ToolStatus.UNCERTAIN

    assert result.data["reason"] == (
        "INVALID_RECEIPT_RESULT"
    )

    assert counts(db_path) == (1, 1)


# ==========================================
# TEST 12: Cannot verify committed write
# ==========================================

def test_unavailable_reconciliation_no_retry(
    db_path,
    confirmed_request
):

    request, session, approved_hash = (
        confirmed_request
    )

    def unavailable(
        request,
        session,
        approved_payload_hash,
        db_path=None
    ):

        return uncertain_result(
            request.action_id,
            "SIMULATED_DATABASE_UNAVAILABLE"
        )

    recovery = make_recovery(
        reconciler=unavailable
    )

    backend_calls = []

    def operation():

        backend_calls.append(1)

        return book_room(
            request,
            session,
            db_path
        )

    result = recovery.execute_booking(
        request,
        session,
        approved_hash,
        operation,
        db_path,
        lose_response_after_commit=True
    )

    assert result.status == ToolStatus.UNCERTAIN

    assert result.data["verified"] is False

    assert len(backend_calls) == 1

    assert counts(db_path) == (1, 1)

    assert recovery.trace[-1]["event"] == (
        "RECONCILIATION_NOT_VERIFIED"
    )
