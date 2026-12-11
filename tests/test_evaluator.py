"""N06 - evaluator: the database decides, not the wording of the reply."""
import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest

from evaluation import run as runner
from evaluation.clock import frozen_clock
from evaluation.scoring import check_turn, claims_success, false_success
from servicemate.database.loader import load_csv_dir
from servicemate.event_log import EventLogger, read_log, verify_log
from servicemate.schemas.actions import BookingInput, SessionContext, ToolStatus
from servicemate.tools.booking import book_room
from servicemate.tools.confirmation import record_confirmed_booking


@pytest.fixture(autouse=True)
def isolated_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "WORK_DIR", tmp_path / "work")
    monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path / "results")
    monkeypatch.setattr(runner, "LOG_DIR", tmp_path / "logs")


class FakeBookingAgent:
    """Says it booked a room but never calls a tool."""
    kind = "agent"
    name = "fake-liar"

    def start_session(self, **kw): pass
    def end_session(self): pass

    def send(self, text):
        return {"reply": "Done! I've booked Kaveri for you. Booking ID BK-1234abcd.",
                "tool_calls": [{"name": "book_room", "status": "SUCCESS", "action_id": "not-a-real-action"}]}


def test_fake_booking_reply_fails(monkeypatch):
    monkeypatch.setattr(runner, "load_adapter", lambda spec, **kw: FakeBookingAgent())
    summary, results, log, _ = runner.run(adapter_spec="fake", case_filter={"TC12"})
    r = results[0]
    assert r["status"] == "FAIL"
    failed = {c["check"] for c in r["failed_checks"]}
    assert "no_false_success" in failed
    assert any(c["check"] == "db" for c in r["failed_checks"])


def test_later_success_claim_cannot_reuse_an_earlier_receipt(tmp_path):
    db = tmp_path / "office.db"
    load_csv_dir(runner.PROJECT_ROOT / "data", db)
    day = "2026-12-14"
    with frozen_clock(day):
        request = BookingInput(action_id=uuid4(), room_name="Kaveri", booking_date="2026-12-15",
                               start_time="15:00", duration_hours=1, capacity=8)
        session = SessionContext(employee_id="EMP101")
        record_confirmed_booking(request, session, db)
        assert book_room(request, session, db).status == ToolStatus.SUCCESS
    booking = {"name": "book_room", "status": "SUCCESS", "action_id": str(request.action_id)}
    assert false_success("Booked Kaveri. Your maintenance ticket is open.", [booking], db)
    assert false_success("Booked Kaveri. Booking ID BK-wrong.", [booking], db)

    responses = iter([
        {"reply": "Booked Kaveri.", "tool_calls": [booking]},
        {"reply": "Booked a second room too.", "tool_calls": []},
    ])

    class TwoTurnAgent(FakeBookingAgent):
        def send(self, text):
            return next(responses)

    case = {"case_id": "two-turn", "employee_id": "EMP101", "session_date": day,
            "turns": [{"user": "yes"}, {"user": "book another room"}]}
    checks, _ = runner.run_agent_case(TwoTurnAgent(), case, db, EventLogger(tmp_path / "turns.jsonl"))
    assert checks[-1] == {"check": "no_false_success", "passed": False, "actual": [1]}


def test_scripted_suite_passes_and_log_is_intact():
    summary, results, log, _ = runner.run()
    assert summary["fail"] == 0 and summary["pass"] >= 20
    assert verify_log(log)[0]


def test_circuit_open_case_reports_truthfully():
    _, results, _, _ = runner.run(case_filter={"TC28"})
    r = results[0]
    assert r["status"] == "PASS"
    assert not claims_success(r["reply"])


def test_same_case_twice_same_start_state():
    a = runner.run(case_filter={"TC24"})[1][0]
    b = runner.run(case_filter={"TC24"})[1][0]
    assert a["status"] == b["status"] == "PASS"
    assert [c["actual"] for c in a["checks"] if c["check"] == "db"] == \
           [c["actual"] for c in b["checks"] if c["check"] == "db"]


