"""N06 - evaluator: the database decides, not the wording of the reply."""
import sqlite3
from uuid import uuid4

import pytest

from evaluation import run as runner
from evaluation.clock import frozen_clock
from evaluation.scoring import claims_success, false_success
from servicemate.database.loader import load_csv_dir
from servicemate.event_log import EventLogger, verify_log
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

    responses = iter([
        {"reply": "Booked Kaveri.", "tool_calls": [
            {"name": "book_room", "status": "SUCCESS", "action_id": str(request.action_id)},
        ]},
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
    assert not false_success("Nothing was booked.", [], db)


def test_frozen_clock_moves_session_date():
    import servicemate.schemas.actions as actions
    from zoneinfo import ZoneInfo
    with frozen_clock("2026-12-21"):
        assert actions.datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat() == "2026-12-21"
    assert actions.datetime.__name__ == "datetime"  # restored
