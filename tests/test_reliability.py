
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import uuid4

import pytest

from servicemate.office_policy import next_booking_day
from servicemate.schemas.actions import (
    BookingInput,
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
    WorkflowState,
    ReliabilityController
)


# ==========================================
# COMMON TEST HELPERS
# ==========================================

def success():

    return ToolResult(
        status=ToolStatus.SUCCESS,
        message="Backend successful."
    )


def temporary_failure():

    return ToolResult(
        status=ToolStatus.TEMPORARY_FAILURE,
        message="Backend temporarily unavailable."
    )


def make_controller(script, state=None):

    waits = []

    controller = ReliabilityController(
        injector=FailureInjector(
            scripted_failures=script
        ),

        state=state,

        base_delay=0.15,

        # Record delays without actually sleeping.
        sleep_fn=waits.append
    )

    return controller, waits


@pytest.fixture
def db_path(tmp_path):

    path = tmp_path / "va05_test.db"

    initialize_database(path)

    return path


@pytest.fixture
def confirmed_booking(db_path):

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

    record_confirmed_booking(
        request,
        session,
        db_path
    )

    return request, session


def database_counts(db_path):

    conn = get_connection(db_path)

    try:

        bookings = conn.execute(
            "SELECT COUNT(*) FROM bookings"
        ).fetchone()[0]

        receipts = conn.execute(
            "SELECT COUNT(*) FROM action_receipts"
        ).fetchone()[0]

        return bookings, receipts

    finally:

        conn.close()


# ==========================================
# FAILURE INJECTION TESTS
# ==========================================

# TEST 1: Invalid failure probability
def test_invalid_failure_probability():

    with pytest.raises(ValueError):

        FailureInjector(
            failure_probability=1.5
        )

    with pytest.raises(ValueError):

        FailureInjector(
            failure_probability=-0.1
        )


# TEST 2: Zero probability never injects
def test_zero_failure_probability():

    injector = FailureInjector(
        failure_probability=0,
        seed=111
    )

    results = [
        injector.should_fail()
        for _ in range(100)
    ]

    assert not any(results)

    assert injector.injected_failures == 0


# TEST 3: Probability one always injects
def test_full_failure_probability():

    injector = FailureInjector(
        failure_probability=1,
        seed=111
    )

    results = [
        injector.should_fail()
        for _ in range(100)
    ]

    assert all(results)

    assert injector.injected_failures == 100


# TEST 4: Seeded random reproducibility
def test_seed_reproducibility():

    first = FailureInjector(seed=111)

    second = FailureInjector(seed=111)

    first_results = [
        first.should_fail()
        for _ in range(100)
    ]

    second_results = [
        second.should_fail()
        for _ in range(100)
    ]

    assert first_results == second_results


# TEST 5: Approximately 20% failure rate
def test_random_failure_rate():

    injector = FailureInjector(
        failure_probability=0.20,
        seed=111
    )

    for _ in range(10000):

        injector.should_fail()

    statistics = injector.statistics()

    rate = statistics[
        "observed_failure_rate"
    ]

    assert 0.18 <= rate <= 0.22

    assert statistics[
        "total_attempts"
    ] == 10000


# TEST 6: Scripted failure order
def test_scripted_failure_sequence():

    injector = FailureInjector(
        scripted_failures=[
            True,
            True,
            False
        ]
    )

    assert injector.should_fail() is True

    assert injector.should_fail() is True

    assert injector.should_fail() is False

    # Script exhausted: no more injection.
    assert injector.should_fail() is False

    assert injector.total_attempts == 4

    assert injector.injected_failures == 2


# ==========================================
# RETRY AND CIRCUIT BREAKER TESTS
# ==========================================

# TEST 7: Immediate success
def test_immediate_success():

    controller, waits = make_controller(
        [False]
    )

    result = controller.execute(
        "book_room",
        success
    )

    assert result.status == ToolStatus.SUCCESS

    assert controller.injector.total_attempts == 1

    assert waits == []

    assert (
        controller.state.get_failure_count(
            "book_room"
        ) == 0
    )


# TEST 8: Recover after one failure
def test_one_failure_recovery():

    controller, waits = make_controller(
        [True, False]
    )

    result = controller.execute(
        "book_room",
        success
    )

    assert result.status == ToolStatus.SUCCESS

    assert controller.injector.total_attempts == 2

    assert waits == [0.15]

    assert (
        controller.state.get_failure_count(
            "book_room"
        ) == 0
    )


# TEST 9: Recover after two failures
def test_two_failure_recovery():

    controller, waits = make_controller(
        [True, True, False]
    )

    result = controller.execute(
        "book_room",
        success
    )

    assert result.status == ToolStatus.SUCCESS

    assert controller.injector.total_attempts == 3

    assert waits == [0.15, 0.30]

    assert (
        controller.state.get_failure_count(
            "book_room"
        ) == 0
    )

    assert not controller.state.is_circuit_open(
        "book_room"
    )


# TEST 10: Stop after three failures
def test_three_failure_circuit_open():

    controller, waits = make_controller(
        [True, True, True, False]
    )

    def backend_must_not_execute():

        pytest.fail(
            "Backend should not execute."
        )

    result = controller.execute(
        "book_room",
        backend_must_not_execute
    )

    assert (
        result.status
        == ToolStatus.CIRCUIT_OPEN
    )

    assert controller.injector.total_attempts == 3

    assert waits == [0.15, 0.30]

    assert controller.state.is_circuit_open(
        "book_room"
    )

    assert (
        controller.state.get_failure_count(
            "book_room"
        ) == 3
    )


