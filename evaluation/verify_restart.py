"""Verify approval and memory in separate Python processes using disposable databases."""
import argparse
from contextlib import closing
from datetime import date
import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory

from evaluation.clock import frozen_clock
from servicemate.database.connection import connect
from servicemate.event_log import EventLogger
from servicemate.service import ConversationService

PHASE_DATES = {"start": "2026-12-14", "approve": "2026-12-14", "update": "2026-12-21",
               "forget": "2026-12-28", "inspect": "2026-12-28"}
EMPLOYEE = "EMP101"


def inspect_bookings(db, booking_id=None):
    with closing(connect(db)) as conn:
        if booking_id is None:
            return conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
        row = conn.execute("SELECT employee_id, attendees, status FROM bookings WHERE booking_id=?",
                           (booking_id,)).fetchone()
        return tuple(row) if row else None


def run_phase(work, run_id, phase):
    control = work / "proposal.json"
    logger = EventLogger(Path("logs") / f"{run_id}.jsonl", run_id=run_id)
    svc = ConversationService(work / "memory.db", work / "office.db", provider="mock",
                              logger=logger, case_id="M08-RESTART", session_id=f"restart-{phase}")
    day = date.fromisoformat(PHASE_DATES[phase])
    with frozen_clock(day.isoformat()):
        try:
            if phase == "start":
                conv, _ = svc.new_visit(EMPLOYEE, day)
                svc.handle_turn(EMPLOYEE, conv, "I prefer Kaveri.", day)
                svc.handle_turn(EMPLOYEE, conv, "Yes, remember that.", day)
                turn = svc.handle_turn(
                    EMPLOYEE, conv, "Book my usual room on 15 Dec at 15:00 for an hour for 8 people.", day,
                )
                assert turn.pending_proposal and inspect_bookings(svc.office_db) == 200
                action_id = turn.pending_proposal["action_id"]
                control.write_text(json.dumps({"conversation": conv, "action_id": action_id}), encoding="utf-8")
                data = {"rows": 200, "action_id": action_id}
            elif phase == "approve":
                state = json.loads(control.read_text(encoding="utf-8"))
                conv = state["conversation"]
                assert svc.pending_proposal(EMPLOYEE, conv)["action_id"] == state["action_id"]
                turn = svc.handle_turn(EMPLOYEE, conv, "yes", day)
                assert inspect_bookings(svc.office_db, turn.booking_id) == (EMPLOYEE, 8, "CONFIRMED")
                svc.handle_turn(EMPLOYEE, conv, "yes", day)
                assert inspect_bookings(svc.office_db) == 201
                data = {"rows": 201, "booking_id": turn.booking_id, "action_id": state["action_id"]}
            elif phase == "update":
                conv, reply = svc.new_visit(EMPLOYEE, day)
                assert "Kaveri" in reply
                svc.handle_turn(EMPLOYEE, conv, "I prefer Kabini now.", day)
                assert svc.memory.get_preference(EMPLOYEE, "preferred_room") == "Kabini"
                data = {"recalled_prior_event": True, "updated_saved_preference": True}
            elif phase == "forget":
                conv, _ = svc.new_visit(EMPLOYEE, day)
                assert svc.memory.get_preference(EMPLOYEE, "preferred_room") == "Kabini"
                svc.handle_turn(EMPLOYEE, conv, "Please forget my room preference.", day)
                assert svc.memory.get_preference(EMPLOYEE, "preferred_room") is None
                data = {"forgot_saved_preference": True}
            else:
                assert svc.memory.get_preference(EMPLOYEE, "preferred_room") is None
                assert not svc.memory.get_preferences("EMP102")
                data = {"forgotten_after_restart": True, "employee_isolation": True}
            logger.write("restart_check", case_id="M08-RESTART", phase=phase, date=day.isoformat(),
                         outcome="PASS", data=data)
            print(f"{phase}: PASS", flush=True)
        finally:
            svc.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--phase", choices=PHASE_DATES)
    parser.add_argument("--work", type=Path)
    args = parser.parse_args()
    if not args.run_id.replace("-", "").isalnum():
        parser.error("Run IDs use letters, digits and hyphens.")
    if args.phase:
        if args.work is None:
            parser.error("--phase requires --work")
        run_phase(args.work, args.run_id, args.phase)
        return
    if (Path("logs") / f"{args.run_id}.jsonl").exists():
        parser.error("Choose a new run ID.")
    with TemporaryDirectory(prefix="servicemate-fresh-process-") as temp:
        for phase in PHASE_DATES:
            run([sys.executable, "-m", "evaluation.verify_restart", "--run-id", args.run_id,
                 "--phase", phase, "--work", temp], check=True)


if __name__ == "__main__":
    main()
