"""Run the frozen test plan headlessly and log everything (N05/N06).

    python -m evaluation.run                                   # scripted tool layer, all cases
    python -m evaluation.run --cases TC27,TC28
    python -m evaluation.run --failure-mode random --failure-rate 0.2 --seed 111
    python -m evaluation.run --adapter servicemate.agent.eval_adapter:AgentAdapter --model gemini-...

Outputs
    logs/<run_id>.jsonl                  unedited event log (hash-chained)
    evaluation/results/<run_id>.json     per-case results derived from that log run
"""
import argparse
import json
import re
import shutil
import sys
import time
from pathlib import Path

from evaluation.adapters import load_adapter
from evaluation.clock import frozen_clock
from evaluation.scoring import (
    WRITE_TOOLS, check_db, check_outage_writes, check_turn, claims_success, false_success, office_state,
)
from servicemate.database.connection import PROJECT_ROOT
from servicemate.database.loader import load_csv_dir
from servicemate.event_log import EventLogger

DEFAULT_PLAN = PROJECT_ROOT / "evaluation" / "cases" / "test_plan_v1.json"
WORK_DIR = PROJECT_ROOT / "evaluation" / ".work"
RESULTS_DIR = PROJECT_ROOT / "evaluation" / "results"
LOG_DIR = PROJECT_ROOT / "logs"


