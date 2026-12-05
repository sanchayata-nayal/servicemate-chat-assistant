"""Turn a raw run log into the tables used in the report (N07/N08).

    python -m evaluation.report logs/<run_id>.jsonl            # prints markdown
    python -m evaluation.report logs/<run_id>.jsonl --save     # also writes evaluation/results/<run_id>_report.md

Every number printed here is computed only from the log file, so anyone can
re-run this command and get the same tables.
"""
import argparse
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

from servicemate.event_log import read_log, verify_log


def pct(values, q):
    if not values:
        return None
    values = sorted(values)
    k = (len(values) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return round(values[lo] + (values[hi] - values[lo]) * (k - lo), 2)


def summarize(events):
    out = {}
    start = next((e for e in events if e["event"] == "run_start"), {})
    out["run"] = {"run_id": start.get("run_id"), "adapter": start.get("adapter"),
                  "settings": start.get("settings"), "plan": f"{start.get('plan_id')} v{start.get('plan_version')}"}

    cases = [e for e in events if e["event"] == "case_result"]
    by_cat = defaultdict(Counter)
    for c in cases:
        by_cat[c["category"]][c["outcome"]] += 1
    out["cases"] = {cat: dict(cnt) for cat, cnt in sorted(by_cat.items())}
    out["case_totals"] = dict(Counter(c["outcome"] for c in cases))
    out["false_success_cases"] = [c["case_id"] for c in cases if "no_false_success" in (c.get("failed") or [])]

    attempts = [e for e in events if e["event"] == "tool_attempt"]
    tool = defaultdict(lambda: Counter())
    for a in attempts:
        ev = (a.get("data") or {}).get("reliability_event")
        t = tool[a["name"]]
        if ev == "ATTEMPT":
            t["attempts"] += 1
            t["injected_failures"] += 1 if a.get("injected") else 0
            t["temporary_failures"] += 1 if a.get("outcome") == "TEMPORARY_FAILURE" else 0
        elif ev == "RETRY_WAIT":
            t["retries"] += 1
        elif ev == "CIRCUIT_OPENED":
            t["circuit_opened"] += 1
        elif ev == "BLOCKED":
            t["blocked_calls"] += 1
    calls = [e for e in events if e["event"] == "tool_call"]
    for c in calls:
        tool[c["name"]]["calls"] += 1
        tool[c["name"]][f"final_{c['outcome']}"] += 1
    out["tools"] = {k: dict(v) for k, v in sorted(tool.items())}
    total_attempts = sum(v["attempts"] for v in tool.values())
    total_injected = sum(v["injected_failures"] for v in tool.values())
    out["reliability"] = {
        "attempts": total_attempts, "injected_failures": total_injected,
        "observed_failure_rate": round(total_injected / total_attempts, 3) if total_attempts else None,
        "retries": sum(v["retries"] for v in tool.values()),
        "circuit_opened": sum(v["circuit_opened"] for v in tool.values()),
        "tool_latency_ms_p50": pct([c["latency_ms"] for c in calls if c.get("latency_ms") is not None], 0.5),
        "tool_latency_ms_p95": pct([c["latency_ms"] for c in calls if c.get("latency_ms") is not None], 0.95),
    }

    llm = [e for e in events if e["event"] == "llm_call"]
    models = defaultdict(list)
    for e in llm:
        models[e["name"]].append(e)
    out["models"] = {}
    for name, rows in sorted(models.items()):
        ins = [r["input_tokens"] for r in rows if r.get("input_tokens") is not None]
        outs = [r["output_tokens"] for r in rows if r.get("output_tokens") is not None]
        lat = [r["latency_ms"] for r in rows if r.get("latency_ms") is not None]
        sessions = {r.get("session_id") for r in rows if r.get("session_id")}
        out["models"][name] = {
            "calls": len(rows), "errors": sum(r.get("outcome") != "ok" for r in rows),
            "input_tokens": sum(ins), "output_tokens": sum(outs),
            "avg_input_tokens": round(statistics.mean(ins), 1) if ins else None,
            "avg_output_tokens": round(statistics.mean(outs), 1) if outs else None,
            "sessions": len(sessions),
            "tokens_per_session_in": round(sum(ins) / len(sessions), 1) if sessions and ins else None,
            "tokens_per_session_out": round(sum(outs) / len(sessions), 1) if sessions and outs else None,
            "latency_ms_p50": pct(lat, 0.5), "latency_ms_p95": pct(lat, 0.95),
        }
    return out


def to_markdown(s, integrity):
    L = [f"# Run {s['run']['run_id']}", "",
         f"- adapter: `{s['run']['adapter']}`  plan: `{s['run']['plan']}`",
         f"- settings: `{s['run']['settings']}`", f"- log integrity: {integrity}", "",
         "## Cases by category", "", "| Category | PASS | FAIL | SKIPPED |", "|---|---|---|---|"]
    for cat, c in s["cases"].items():
        L.append(f"| {cat} | {c.get('PASS', 0)} | {c.get('FAIL', 0)} | {c.get('SKIPPED', 0)} |")
    t = s["case_totals"]
    L += [f"| **Total** | **{t.get('PASS', 0)}** | **{t.get('FAIL', 0)}** | **{t.get('SKIPPED', 0)}** |", "",
          f"False-success cases (claimed a change that the DB does not show): {s['false_success_cases'] or 'none'}", "",
          "## Tool reliability (V04)", "",
          "| Tool | Calls | Attempts | Injected failures | Retries | Circuit opened | Blocked | Final SUCCESS |",
          "|---|---|---|---|---|---|---|---|"]
    for name, v in s["tools"].items():
        L.append(f"| {name} | {v.get('calls', 0)} | {v.get('attempts', 0)} | {v.get('injected_failures', 0)} | "
                 f"{v.get('retries', 0)} | {v.get('circuit_opened', 0)} | {v.get('blocked_calls', 0)} | {v.get('final_SUCCESS', 0)} |")
    r = s["reliability"]
    L += ["", f"Observed injected-failure rate: {r['observed_failure_rate']} over {r['attempts']} attempts; "
              f"tool latency p50 {r['tool_latency_ms_p50']} ms, p95 {r['tool_latency_ms_p95']} ms.", ""]
    if s["models"]:
        L += ["## Models", "", "| Model | Calls | Errors | Avg in | Avg out | In/session | Out/session | p50 ms | p95 ms |",
              "|---|---|---|---|---|---|---|---|---|"]
        for m, v in s["models"].items():
            L.append(f"| {m} | {v['calls']} | {v['errors']} | {v['avg_input_tokens']} | {v['avg_output_tokens']} | "
                     f"{v['tokens_per_session_in']} | {v['tokens_per_session_out']} | {v['latency_ms_p50']} | {v['latency_ms_p95']} |")
    else:
        L += ["## Models", "", "No llm_call events in this run (scripted tool run)."]
    return "\n".join(L) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description="Summarise a ServiceMate run log.")
    p.add_argument("log")
    p.add_argument("--save", action="store_true")
    args = p.parse_args(argv)
    ok, msg = verify_log(args.log)
    md = to_markdown(summarize(read_log(args.log)), msg)
    print(md)
    if args.save:
        out = Path(__file__).resolve().parent / "results" / (Path(args.log).stem + "_report.md")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(md, encoding="utf-8")
        print(f"saved {out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
