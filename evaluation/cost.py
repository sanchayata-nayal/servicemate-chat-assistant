"""Monthly cost estimate from measured tokens (N07 / Task 5c).

    python -m evaluation.cost --log logs/<baseline>.jsonl --model <model id>
    python -m evaluation.cost --log logs/<baseline>.jsonl --after logs/<optimised>.jsonl --model <model id>

Tokens per conversation come from llm_call events in the log (sum of input and
output tokens for a model divided by the number of sessions). Rates come
from evaluation/pricing.json and the workload from evaluation/workload.json.
Free-tier demo spend is reported separately from the projected paid cost.
"""
import argparse
import json
import sys
from pathlib import Path

from servicemate.event_log import read_log

HERE = Path(__file__).resolve().parent


def per_session_tokens(log_path, model):
    events = list(read_log(log_path))
    calls = [event for event in events if event["event"] == "llm_call"
             and event.get("name") == model and event.get("session_id")]
    sessions = {event["session_id"] for event in events if event.get("session_id")
                and event["event"] in {"turn_result", "case_result"}}
    sessions.update(event["session_id"] for event in calls)
    direct_only = any(event["event"] == "run_start" and event.get("settings", {}).get("model") == model
                      and event["settings"].get("direct_policy") is True for event in events)
    if not sessions or not calls and not direct_only:
        raise SystemExit(f"No llm_call events with session_id for model '{model}' in {log_path}")
    if any(call.get("input_tokens") is None or call.get("output_tokens") is None for call in calls):
        raise SystemExit(f"Some measured calls have unknown usage in {log_path}. A complete cost cannot be inferred.")
    tin = sum(call["input_tokens"] for call in calls)
    tout = sum(call["output_tokens"] for call in calls)
    return tin / len(sessions), tout / len(sessions), len(sessions), tin, tout


def monthly_cost(tok_in, tok_out, rate_in, rate_out, workload):
    conversations = workload["conversations_per_day"] * workload["working_days_per_month"]
    per_conv = (tok_in * rate_in + tok_out * rate_out) / 1_000_000
    return round(per_conv, 6), conversations, round(per_conv * conversations, 2)


def main(argv=None):
    p = argparse.ArgumentParser(description="Estimate monthly LLM cost from a run log.")
    p.add_argument("--log", required=True, help="baseline run log")
    p.add_argument("--after", help="run log after the optimisation")
    p.add_argument("--model", required=True)
    p.add_argument("--pricing", default=str(HERE / "pricing.json"))
    p.add_argument("--workload", default=str(HERE / "workload.json"))
    args = p.parse_args(argv)

    pricing = json.loads(Path(args.pricing).read_text(encoding="utf-8"))
    workload = json.loads(Path(args.workload).read_text(encoding="utf-8"))
    rate = pricing["models"].get(args.model)
    if not rate or rate.get("input_per_million_usd") is None or rate.get("output_per_million_usd") is None:
        print(f"Rates for '{args.model}' are not filled in {args.pricing}. Add the published rate, its URL and the date checked.")
        return 2

    rows = [("before", args.log)] + ([("after", args.after)] if args.after else [])
    print(f"Model: {args.model}  rates: in ${rate['input_per_million_usd']}/1M, out ${rate['output_per_million_usd']}/1M "
          f"(source {rate.get('source_url') or 'n/a'}, checked {rate.get('checked_on') or 'n/a'})")
    print(f"Workload: {workload['conversations_per_day']} conversations/day x {workload['working_days_per_month']} days\n")
    print("| Run | Sessions measured | In tokens/conv | Out tokens/conv | $/conv | Conversations/month | $/month | Paid-equivalent sample cost ($) |")
    print("|---|---|---|---|---|---|---|---|")
    results = {}
    for label, path in rows:
        tin, tout, sessions, total_in, total_out = per_session_tokens(path, args.model)
        per_conv, conv, month = monthly_cost(tin, tout, rate["input_per_million_usd"], rate["output_per_million_usd"], workload)
        demo = round((total_in * rate["input_per_million_usd"] + total_out * rate["output_per_million_usd"]) / 1_000_000, 4)
        results[label] = month
        print(f"| {label} ({Path(path).stem}) | {sessions} | {tin} | {tout} | {per_conv} | {conv} | {month} | {demo} |")
    if "after" in results and results["before"]:
        saving = results["before"] - results["after"]
        print(f"\nMonthly saving: ${round(saving, 2)} ({round(100 * saving / results['before'], 1)}%)")
    if pricing.get("usd_to_inr"):
        print(f"INR at {pricing['usd_to_inr']} ({pricing.get('usd_to_inr_source')}): "
              + ", ".join(f"{k} Rs {round(v * pricing['usd_to_inr'], 2)}" for k, v in results.items()))
    print("\nThe last column prices this sample at the published paid rates. Actual billed spend depends on the account and its quota.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