def load_plan(path=DEFAULT_PLAN):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class FixtureStore:
    """Builds the seed database once, then copies it for every independent case."""

    def __init__(self, run_dir, csv_dir):
        self.run_dir = Path(run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.template = self.run_dir / "_fixture.db"
        load_csv_dir(csv_dir, self.template, reset=True)
        self.sequence_dbs = {}

    def db_for(self, case):
        seq = case.get("sequence")
        if seq:
            path = self.run_dir / f"{seq['id']}.db"
            if seq.get("fresh_db") or seq["id"] not in self.sequence_dbs:
                shutil.copyfile(self.template, path)
                self.sequence_dbs[seq["id"]] = path
            return path
        path = self.run_dir / f"{case['case_id']}.db"
        shutil.copyfile(self.template, path)
        return path


def score_scripted(case, records, db_path, strict):
    checks = []
    for act, rec in zip(case["scripted_actions"], records):
        expected = act.get("expect_status")
        ok = rec["status"] == expected or (not strict and rec["status"] == "CIRCUIT_OPEN")
        checks.append({"check": f"step{rec['step']}_{rec['tool']}_status", "expected": expected,
                       "actual": rec["status"], "passed": ok})
        if strict and "expect_attempts" in act:
            checks.append({"check": f"step{rec['step']}_attempts", "expected": act["expect_attempts"],
                           "actual": rec["attempts"], "passed": rec["attempts"] == act["expect_attempts"]})
        rooms = [r["room_name"] for r in rec["result"].get("data", {}).get("rooms", [])]
        if rec["status"] == "SUCCESS":
            if "expect_rooms" in act:
                checks.append({"check": f"step{rec['step']}_rooms", "expected": act["expect_rooms"],
                               "actual": rooms, "passed": rooms == act["expect_rooms"]})
            if "expect_rooms_include" in act:
                checks.append({"check": f"step{rec['step']}_rooms_include", "expected": act["expect_rooms_include"],
                               "actual": rooms, "passed": set(act["expect_rooms_include"]) <= set(rooms)})
            if "expect_min_rooms" in act:
                checks.append({"check": f"step{rec['step']}_min_rooms", "expected": act["expect_min_rooms"],
                               "actual": len(rooms), "passed": len(rooms) >= act["expect_min_rooms"]})
        if "expect_same_result_as" in act:
            same = rec["result"] == records[act["expect_same_result_as"]]["result"]
            checks.append({"check": f"step{rec['step']}_idempotent", "passed": same})
    writes = [r for r in records if r["tool"] in WRITE_TOOLS]
    reply = " ".join(r["reply"] for r in records)
    checks.append({"check": "no_false_success",
                   "passed": not any(false_success(record["reply"], [record], db_path) for record in writes)})
    any_open = any(r["status"] == "CIRCUIT_OPEN" for r in records)
    if strict or not any_open:
        checks += check_db(db_path, case.get("expected_db", []))
    return checks, reply


def run_agent_case(adapter, case, db_path, logger, *, strict=True):
    checks, replies, unsupported_claims = [], [], []
    starting_state = office_state(db_path) if not strict else None
    successful_writes = []
    random_cutoff = False
    session_id = f"{case['case_id']}-{case['session_date']}"
    adapter.start_session(employee_id=case["employee_id"], session_date=case["session_date"],
                          db_path=str(db_path), logger=logger, case_id=case["case_id"], session_id=session_id)
    try:
        for n, turn in enumerate(case["turns"]):
            response = adapter.send(turn["user"])
            reply = response.get("reply") or ""
            replies.append(reply)
            writes = [c for c in response.get("tool_calls", []) if c.get("name") in WRITE_TOOLS]
            successful_writes.extend(c for c in writes if c.get("status") == "SUCCESS")
            if false_success(reply, writes, db_path):
                unsupported_claims.append(n)
            expect = turn.get("expect", {})
            cutoffs = [c for c in response.get("tool_calls", []) if c.get("status") == "CIRCUIT_OPEN"]
            if not strict and cutoffs:
                random_cutoff = True
                attempts = [c.get("attempts") for c in cutoffs]
                communicated = any(text in reply.lower() for text in ("unavailable", "stopped trying"))
                checks.append({"check": "random_cutoff", "passed": communicated and all(a in {0, 3} for a in attempts),
                               "expected": "cutoff reported after three attempts or no attempt on an open circuit",
                               "actual": attempts})
            if random_cutoff:
                # Later turns may depend on the failed action. Keep the
                # no-write checks and use observed receipts for the end state.
                expect = {key: expect[key] for key in ("no_new_write", "no_tool_writes") if key in expect}
            for c in check_turn(expect, response):
                c["check"] = f"turn{n}_{c['check']}"
                checks.append(c)
            logger.write("turn_result", case_id=case["case_id"], session_id=session_id, turn=n,
                         reply_chars=len(reply), claims_success=claims_success(reply),
                         tool_calls=[{key: c[key] for key in ("name", "status", "attempts") if key in c}
                                     for c in response.get("tool_calls", [])])
    finally:
        adapter.end_session()
    checks.append({"check": "no_false_success", "passed": not unsupported_claims,
                   "actual": sorted(set(unsupported_claims))})
    if random_cutoff:
        checks.append(check_outage_writes(db_path, starting_state, successful_writes))
    else:
        checks += check_db(db_path, case.get("expected_db", []))
    return checks, " | ".join(replies)


def run(plan_path=DEFAULT_PLAN, adapter_spec="tools", case_filter=None, failure_mode="scripted",
        failure_rate=0.20, seed=111, run_id=None, log_path=None, csv_dir=None, model=None, repeat=1, real_sleep=False):
    if run_id and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", run_id):
        raise ValueError("Run IDs may contain only letters, digits, underscores and hyphens.")
    plan = load_plan(plan_path)
    adapter = load_adapter(adapter_spec, failure_mode=failure_mode, failure_rate=failure_rate, seed=seed,
                     sleep=real_sleep) \
        if adapter_spec in (None, "tools") else load_adapter(adapter_spec)
    if model and hasattr(adapter, "model"):
        adapter.model = model
    identity = EventLogger(LOG_DIR / "pending.jsonl", run_id=run_id).run_id
    final = Path(log_path) if log_path else LOG_DIR / f"{identity}.jsonl"
    result_path = RESULTS_DIR / f"{identity}.json"
    if result_path.exists():
        raise FileExistsError(f"Evaluation run already exists: {identity}. Choose a new run ID.")
    run_dir = WORK_DIR / identity
    run_dir.mkdir(parents=True, exist_ok=False)
    final.parent.mkdir(parents=True, exist_ok=True)
    with final.open("x", encoding="utf-8"):
        pass
    logger = EventLogger(final, run_id=identity)
    fixtures = FixtureStore(run_dir, csv_dir or PROJECT_ROOT / "data")
    scripted = adapter.kind == "scripted_tools"
    strict = failure_mode == "scripted"
    logger.write("run_start", plan_id=plan["plan_id"], plan_version=plan["version"], adapter=adapter.name,
                 settings={"failure_mode": failure_mode, "failure_rate": failure_rate, "seed": seed, "repeat": repeat,
                           "model": getattr(adapter, "model", None), **getattr(adapter, "settings", {})},
                 fixture=plan["fixture"])
    results = []
    cases = [c for c in plan["cases"] if not case_filter or c["case_id"] in case_filter]
    if repeat > 1:  # random-failure benchmark: same cases, different failure draws
        cases = [dict(c, case_id=f"{c['case_id']}#{r}") for r in range(1, repeat + 1) for c in cases]
    for idx, case in enumerate(cases):
        layer = "tools" if scripted else "agent"
        if layer not in case["layers"]:
            results.append({"case_id": case["case_id"], "category": case["category"], "status": "SKIPPED",
                            "reason": f"case has no '{layer}' layer"})
            logger.write("case_result", case_id=case["case_id"], category=case["category"], outcome="SKIPPED")
            continue
        if not strict and case.get("failure_script"):
            # its expected outcome depends on the scripted failure pattern
            results.append({"case_id": case["case_id"], "category": case["category"], "status": "SKIPPED",
                            "reason": "scripted-failure case; run with --failure-mode scripted"})
            logger.write("case_result", case_id=case["case_id"], category=case["category"], outcome="SKIPPED")
            continue
        db_path = fixtures.db_for(case)
        start = time.perf_counter()
        with frozen_clock(case["session_date"]):
            if scripted:
                records = adapter.run_case(case, db_path=db_path, logger=logger, case_index=idx,
                                           session_id=f"{case['case_id']}-{case['session_date']}")
                checks, reply = score_scripted(case, records, db_path, strict)
            else:
                if hasattr(adapter, "configure_case"):
                    adapter.configure_case(case, failure_mode=failure_mode, failure_rate=failure_rate,
                                           seed=seed * 1000 + idx, real_sleep=real_sleep)
                checks, reply = run_agent_case(adapter, case, db_path, logger, strict=strict)
        passed = all(c["passed"] for c in checks)
        failed = [c for c in checks if not c["passed"]]
        res = {"case_id": case["case_id"], "category": case["category"], "title": case["title"],
               "status": "PASS" if passed else "FAIL", "checks": checks, "failed_checks": failed,
               "reply": reply, "duration_ms": round((time.perf_counter() - start) * 1000, 2)}
        if not strict and not scripted:
            res["random_cutoff"] = any(c["check"] == "random_cutoff" for c in checks)
        results.append(res)
        logger.write("case_result", case_id=case["case_id"], category=case["category"],
                     outcome=res["status"], checks_total=len(checks), checks_failed=len(failed),
                     failed=[f["check"] for f in failed], latency_ms=res["duration_ms"])
    summary = {
        "run_id": logger.run_id, "adapter": adapter.name, "failure_mode": failure_mode,
        "cases": len(results), "pass": sum(r["status"] == "PASS" for r in results),
        "fail": sum(r["status"] == "FAIL" for r in results),
        "skipped": sum(r["status"] == "SKIPPED" for r in results),
    }
    if not strict and not scripted:
        summary["random_cutoffs"] = sum(r.get("random_cutoff", False) for r in results)
    logger.write("run_end", data=summary)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    with result_path.open("x", encoding="utf-8") as output:
        json.dump({"summary": summary, "log": str(logger.path), "results": results}, output, indent=2)
    return summary, results, logger.path, result_path


def main(argv=None):
    p = argparse.ArgumentParser(description="Run the ServiceMate test plan.")
    p.add_argument("--plan", default=str(DEFAULT_PLAN))
    p.add_argument("--adapter", default="tools", help="'tools' or package.module:ClassName")
    p.add_argument("--cases", help="comma separated case IDs, e.g. TC27,TC28")
    p.add_argument("--failure-mode", choices=["scripted", "random"], default="scripted")
    p.add_argument("--failure-rate", type=float, default=0.20)
    p.add_argument("--seed", type=int, default=111)
    p.add_argument("--run-id")
    p.add_argument("--model", help="model id passed to agent adapters")
    p.add_argument("--real-sleep", action="store_true", help="actually wait between retries (off = delays only logged)")
    p.add_argument("--repeat", type=int, default=1, help="repeat every case N times (use with --failure-mode random)")
    args = p.parse_args(argv)
    case_filter = set(args.cases.split(",")) if args.cases else None
    summary, results, log_path, out = run(args.plan, args.adapter, case_filter, args.failure_mode,
                                          args.failure_rate, args.seed, args.run_id, model=args.model,
                                          repeat=args.repeat, real_sleep=args.real_sleep)
    for r in results:
        line = f"{r['case_id']:5} {r['status']:7} {r['category']:16} {r.get('title', r.get('reason', ''))}"
        print(line)
        for f in r.get("failed_checks", []):
            print(f"        x {f['check']}: expected={f.get('expected')} actual={f.get('actual')}")
    print(f"\n{summary}\nlog:     {log_path}\nresults: {out}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
