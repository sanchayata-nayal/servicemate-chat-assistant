"""N06 - event log: structure, redaction and tamper detection."""
import json

from servicemate.event_log import EventLogger, read_log, redact_text, verify_log


def test_events_have_required_fields(tmp_path):
    log = EventLogger(tmp_path / "r.jsonl", run_id="R-TEST")
    log.llm_call(name="model-x", settings={"temperature": 0}, latency_ms=12.5, input_tokens=100,
                 output_tokens=20, case_id="TC01", session_id="S1")
    log.tool_call(name="book_room", latency_ms=3, outcome="SUCCESS", case_id="TC01")
    rows = read_log(tmp_path / "r.jsonl")
    assert [r["seq"] for r in rows] == [1, 2]
    assert rows[0]["total_tokens"] == 120 and rows[0]["run_id"] == "R-TEST"
    for key in ("ts", "event", "case_id", "name", "latency_ms", "outcome", "prev_hash"):
        assert key in rows[0]


def test_secrets_and_personal_values_are_redacted(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.supersecretvalue123456")
    log = EventLogger(tmp_path / "r.jsonl")
    log.write("note", data={"text": "key AQ.supersecretvalue123456 mail a.b@example.com call 9876543210",
                            "preference_value": "prefers Kaveri", "full_name": "Arjun Menon"})
    raw = (tmp_path / "r.jsonl").read_text()
    for leaked in ("supersecret", "a.b@example.com", "9876543210", "prefers Kaveri", "Arjun Menon"):
        assert leaked not in raw


def test_redact_keeps_normal_text():
    assert redact_text("Book Kaveri at 15:00 for 6") == "Book Kaveri at 15:00 for 6"


def test_edit_is_detected(tmp_path):
    path = tmp_path / "r.jsonl"
    log = EventLogger(path)
    for i in range(3):
        log.tool_call(name="book_room", outcome="SUCCESS", latency_ms=i)
    assert verify_log(path)[0]
    lines = path.read_text().splitlines()
    rec = json.loads(lines[1]); rec["outcome"] = "CONFLICT"
    lines[1] = json.dumps(rec)
    path.write_text("\n".join(lines) + "\n")
    ok, msg = verify_log(path)
    assert not ok and "line 3" in msg


def test_deleted_line_is_detected(tmp_path):
    path = tmp_path / "r.jsonl"
    log = EventLogger(path)
    for i in range(3):
        log.tool_call(name="x", outcome="SUCCESS")
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert not verify_log(path)[0]


def test_logger_resumes_chain_after_restart(tmp_path):
    path = tmp_path / "r.jsonl"
    EventLogger(path).tool_call(name="x", outcome="SUCCESS")
    EventLogger(path).tool_call(name="y", outcome="SUCCESS")  # new process, same file
    assert verify_log(path)[0]