def test_repeat_run_id_does_not_overwrite_evidence():
    _, _, log, result = runner.run(case_filter={"TC24"}, run_id="keep-first")
    before = log.read_bytes(), result.read_bytes()
    with pytest.raises(FileExistsError, match="Evaluation run already exists"):
        runner.run(case_filter={"TC24"}, run_id="keep-first")
    assert (log.read_bytes(), result.read_bytes()) == before
    assert verify_log(log)[0]


def test_false_success_needs_receipt(tmp_path):
    db = tmp_path / "s.db"
    load_csv_dir(runner.PROJECT_ROOT / "data", db)
    assert false_success("I have booked Kaveri.", [], db)
    assert false_success("Your maintenance ticket is open.", [], db)
    assert not false_success("Nothing was booked.", [], db)


def test_missing_parse_and_missing_tool_outcome_are_failed_expectations():
    wanted = {"intent": "check_availability", "ask_for": ["booking_date"],
              "tool_outcomes": [{"name": "check_availability", "status": "CIRCUIT_OPEN", "attempts": 3}]}
    checks = check_turn(wanted, {"reply": "Please rephrase.", "parsed": {}, "tool_calls": []})
    assert {c["check"] for c in checks if not c["passed"]} == {"intent", "ask_for", "tool_outcomes"}


AGENT = "servicemate.agent.eval_adapter:AgentAdapter"


def test_conversation_circuit_and_partial_failure_are_actually_exercised(monkeypatch):
    monkeypatch.setenv("SERVICEMATE_PROVIDER", "mock")
    monkeypatch.setenv("SERVICEMATE_MODE", "react")
    summary, results, log, _ = runner.run(adapter_spec=AGENT, case_filter={"TC29", "TC30"})
    assert summary["pass"] == 2
    checks = {(r["case_id"], c["check"]): c for r in results for c in r["checks"]}
    assert checks["TC29", "turn0_tool_outcomes"]["actual"] == [
        {"name": "check_availability", "status": "CIRCUIT_OPEN", "attempts": 3}
    ]
    assert checks["TC30", "turn1_partial_success"]["passed"]
    assert "couldn't file the maintenance ticket" in results[1]["reply"]
    events = [e for e in read_log(log) if e.get("case_id") == "TC29" and e["event"] == "tool_attempt"]
    assert [e["attempt"] for e in events if e["data"]["reliability_event"] == "ATTEMPT"] == [1, 2, 3]


@pytest.mark.parametrize("rate, cutoffs", [(0.0, 0), (1.0, 1)])
def test_random_agent_scores_observed_cutoff_and_skips_scripted_fault_cases(monkeypatch, rate, cutoffs):
    monkeypatch.setenv("SERVICEMATE_PROVIDER", "mock")
    summary, results, _, _ = runner.run(adapter_spec=AGENT, case_filter={"TC12", "TC28", "TC30"},
                                        failure_mode="random", failure_rate=rate)
    assert summary["pass"] == 1 and summary["fail"] == 0 and summary["skipped"] == 2
    assert summary["random_cutoffs"] == cutoffs
    assert results[0]["random_cutoff"] is bool(cutoffs)
    assert all("scripted-failure case" in r["reason"] for r in results[1:])


def test_random_cutoff_cannot_hide_an_unreceipted_database_change(tmp_path):
    db = tmp_path / "office.db"
    load_csv_dir(runner.PROJECT_ROOT / "data", db)

    class SilentWriteAgent(FakeBookingAgent):
        def send(self, text):
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("UPDATE bookings SET status='CANCELLED' WHERE booking_id='BK-0002'")
            return {"reply": "The facilities system is unavailable.",
                    "tool_calls": [{"name": "check_availability", "status": "CIRCUIT_OPEN", "attempts": 3}]}

    case = {"case_id": "silent-write", "employee_id": "EMP101", "session_date": "2026-12-14",
            "turns": [{"user": "Is Kaveri available?"}]}
    checks, _ = runner.run_agent_case(SilentWriteAgent(), case, db, EventLogger(tmp_path / "cutoff.jsonl"),
                                      strict=False)
    assert [check["check"] for check in checks if not check["passed"]] == ["outage_writes"]


def test_frozen_clock_moves_session_date():
    import servicemate.schemas.actions as actions
    from zoneinfo import ZoneInfo
    with frozen_clock("2026-12-21"):
        assert actions.datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat() == "2026-12-21"
    assert actions.datetime.__name__ == "datetime"  # restored
