
import json

from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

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

from servicemate.tools.reliability import (
    FailureInjector,
    WorkflowState,
    ReliabilityController
)


EVIDENCE_DIR = (
    Path(__file__).resolve().parents[1]
    / "evidence"
)


def run_scenario(
    scenario_name,
    script,
    expected_status,
    expected_attempts,
    expected_bookings,
    db_path
):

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

    # Test harness simulates a trusted,
    # explicitly confirmed booking.
    record_confirmed_booking(
        request,
        session,
        db_path
    )

    injector = FailureInjector(
        scripted_failures=script
    )

    state = WorkflowState()

    controller = ReliabilityController(
        injector=injector,
        state=state,
        base_delay=0.15
    )

    backend_calls = 0

    def actual_booking():

        nonlocal backend_calls

        backend_calls += 1

        return book_room(
            request,
            session,
            db_path
        )

    result = controller.execute(
        "book_room",
        actual_booking,
        action_id=request.action_id
    )

    print("\n" + "=" * 60)

    print("SCENARIO:", scenario_name)

    print("WORKFLOW ID:", state.workflow_id)

    print("ACTION ID:", request.action_id)

    print("SCRIPT:", script)

    print("=" * 60)

    for event in state.trace:

        print(
            event["event"],
            "| Attempt:", event["attempt"],
            "| Status:", event["status"],
            "| Failures:",
            event["consecutive_failures"],
            "| Delay:", event["delay_seconds"]
        )

    conn = get_connection(db_path)

    try:

        bookings = conn.execute("""
            SELECT *
            FROM bookings
        """).fetchall()

        receipts = conn.execute("""
            SELECT *
            FROM action_receipts
        """).fetchall()

        booking_rows = [
            dict(row) for row in bookings
        ]

        receipt_rows = [
            dict(row) for row in receipts
        ]

    finally:

        conn.close()

    print("\nFINAL RESULT")

    print(result.model_dump_json(indent=2))

    print("Total attempts:",
          injector.total_attempts)

    print("Actual backend calls:",
          backend_calls)

    print("Saved bookings:",
          len(booking_rows))

    print("Saved receipts:",
          len(receipt_rows))

    print("Failure counter:",
          state.get_failure_count("book_room"))

    print("Circuit open:",
          state.is_circuit_open("book_room"))

    for row in booking_rows:

        print("BOOKING ROW:", row)

    # Verify expected behaviour.
    assert result.status == expected_status

    assert (
        injector.total_attempts
        == expected_attempts
    )

    assert (
        len(booking_rows)
        == expected_bookings
    )

    assert (
        len(receipt_rows)
        == expected_bookings
    )

    # Verify blocked circuit without
    # allowing another backend attempt.
    if expected_status == ToolStatus.CIRCUIT_OPEN:

        blocked = controller.execute(
            "book_room",
            actual_booking,
            action_id=request.action_id
        )

        assert (
            blocked.status
            == ToolStatus.CIRCUIT_OPEN
        )

        assert (
            injector.total_attempts
            == expected_attempts
        )

        assert backend_calls == 0

    evidence = {
        "scenario": scenario_name,

        "action_id":
            str(request.action_id),

        "script":
            script,

        "result":
            result.model_dump(mode="json"),

        "statistics":
            injector.statistics(),

        "workflow":
            state.snapshot(),

        "backend_calls":
            backend_calls,

        "booking_count":
            len(booking_rows),

        "receipt_count":
            len(receipt_rows),

        "booking_rows":
            booking_rows,

        "receipt_rows":
            receipt_rows
    }

    EVIDENCE_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    output_path = (
        EVIDENCE_DIR
        / f"VA05_{scenario_name}.json"
    )

    output_path.write_text(
        json.dumps(
            evidence,
            indent=2
        ),
        encoding="utf-8"
    )

    print("Evidence saved:", output_path)

    print("SCENARIO PASSED")


def main():

    scenarios = [
        (
            "immediate_success",
            [False],
            ToolStatus.SUCCESS,
            1,
            1
        ),
        (
            "one_failure_recovery",
            [True, False],
            ToolStatus.SUCCESS,
            2,
            1
        ),
        (
            "two_failure_recovery",
            [True, True, False],
            ToolStatus.SUCCESS,
            3,
            1
        ),
        (
            "three_failure_stop",
            [True, True, True, False],
            ToolStatus.CIRCUIT_OPEN,
            3,
            0
        )
    ]

    with TemporaryDirectory() as folder:

        for scenario in scenarios:

            name = scenario[0]

            db_path = (
                Path(folder)
                / f"{name}.db"
            )

            run_scenario(
                *scenario,
                db_path
            )

    print("\nALL 4 VA05 SCENARIOS PASSED")


if __name__ == "__main__":

    main()
