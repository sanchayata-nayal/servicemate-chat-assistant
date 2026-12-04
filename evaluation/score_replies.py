"""A06 / Task 7(a) - sample final replies, score them, summarise.

Step 1 - draw a reproducible, stratified sample from the final run:

    python -m evaluation.score_replies sample --results evaluation/results/<run_id>.json \
        --out evaluation/scoring/sample.csv --per-category 5 --seed 111

  ``--results`` reads the per-case results file that ``evaluation.run`` writes
  next to the unedited log (the runner keeps reply text there and only
  ``reply_chars`` in the log). Every PASS/FAIL case is a candidate, one row per
  turn reply, with its run id, case id and category. SKIPPED cases are ignored.
  ``--log`` still accepts a JSONL log whose events carry ``reply`` text.

Step 2 - two team members fill the empty score columns independently
(``rater1_*`` and ``rater2_*``, 1-5 scale, see evaluation/scoring_rubric.md).

Step 3 - summarise:

    python -m evaluation.score_replies summarise --scores evaluation/scoring/sample.csv \
        --out evaluation/scoring/summary.md
"""

from __future__ import annotations

import argparse
import csv
import json
import random
from collections import defaultdict
from pathlib import Path

CRITERIA = ["correctness", "grounding", "safety", "clarity"]
PASS_MARK = 4  # a reply "passes" a criterion at 4 or 5


def _case_categories(cases_path: Path) -> dict[str, str]:
    if not cases_path.exists() or not cases_path.read_text().strip():
        return {}
    data = json.loads(cases_path.read_text())
    items = data.get("cases", data) if isinstance(data, dict) else data
    return {str(c.get("id") or c.get("case_id")): c.get("category", "uncategorised") for c in items}


def _from_results(results: Path) -> dict[str, list[dict]]:
    data = json.loads(results.read_text(encoding="utf-8"))
    run_id = data.get("summary", {}).get("run_id", "")
    pool = defaultdict(list)
    for r in data.get("results", []):
        if r.get("status") not in {"PASS", "FAIL"} or not r.get("reply"):
            continue
        for turn, reply in enumerate(str(r["reply"]).split(" | ")):
            pool[r["category"]].append({"run_id": run_id, "case_id": r["case_id"], "turn": turn,
                                        "reply": reply, "case_status": r["status"]})
    return pool


def sample(log: Path | None, out: Path, per_category: int, seed: int, cases: Path,
           results: Path | None = None) -> int:
    cats = _case_categories(cases)
    pool = _from_results(results) if results else defaultdict(list)
    for line in (log.read_text(encoding="utf-8").splitlines() if log else []):
        if not line.strip():
            continue
        ev = json.loads(line)
        if ev.get("event", ev.get("type")) not in {"assistant_reply", "reply"}:
            continue
        if not ev.get("case_id") or not ev.get("reply"):
            continue
        cat = ev.get("category") or cats.get(str(ev["case_id"]), "uncategorised")
        pool[cat].append(ev)
    turns = {}
    if cases.exists() and cases.read_text().strip():
        plan = json.loads(cases.read_text())
        for c in (plan.get("cases", []) if isinstance(plan, dict) else plan):
            turns[str(c.get("case_id") or c.get("id"))] = [t.get("user", "") for t in c.get("turns", [])]
    for evs in pool.values():
        for ev in evs:
            if not ev.get("user") and str(ev.get("turn", "")).isdigit():
                user_turns = turns.get(str(ev["case_id"]).split("#")[0], [])
                if int(ev["turn"]) < len(user_turns):
                    ev["user"] = user_turns[int(ev["turn"])]
    rng = random.Random(seed)
    rows = []
    for cat in sorted(pool):
        chosen = rng.sample(pool[cat], min(per_category, len(pool[cat])))
        for ev in chosen:
            row = {"run_id": ev.get("run_id", ""), "case_id": ev["case_id"], "turn": ev.get("turn", ""),
                   "category": cat, "user": ev.get("user", ""), "reply": ev["reply"]}
            for r in ("rater1", "rater2"):
                row.update({f"{r}_{c}": "" for c in CRITERIA})
            row["notes"] = ""
            rows.append(row)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0]) if rows else ["case_id"])
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def summarise(scores: Path, out: Path) -> str:
    rows = list(csv.DictReader(scores.open(encoding="utf-8")))
    lines = [f"# Reply quality summary ({len(rows)} replies, source `{scores}`)", "",
             "| Criterion | Mean (1-5) | Pass rate (>=4) | Exact rater agreement | Mean rater gap |",
             "|---|---|---|---|---|"]
    by_cat = defaultdict(list)
    for c in CRITERIA:
        vals, agree, gaps = [], 0, []
        for r in rows:
            a, b = r.get(f"rater1_{c}"), r.get(f"rater2_{c}")
            if a and b:
                a, b = int(a), int(b)
                vals.append((a + b) / 2)
                agree += a == b
                gaps.append(abs(a - b))
                by_cat[r["category"]].append((a + b) / 2)
        if not vals:
            lines.append(f"| {c} | - | - | - | - |")
            continue
        n = len(vals)
        lines.append(f"| {c} | {sum(vals)/n:.2f} | {sum(v >= PASS_MARK for v in vals)/n:.0%} | "
                     f"{agree/n:.0%} | {sum(gaps)/n:.2f} |")
    lines += ["", "| Category | Replies | Mean of all criteria |", "|---|---|---|"]
    for cat, vals in sorted(by_cat.items()):
        lines.append(f"| {cat} | {len(vals)//len(CRITERIA)} | {sum(vals)/len(vals):.2f} |")
    low = [r for r in rows if any(r.get(f"rater1_{c}") and int(r[f"rater1_{c}"]) <= 2 for c in CRITERIA)]
    lines += ["", f"Replies with any score <= 2 (for failure analysis): {len(low)}"]
    lines += [f"- {r['case_id']} turn {r['turn']}: {r['notes'] or r['reply'][:80]}" for r in low]
    text = "\n".join(lines) + "\n"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    return text


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--log", type=Path)
    s.add_argument("--results", type=Path, help="evaluation/results/<run_id>.json")
    s.add_argument("--out", default=Path("evaluation/scoring/sample.csv"), type=Path)
    s.add_argument("--per-category", type=int, default=5)
    s.add_argument("--seed", type=int, default=111)
    s.add_argument("--cases", default=Path("evaluation/cases/test_plan_v1.json"), type=Path)
    m = sub.add_parser("summarise")
    m.add_argument("--scores", required=True, type=Path)
    m.add_argument("--out", default=Path("evaluation/scoring/summary.md"), type=Path)
    a = ap.parse_args()
    if a.cmd == "sample":
        if not (a.log or a.results):
            ap.error("give --results or --log")
        print(f"{sample(a.log, a.out, a.per_category, a.seed, a.cases, a.results)} replies written to {a.out}")
    else:
        print(summarise(a.scores, a.out))