# TEST 11: Open circuit blocks subsequent calls
def test_open_circuit_blocks_calls():

    controller, waits = make_controller(
        [True, True, True, False]
    )

    first = controller.execute(
        "book_room",
        success
    )

    second = controller.execute(
        "book_room",
        success
    )

    assert first.status == ToolStatus.CIRCUIT_OPEN

    assert second.status == ToolStatus.CIRCUIT_OPEN

    assert second.data["attempts"] == 0

    assert controller.injector.total_attempts == 3

    assert controller.state.trace[-1][
        "event"
    ] == "BLOCKED"


# TEST 12: Per-tool and workflow isolation
def test_circuit_isolation():

    controller, waits = make_controller(
        [True, True, True, False]
    )

    result = controller.execute(
        "book_room",
        success
    )

    assert result.status == ToolStatus.CIRCUIT_OPEN

    # Another tool can still execute.
    availability = controller.execute(
        "check_availability",
        success
    )

    assert availability.status == ToolStatus.SUCCESS

    # A new workflow gets independent state.
    new_controller, _ = make_controller(
        [False],
        state=WorkflowState()
    )

    new_result = new_controller.execute(
        "book_room",
        success
    )

    assert new_result.status == ToolStatus.SUCCESS

    assert (
        controller.state.workflow_id
        != new_controller.state.workflow_id
    )


# TEST 13: Non-retryable statuses
def test_non_retryable_statuses():

    statuses = [
        ToolStatus.CONFLICT,
        ToolStatus.INVALID_INPUT,
        ToolStatus.PERMISSION_DENIED,
        ToolStatus.UNCERTAIN,
        ToolStatus.CIRCUIT_OPEN
    ]

    for status in statuses:

        controller, waits = make_controller(
            [False, False, False]
        )

        calls = []

        def operation():

            calls.append(1)

            return ToolResult(
                status=status,
                message="Non-retryable result."
            )

        result = controller.execute(
            "book_room",
            operation
        )

        assert result.status == status

        assert len(calls) == 1

        assert controller.injector.total_attempts == 1

        assert waits == []


# TEST 14: Real backend transient failures
def test_real_backend_temporary_failure():

    controller, waits = make_controller(
        [False, False, False]
    )

    responses = iter([
        temporary_failure(),
        temporary_failure(),
        success()
    ])

    result = controller.execute(
        "book_room",
        lambda: next(responses)
    )

    assert result.status == ToolStatus.SUCCESS

    assert waits == [0.15, 0.30]

    assert controller.injector.total_attempts == 3

    assert controller.injector.injected_failures == 0

    assert (
        controller.state.get_failure_count(
            "book_room"
        ) == 0
    )


# ==========================================
# ACTUAL SQLITE INTEGRATION TESTS
# ==========================================

# TEST 15: Recovery creates exactly one booking
def test_booking_recovery_and_replay(
    db_path,
    confirmed_booking
):

    request, session = confirmed_booking

    controller, waits = make_controller(
        [True, True, False]
    )

    backend_calls = []

    def operation():

        backend_calls.append(1)

        return book_room(
            request,
            session,
            db_path
        )

    result = controller.execute(
        "book_room",
        operation,
        action_id=request.action_id
    )

    assert result.status == ToolStatus.SUCCESS

    assert len(backend_calls) == 1

    assert controller.injector.total_attempts == 3

    assert database_counts(db_path) == (1, 1)

    # Retry the same confirmed action.
    replay = controller.execute(
        "book_room",
        operation,
        action_id=request.action_id
    )

    assert replay.status == ToolStatus.SUCCESS

    assert (
        replay.data["booking_id"]
        == result.data["booking_id"]
    )

    assert database_counts(db_path) == (1, 1)

    attempt_events = [
        event
        for event in controller.state.trace
        if event["event"] == "ATTEMPT"
    ]

    assert all(
        event["action_id"]
        == str(request.action_id)
        for event in attempt_events
    )


# TEST 16: Three failures produce zero writes
def test_three_failures_zero_writes(
    db_path,
    confirmed_booking
):

    request, session = confirmed_booking

    controller, waits = make_controller(
        [True, True, True, False]
    )

    backend_calls = []

    def operation():

        backend_calls.append(1)

        return book_room(
            request,
            session,
            db_path
        )

    result = controller.execute(
        "book_room",
        operation,
        action_id=request.action_id
    )

    assert result.status == ToolStatus.CIRCUIT_OPEN

    assert controller.injector.total_attempts == 3

    assert len(backend_calls) == 0

    assert database_counts(db_path) == (0, 0)

    assert waits == [0.15, 0.30]

    assert controller.state.is_circuit_open(
        "book_room"
    )

    # The fourth scripted entry must not run.
    blocked = controller.execute(
        "book_room",
        operation,
        action_id=request.action_id
    )

    assert blocked.status == ToolStatus.CIRCUIT_OPEN

    assert controller.injector.total_attempts == 3

    assert database_counts(db_path) == (0, 0)
