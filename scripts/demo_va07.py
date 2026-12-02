
import json

from pathlib import Path
from tempfile import TemporaryDirectory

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
    export_booking_calendar
)

from scripts.demo_va06 import (
    make_request,
    fixture_payload_hash,
    database_snapshot
)


BASE_DIR = Path(__file__).resolve().parents[1]

EVIDENCE_DIR = BASE_DIR / "evidence"

DEMO_EXPORT_DIR = (
    BASE_DIR / "exports" / "va07_demo"
)


def prepare_booking(db_path):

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

    return (
        request,
        session,
        approved_hash
    )


def inspect_calendar(file_path):

    calendar = Calendar.from_ical(
        Path(file_path).read_bytes()
    )

    for event in calendar.walk("VEVENT"):

        print("\nCALENDAR CONTENTS")

        print("UID:", event.get("UID"))

        print("Title:", event.get("SUMMARY"))

        print("Location:", event.get("LOCATION"))

        print(
            "Start UTC:",
            event.decoded("DTSTART")
        )

        print(
            "End UTC:",
            event.decoded("DTEND")
        )

        print("Status:", event.get("STATUS"))

        print(
            "Description:",
            event.get("DESCRIPTION")
        )


def run_scenario(
    scenario,
    db_path,
    export_dir
):

    request, session, approved_hash = (
        prepare_booking(db_path)
    )

    # Scenario 1: Normal confirmed booking.
    if scenario == "normal_booking":

        booking_result = book_room(
            request,
            session,
            db_path
        )

    # Scenario 2: No booking was committed.
    elif scenario == "unconfirmed_booking":

        booking_result = ToolResult(
            status=ToolStatus.INVALID_INPUT,

            message="Booking not confirmed."
        )

    # Scenario 3: Backend booking failed.
    elif scenario == "failed_booking":

        booking_result = ToolResult(
            status=ToolStatus.TEMPORARY_FAILURE,

            message="Simulated backend failure."
        )

    # Scenario 4: Booking cancelled.
    elif scenario == "cancelled_booking":

        booking_result = book_room(
            request,
            session,
            db_path
        )

        assert (
            booking_result.status
            == ToolStatus.SUCCESS
        )

        # Test fixture only:
        # simulate an already cancelled booking
        # inside the isolated demonstration DB.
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

    # Scenario 5: VA06 lost response recovery.
    elif scenario == "reconciled_booking":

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

    else:

        raise ValueError(
            "Unknown scenario."
        )

    # Capture database state before export.
    before = database_snapshot(db_path)

    result = export_booking_calendar(
        booking_result,
        request,
        session,
        approved_hash,
        db_path,
        export_dir
    )

    # Capture database state after export.
    after = database_snapshot(db_path)

    print("\n" + "=" * 60)

    print("SCENARIO:", scenario)

    print("ACTION ID:", request.action_id)

    print("=" * 60)

    print(
        "Booking status:",
        booking_result.status.value
    )

    print(
        "Export status:",
        result.status.value
    )

    print(
        result.model_dump_json(indent=2)
    )

    print(
        "Bookings before export:",
        before["booking_count"]
    )

    print(
        "Bookings after export:",
        after["booking_count"]
    )

    # Calendar export must not change bookings
    # or action receipts.
    assert before == after

    expected_success = scenario in (
        "normal_booking",
        "reconciled_booking"
    )

    if expected_success:

        assert (
            result.status
            == ToolStatus.SUCCESS
        )

        assert result.data["exported"] is True

        path = Path(
            result.data["file_path"]
        )

        assert path.exists()

        assert path.suffix == ".ics"

        inspect_calendar(path)

    else:

        assert result.status != ToolStatus.SUCCESS

        assert result.data["exported"] is False

        assert not list(
            export_dir.glob("*.ics")
        )

    evidence = {
        "scenario": scenario,

        "action_id": str(
            request.action_id
        ),

        "booking_result":
            booking_result.model_dump(
                mode="json"
            ),

        "export_result":
            result.model_dump(
                mode="json"
            ),

        "database_unchanged":
            before == after,

        "bookings_before":
            before["booking_count"],

        "bookings_after":
            after["booking_count"]
    }

    EVIDENCE_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    evidence_path = (
        EVIDENCE_DIR
        / f"VA07_{scenario}.json"
    )

    evidence_path.write_text(
        json.dumps(
            evidence,
            indent=2,
            default=str
        ),
        encoding="utf-8"
    )

    print("Database unchanged: True")

    print("SCENARIO PASSED")


def main():

    scenarios = [
        "normal_booking",
        "unconfirmed_booking",
        "failed_booking",
        "cancelled_booking",
        "reconciled_booking"
    ]

    with TemporaryDirectory() as folder:

        root = Path(folder)

        for scenario in scenarios:

            db_path = (
                root / f"{scenario}.db"
            )

            if scenario in (
                "normal_booking",
                "reconciled_booking"
            ):

                # Retain successful calendar files
                # as assignment evidence.
                export_dir = (
                    DEMO_EXPORT_DIR / scenario
                )

            else:

                export_dir = (
                    root / scenario
                )

            run_scenario(
                scenario,
                db_path,
                export_dir
            )

    print("\n" + "=" * 60)

    print("ALL 5 VA07 SCENARIOS PASSED")

    print("=" * 60)


if __name__ == "__main__":

    main()
