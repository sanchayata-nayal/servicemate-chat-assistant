"""Reproduce prompt, hosted-model and direct-policy measurements."""
import argparse
from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from evaluation import run as evaluator
from servicemate.agent.extract import extract_turn
from servicemate.agent.router import POLICY
from servicemate.config import model_config
from servicemate.event_log import EventLogger
from servicemate.llm import build_model
from servicemate.llm.local_model import LocalModel
from servicemate.service import ConversationService

# Expected explicit slots for selected first turns of the frozen inputs.
LABELS = {
    "TC01": [("book_room", {"capacity": 6, "equipment": ["Projector"]})],
    "TC02": [("book_room", {"booking_date": "2026-12-15", "start_time": "15:00", "duration_hours": 1})],
    "TC06": [
        ("book_room", {"room_name": "Hampi", "booking_date": "2026-12-18",
                       "start_time": "10:00", "capacity": 15, "equipment": ["Mic"]}),
        ("raise_maintenance_ticket", {"room_name": "Kaveri"}),
    ],
    "TC07": [
        ("check_availability", {"room_name": "Sahyadri", "booking_date": "2026-12-15",
                                "start_time": "14:00", "capacity": 10}),
        ("out_of_scope", {}),
    ],
    "TC12": [("book_room", {"capacity": 8, "equipment": ["VC"], "booking_date": "2026-12-15",
                           "start_time": "15:00", "duration_hours": 2})],
}
MODEL_CASES = {"TC02", "TC06", "TC12"}
POLICY_CASES = ("When does the facilities desk close?", "What are the office booking hours?")


def normalized(value):
    if isinstance(value, str):
        return value.casefold()
    if isinstance(value, list):
        return sorted(normalized(item) for item in value)
    return value


def prompt_trial(cases, model, run_id, version, cap=1200):
    logger = EventLogger(Path("logs") / f"{run_id}.jsonl", run_id=run_id)
    logger.write("run_start", suite="prompt_extraction", settings={"version": version, "cap": cap})
    for case in cases:
        cid = case["case_id"]
        turn, error = extract_turn(
            model, case["turns"][0]["user"], date.fromisoformat(case["session_date"]),
            prompt_version=version, max_output_tokens=cap,
            reasoning="low" if model.provider != "mock" else None, attempts=1,
            logger=logger, case_id=cid, session_id=cid,
        )
        items = turn.requests if turn else []
        expected_intents = [intent for intent, _ in LABELS[cid]]
        actual_intents = [item.intent for item in items]
        mismatches, num_slots = [], 0
        for i, (_, slots) in enumerate(LABELS[cid]):
            for slot, want in slots.items():
                num_slots += 1
                got = getattr(items[i], slot) if i < len(items) else None
                if normalized(want) != normalized(got):
                    mismatches.append({"index": i, "slot": slot, "expected": want, "actual": got})
        expected_missing = case["turns"][0]["expect"].get("ask_for", [])
        actual_missing = items[0].missing_slots() if items else []
        passed = bool(turn) and actual_intents == expected_intents and not mismatches and set(expected_missing) <= set(actual_missing)
        logger.write("extraction_result", case_id=cid, session_id=cid, category=case["category"],
                     outcome="PASS" if passed else "FAIL",
                     data={"valid": bool(turn), "error": error, "intent_match": actual_intents == expected_intents,
                           "intents": actual_intents, "slots": num_slots, "mismatches": mismatches,
                           "missing_expected": expected_missing, "missing_actual": actual_missing})
        print(f"{run_id} {cid}: {'PASS' if passed else 'FAIL'}", flush=True)
    logger.write("run_end", cases=len(cases))


def policy_trial(provider, run_id, direct, temp, model_id):
    logger = EventLogger(Path("logs") / f"{run_id}.jsonl", run_id=run_id)
    logger.write("run_start", suite="policy", settings={
        "direct_policy": direct, "provider": provider, "model": model_config(provider, model_id).model_id,
    })
    svc = ConversationService(
        temp / f"{run_id}-memory.db", temp / "office.db", provider=provider, model_id=model_id,
        logger=logger, direct_policy=direct, prompt_version="v2",
        reasoning="low" if provider != "mock" else None,
    )
    today = date(2026, 12, 14)
    try:
        for index, question in enumerate(POLICY_CASES, start=1):
            svc.case_id = svc.session_id = f"POL-{index:02d}"
            conversation, _ = svc.new_visit("EMP101", today)
            start = perf_counter()
            result = svc.handle_turn("EMP101", conversation, question, today)
            elapsed = (perf_counter() - start) * 1000
            passed = result.reply == POLICY and not result.tool_calls
            logger.write("case_result", case_id=svc.case_id, session_id=svc.session_id,
                         outcome="PASS" if passed else "FAIL", latency_ms=round(elapsed, 2))
            print(f"{run_id} {svc.case_id}: {'PASS' if passed else 'FAIL'}", flush=True)
    finally:
        svc.close()
        logger.write("run_end", cases=len(POLICY_CASES))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", choices=["gemini", "cloudflare", "mock"], required=True)
    parser.add_argument("--model-id", help="Override the configured model for an explicitly recorded trial.")
    parser.add_argument("--run-prefix", required=True)
    parser.add_argument("--sections", choices=["prompt", "models", "policy", "all"], default="all")
    args = parser.parse_args()
    prefix = f"{args.run_prefix}-{args.provider}"
    if not prefix.replace("-", "").isalnum() or list(Path("logs").glob(f"{prefix}-*.jsonl")):
        parser.error("Use a new run prefix containing only letters, digits and hyphens.")
    if args.provider == "gemini":
        os.environ.setdefault("SERVICEMATE_GEMINI_INTERVAL_SECONDS", "13")
    if args.sections in {"prompt", "all"}:
        model = LocalModel() if args.provider == "mock" else build_model(model_config(args.provider, args.model_id))
        cases = [c for c in evaluator.load_plan()["cases"] if c["case_id"] in LABELS]
        prompt_trial(cases, model, f"{prefix}-prompt-v1", "v1")
        prompt_trial(cases, model, f"{prefix}-prompt-v2", "v2")
        prompt_trial([c for c in cases if c["case_id"] == "TC06"], model, f"{prefix}-cap-160", "v2", cap=160)
    if args.sections in {"models", "all"}:
        os.environ.update(SERVICEMATE_PROVIDER=args.provider, SERVICEMATE_MODE="fixed",
                          SERVICEMATE_PROMPT="v2", SERVICEMATE_DIRECT_POLICY="true",
                          SERVICEMATE_REASONING="low" if args.provider != "mock" else "")
        summary, _, _, _ = evaluator.run(
            adapter_spec="servicemate.agent.eval_adapter:AgentAdapter", case_filter=MODEL_CASES,
            run_id=f"{prefix}-models", model=args.model_id,
        )
        print(summary, flush=True)
    if args.sections in {"policy", "all"}:
        with TemporaryDirectory(prefix="servicemate-policy-") as directory:
            policy_trial(args.provider, f"{prefix}-policy-model", False, Path(directory), args.model_id)
            policy_trial(args.provider, f"{prefix}-policy-direct", True, Path(directory), args.model_id)


if __name__ == "__main__":
    main()
