"""A01 evidence - stop at the approval question, restart, resume, book once.

Each phase is a separate Python process, so nothing survives in RAM:

    python -m scripts.memory_restart_demo --phase start  --workdir evidence/A01/run
    python -m scripts.memory_restart_demo --phase resume --workdir evidence/A01/run
    python -m scripts.memory_restart_demo --phase replay --workdir evidence/A01/run

or all three plus the checks in one go:

    python -m scripts.memory_restart_demo --all --workdir evidence/A01/run
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from servicemate.office_policy import next_booking_day

EMPLOYEE = "EMP101"
CONVERSATION = "conv-a01-demo"


def _paths(workdir: Path) -> tuple[Path, Path, Path]:
    workdir.mkdir(parents=True, exist_ok=True)
    return workdir / "office.db", workdir / "memory.db", workdir / "trace.jsonl"


def _log(trace: Path, event: dict) -> None:
    with trace.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, default=str) + "\n")


def _booking_count(office_db: Path) -> int:
    conn = sqlite3.connect(office_db)
    try:
        return conn.execute("SELECT COUNT(*) FROM bookings WHERE employee_id = ?", (EMPLOYEE,)).fetchone()[0]
    finally:
        conn.close()


def phase(name: str, workdir: Path) -> dict:
    from servicemate.memory.checkpoints import open_checkpointer, pending_interrupt
    from servicemate.memory.stub_graph import build_booking_graph, resume_booking, start_booking
    from servicemate.tools.database import initialize_database

    office_db, memory_db, trace = _paths(workdir)
    saver = open_checkpointer(memory_db)
    graph = build_booking_graph(saver, office_db)
    out: dict = {"phase": name, "employee_id": EMPLOYEE, "conversation_id": CONVERSATION}

    if name == "start":
        initialize_database(office_db)
        tomorrow = next_booking_day(datetime.now(ZoneInfo("Asia/Kolkata")).date()).isoformat()
        request = {"room_name": "Kaveri", "booking_date": tomorrow, "start_time": "15:00",
                   "duration_hours": 0.5, "capacity": 6, "equipment": ["VC"]}
        proposal = start_booking(graph, EMPLOYEE, CONVERSATION, request,
                                 "Book Kaveri tomorrow 15:00-15:30 for six with video conferencing",
                                 session_date=datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat())
        out["pending_proposal"] = proposal["proposal"]
        out["bookings_before_approval"] = _booking_count(office_db)
    elif name == "resume":
        pending = pending_interrupt(graph, EMPLOYEE, CONVERSATION)
        out["pending_proposal_after_restart"] = pending["proposal"] if pending else None
        state = resume_booking(graph, EMPLOYEE, CONVERSATION, "yes")
        out["status"] = state.get("status")
        out["result"] = state.get("result")
        out["bookings_after_approval"] = _booking_count(office_db)
    elif name == "replay":
        pending = pending_interrupt(graph, EMPLOYEE, CONVERSATION)
        out["pending_after_completion"] = pending
        try:
            state = resume_booking(graph, EMPLOYEE, CONVERSATION, "yes")
            out["status"] = state.get("status")
        except Exception as exc:  # a finished thread may reject a resume
            out["replay_error"] = type(exc).__name__
        out["bookings_after_replay"] = _booking_count(office_db)
    saver.conn.close()
    _log(trace, out)
    return out


def run_all(workdir: Path) -> dict:
    from servicemate.memory.checkpoints import checkpoint_trace

    for f in _paths(workdir):
        if f.exists():
            f.unlink()
    results = {}
    for name in ("start", "resume", "replay"):
        proc = subprocess.run([sys.executable, "-m", "scripts.memory_restart_demo", "--phase", name,
                               "--workdir", str(workdir)], capture_output=True, text=True, check=True)
        results[name] = json.loads(proc.stdout.strip().splitlines()[-1])
    start, resume, replay = results["start"], results["resume"], results["replay"]
    checks = {
        "zero_bookings_before_approval": start["bookings_before_approval"] == 0,
        "same_proposal_after_restart": start["pending_proposal"] == resume["pending_proposal_after_restart"],
        "same_action_id_after_restart":
            start["pending_proposal"]["action_id"] == resume["pending_proposal_after_restart"]["action_id"],
        "approval_creates_one_booking": resume["bookings_after_approval"] == 1 and resume["status"] == "booked",
        "replay_creates_no_extra_booking": replay["bookings_after_replay"] == 1,
    }
    summary = {"checks": checks, "all_passed": all(checks.values()), "phases": results,
               "checkpoint_trace": checkpoint_trace(_paths(workdir)[1], EMPLOYEE, CONVERSATION)}
    (workdir / "summary.json").write_text(json.dumps(summary, indent=2, default=str))
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["start", "resume", "replay"])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--workdir", default="evidence/A01/run")
    args = ap.parse_args()
    workdir = Path(args.workdir)
    if args.all:
        summary = run_all(workdir)
        for k, v in summary["checks"].items():
            print(f"{'PASS' if v else 'FAIL'}  {k}")
        print(f"\nBooking ID: {summary['phases']['resume']['result']['data'].get('booking_id')}")
        print(f"Action ID:  {summary['phases']['start']['pending_proposal']['action_id']}")
        print(f"Summary written to {workdir / 'summary.json'}")
        sys.exit(0 if summary["all_passed"] else 1)
    print(json.dumps(phase(args.phase, workdir), default=str))


if __name__ == "__main__":
    main()
