"""Compare a slot taken between approval and write using the same starting fixture."""
import argparse
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from evaluation.clock import frozen_clock
from servicemate.database.connection import connect
from servicemate.event_log import EventLogger
from servicemate.schemas.actions import BookingInput, SessionContext, ToolStatus
from servicemate.service import ConversationService
from servicemate.tools.booking import book_room
from servicemate.tools.confirmation import record_confirmed_action

TODAY = date(2026, 12, 14)
REQUEST = "Book Kaveri on 15 Dec at 15:00 for 1 hour for 6 people with VC. Another room is fine."


def count_new_for_employee(db):
    with closing(connect(db)) as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM bookings WHERE employee_id = 'EMP101'",
        ).fetchone()[0]


def demo(path, mode, run_id):
    log_path = Path("logs") / f"{run_id}.jsonl"
    if log_path.exists():
        raise ValueError(f"Choose a new run ID: {log_path}")
    logger = EventLogger(log_path, run_id=run_id)
    svc = ConversationService(
        path / f"{mode}-memory.db", path / f"{mode}-office.db", provider="mock",
        mode=mode, logger=logger, case_id="M08-COLLISION", session_id=f"collision-{mode}",
    )
    logger.write("run_start", suite="post_proposal_collision", settings={"mode": mode, "model": svc.model.model_id})
    with frozen_clock(TODAY.isoformat()):
        try:
            conversation, _ = svc.new_visit("EMP101", TODAY)
            before = count_new_for_employee(svc.office_db)
            first = svc.handle_turn("EMP101", conversation, REQUEST, TODAY)
            assert first.pending_proposal and first.pending_proposal["room_name"] == "Kaveri"
            payload = {k: first.pending_proposal[k] for k in BookingInput.model_fields if k != "action_id"}
            other = BookingInput(**payload, action_id=uuid4())
            competitor = SessionContext(employee_id="EMP102")
            record_confirmed_action(other, competitor, svc.office_db)
            assert book_room(other, competitor, svc.office_db).status == ToolStatus.SUCCESS
            logger.write("fixture_collision", outcome="occupancy_changed", data={"room": "Kaveri"})
            conflict = svc.handle_turn("EMP101", conversation, "yes", TODAY)
            assert count_new_for_employee(svc.office_db) == before
            final = svc.handle_turn("EMP101", conversation, "yes", TODAY) if conflict.pending_proposal else conflict
            after = count_new_for_employee(svc.office_db)
            assert after - before == (1 if mode == "react" else 0)
            logger.write(
                "case_result", case_id="M08-COLLISION", outcome="PASS",
                session_id=f"collision-{mode}", data={
                    "user_turns": 3 if conflict.pending_proposal else 2, "new_bookings": after - before,
                    "new_action_id": conflict.pending_proposal["action_id"] if conflict.pending_proposal else None,
                    "booking_id": final.booking_id,
                },
            )
            print(f"{mode}: {after - before} new booking, {'3 turns' if conflict.pending_proposal else '2 turns'}")
        finally:
            svc.close()
    logger.write("run_end")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-prefix", required=True)
    args = parser.parse_args()
    if not args.run_prefix.replace("-", "").isalnum():
        parser.error("Run prefixes use letters, digits and hyphens.")
    with TemporaryDirectory(prefix="servicemate-conflict-") as directory:
        for mode in ("fixed", "react"):
            demo(Path(directory), mode, f"{args.run_prefix}-{mode}")


if __name__ == "__main__":
    main()
