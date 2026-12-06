
import json

from pathlib import Path
from tempfile import TemporaryDirectory
from datetime import datetime
from zoneinfo import ZoneInfo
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
    ReliabilityController
)

from servicemate.tools.recovery import (
    RecoveryController,
    uncertain_result
)


EVIDENCE_DIR = (
    Path(__file__).resolve().parents[1]
    / "evidence"
)


def make_request():

    tomorrow = next_booking_day(datetime.now(
        ZoneInfo("Asia/Kolkata")
    ).date())

    return BookingInput(
        action_id=uuid4(),
        room_name="Kaveri",
        booking_date=tomorrow,
        start_time="11:00",
        duration_hours=1,
        capacity=8,
        equipment=["Projector"]
    )


def database_snapshot(db_path):

    conn = get_connection(db_path)

    try:

        bookings = conn.execute(
            "SELECT * FROM bookings"
        ).fetchall()

        receipts = conn.execute(
            "SELECT * FROM action_receipts"
        ).fetchall()

        return {
            "bookings": [
                dict(row) for row in bookings
            ],

            "receipts": [
                dict(row) for row in receipts
            ],

            "booking_count": len(bookings),

            "receipt_count": len(receipts)
        }

    finally:

        conn.close()


def fixture_payload_hash(request, db_path):

    # TEST HARNESS ONLY:
    # Locate the persisted confirmation hash.
    #
    # Production integration must use the trusted
    # confirmation service and its existing
    # request-hashing function.

    conn = get_connection(db_path)

    try:

        tables = conn.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()

        for table in tables:

            name = table[0]

            if name == "action_receipts":
                continue

            safe_name = name.replace('"', '""')

            columns = conn.execute(
                f'PRAGMA table_info("{safe_name}")'
            ).fetchall()

            column_names = {
                column[1]
                for column in columns
            }

            if not {
                "action_id",
                "payload_hash"
            }.issubset(column_names):

                continue

            row = conn.execute(
                f'''
                SELECT payload_hash
                FROM "{safe_name}"
                WHERE action_id = ?
                ''',
                (str(request.action_id),)
            ).fetchone()

            if row is not None:

                return str(row[0])

        raise RuntimeError(
            "Could not locate the confirmation hash. "
            "Use your existing confirmation helper."
        )

    finally:

        conn.close()


def unavailable_reconciler(
    request,
    session,
    approved_payload_hash,
    db_path=None
):

    return uncertain_result(
        request.action_id,
        "SIMULATED_RECONCILIATION_UNAVAILABLE"
    )


def run_scenario(name, db_path):

    initialize_database(db_path)

    session = SessionContext(
        employee_id="EMP101"
    )

    request = make_request()

    record_confirmed_booking(
        request,
        session,
        db_path
    )

    approved_hash = fixture_payload_hash(
        request,
        db_path
    )

    # Simulate another employee booking
    # the selected slot before us.
    if name == "booking_conflict":

        competitor = SessionContext(
            employee_id="EMP102"
        )

        competing_request = make_request()

        record_confirmed_booking(
            competing_request,
            competitor,
            db_path
        )

        competing_result = book_room(
            competing_request,
            competitor,
            db_path
        )

        assert (
            competing_result.status
            == ToolStatus.SUCCESS
        )

    before = database_snapshot(db_path)

    reliability = ReliabilityController(
        injector=FailureInjector(
            scripted_failures=[False]
        ),
        base_delay=0
    )

    if name == "unverified_outcome":

        recovery = RecoveryController(
            reliability_controller=reliability,
            reconciler=unavailable_reconciler
        )

    else:

        recovery = RecoveryController(
            reliability_controller=reliability
        )

    backend_calls = 0

    def operation():

        nonlocal backend_calls

        backend_calls += 1

        return book_room(
            request,
            session,
            db_path
        )

    result = recovery.execute_booking(
        request=request,
        session=session,
        approved_payload_hash=approved_hash,
        operation=operation,
        db_path=db_path,

        lose_response_after_commit=(
            name in (
                "lost_response_recovery",
                "unverified_outcome"
            )
        )
    )

    after = database_snapshot(db_path)

    new_bookings = (
        after["booking_count"]
        - before["booking_count"]
    )

    new_receipts = (
        after["receipt_count"]
        - before["receipt_count"]
    )

    print("\n" + "=" * 60)

    print("SCENARIO:", name)

    print("ACTION ID:", request.action_id)

    print("WORKFLOW ID:",
          reliability.state.workflow_id)

    print("=" * 60)

    for event in recovery.trace:

        print(
            event["event"],
            "| Status:",
            event["status"]
        )

    print("\nFINAL RESULT")

    print(result.model_dump_json(indent=2))

    print("Actual backend calls:", backend_calls)

    print("Bookings before:", before["booking_count"])

    print("Bookings after:", after["booking_count"])

    print("New bookings:", new_bookings)

    print("New receipts:", new_receipts)

    # Verify each scenario.
    if name == "booking_conflict":

        assert result.status == ToolStatus.CONFLICT

        assert new_bookings == 0

        assert new_receipts == 0

        assert result.data[
            "requires_fresh_proposal"
        ] is True

    elif name == "unverified_outcome":

        assert result.status == ToolStatus.UNCERTAIN

        assert new_bookings == 1

        assert new_receipts == 1

    else:

        assert result.status == ToolStatus.SUCCESS

        assert new_bookings == 1

        assert new_receipts == 1

        if name == "lost_response_recovery":

            assert result.data["verified"] is True

            assert result.data["reconciled"] is True

    assert backend_calls == 1

    evidence = {
        "scenario": name,

        "action_id": str(request.action_id),

        "result": result.model_dump(mode="json"),

        "backend_calls": backend_calls,

        "new_bookings": new_bookings,

        "new_receipts": new_receipts,

        "before": before,

        "after": after,

        "recovery_trace": recovery.trace,

        "reliability_trace":
            reliability.state.snapshot()
    }

    EVIDENCE_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    output = EVIDENCE_DIR / f"VA06_{name}.json"

    output.write_text(
        json.dumps(
            evidence,
            indent=2,
            default=str
        ),
        encoding="utf-8"
    )

    print("Evidence saved:", output)

    print("SCENARIO PASSED")


def main():

    scenarios = [
        "normal_booking",
        "booking_conflict",
        "lost_response_recovery",
        "unverified_outcome"
    ]

    with TemporaryDirectory() as folder:

        for scenario in scenarios:

            db_path = (
                Path(folder)
                / f"{scenario}.db"
            )

            run_scenario(
                scenario,
                db_path
            )

    print("\nALL 4 VA06 SCENARIOS PASSED")


if __name__ == "__main__":

    main()
