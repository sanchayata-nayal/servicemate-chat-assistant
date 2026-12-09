"""Compare compact and full-transcript inputs in the integrated booking flow."""

import argparse
from contextlib import closing
from datetime import date
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from evaluation.clock import frozen_clock
from evaluation.conversation_experiments import POLICY_CASES
from servicemate.agent import graph
from servicemate.agent.extract import CONTEXT_LIMIT, extract_turn
from servicemate.agent.router import POLICY
from servicemate.database.connection import connect
from servicemate.event_log import EventLogger
from servicemate.memory.short_term import render_messages
from servicemate.service import ConversationService

TODAY = date(2026, 12, 14)
EMPLOYEE = "EMP101"
REQUEST = "Book a room for 8 people with VC on 15 Dec."
DETAILS = "15:00 for 2 hours."
EXPECTED_FIELDS = {
    "booking_date": "2026-12-15", "start_time": "15:00",
    "duration_hours": 2, "capacity": 8, "equipment": ["vc"],
}


def checked_rows(svc, booking_id=None):
    with closing(connect(svc.office_db)) as db:
        count = db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
        saved = db.execute(
            "SELECT employee_id, booking_date, start_time, end_time, attendees, status "
            "FROM bookings WHERE booking_id = ?", (booking_id,),
        ).fetchone()
        return count, tuple(saved) if saved else None


def compare_booking(directory, logger, policy_turns, strategy):
    case_id = f"{policy_turns}-policy-turns-{strategy}"
    svc = ConversationService(
        directory / f"{case_id}-memory.db", directory / f"{case_id}-office.db",
        provider="mock", prompt_version="v2", max_output_tokens=1200, direct_policy=True,
        logger=logger, case_id=case_id, session_id=case_id,
    )
    try:
        thread, _ = svc.new_visit(EMPLOYEE, TODAY)
        for index in range(policy_turns):
            reply = svc.handle_turn(EMPLOYEE, thread, POLICY_CASES[index % len(POLICY_CASES)], TODAY)
            assert reply.reply == POLICY and not reply.tool_calls

        before, _ = checked_rows(svc)
        for text in (REQUEST, DETAILS):
            if strategy == "full_history":
                transcript = render_messages(svc.transcript(EMPLOYEE, thread))
                with patch.object(graph, "extract_turn", partial(extract_turn, prior_dialogue=transcript)):
                    result = svc.handle_turn(EMPLOYEE, thread, text, TODAY)
            else:
                result = svc.handle_turn(EMPLOYEE, thread, text, TODAY)

        proposal = result.pending_proposal or {}
        matched = sum(proposal.get(key) == value for key, value in EXPECTED_FIELDS.items())
        before_approval, _ = checked_rows(svc)
        approval = svc.handle_turn(EMPLOYEE, thread, "Yes.", TODAY)
        after, saved = checked_rows(svc, approval.booking_id)
        expected = (EMPLOYEE, "2026-12-15", "15:00", "17:00", 8, "CONFIRMED")
        completed = matched == len(EXPECTED_FIELDS) and before_approval == before and after == before + 1 and saved == expected
        logger.write("case_result", case_id=case_id, session_id=case_id,
                     outcome="COMPLETED" if completed else "NOT_COMPLETED", data={
                         "strategy": strategy, "prior_policy_turns": policy_turns, "fields_matched": matched,
                         "fields_checked": len(EXPECTED_FIELDS), "before": before,
                         "before_approval": before_approval, "after": after, "verified_booking": saved == expected,
                     })
        print(f"{case_id}: {matched}/{len(EXPECTED_FIELDS)} proposal fields, {after - before} new booking(s)")
    finally:
        svc.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    args = parser.parse_args()
    args.log.parent.mkdir(parents=True, exist_ok=True)
    with args.log.open("x", encoding="utf-8"):
        pass
    logger = EventLogger(args.log, run_id=args.log.stem)
    logger.write("run_start", suite="integrated_context_budget",
                 settings={"context_limit": CONTEXT_LIMIT, "reply_reserve": 1200,
                           "strategies": ["compact", "full_history"], "model": "servicemate-offline-rules"})
    with TemporaryDirectory(prefix="servicemate-context-") as work, frozen_clock(TODAY.isoformat()):
        for turns in (2, 40):
            for strategy in ("compact", "full_history"):
                compare_booking(Path(work), logger, turns, strategy)
    logger.write("run_end", cases=4)


if __name__ == "__main__":
    main()
