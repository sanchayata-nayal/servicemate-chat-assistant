"""A02 / A04 evidence - retrieval comparison and three dated visits.

    python -m scripts.memory_visits --all --out evidence/A04

``--all`` does the following, each visit in a fresh Python process with a new
conversation id and a fixed session date:

0. seed: past events for EMP101 (and one for EMP102), then compare recency and
   relevance retrieval on 8 labelled queries;
1. visit 1 (2026-12-07): booking for a design review; consent asked and given
   for "preferred floor 3"; consent declined for "preferred room Hampi";
2. visit 2 (2026-12-09): new chat, the past design-review booking is recalled;
   preference updated to floor 5; conversation left pending (checkpoint holds
   "floor 5");
3. visit 3 (2026-12-11): "What do you remember about me?", then "forget my
   preferred floor" - removed from table, summaries and checkpoints;
4. verify (2026-12-11, another fresh process): the forgotten value is absent
   from storage, rebuilt context and checkpoints; EMP102 sees nothing of
   EMP101.

Bookings in the visits use a stub booking function (labelled in the output) so
the dated memory case does not depend on the real clock. Real booking after a
restart is proven separately in A01 (scripts/memory_restart_demo.py).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from uuid import uuid4

EMP = "EMP101"
OTHER = "EMP102"

SEED = [
    ("2026-11-10", "booking", "Booked Kaveri for the monthly design review (6 people, video conferencing), 10:00-11:00",
     ["design", "review", "kaveri"]),
    ("2026-11-12", "ticket", "Reported a flickering projector in Hampi (ticket TKT-3011)", ["hampi", "projector"]),
    ("2026-11-17", "booking", "Booked Narmada for a 1:1 with a new joiner, 15:00-15:30", ["narmada", "1:1"]),
    ("2026-11-19", "cancellation", "Cancelled the Sahyadri all-hands booking after it moved online", ["sahyadri"]),
    ("2026-11-24", "booking", "Booked Nilgiri for a QA sync with the automation team, 11:00-11:30", ["nilgiri", "qa"]),
    ("2026-11-26", "booking", "Booked Kabini (whiteboard) for sprint planning, 14:00-15:00", ["kabini", "whiteboard"]),
    ("2026-12-01", "booking", "Booked Narmada for a quick vendor call, 16:00-16:30", ["narmada", "vendor"]),
    ("2026-12-02", "ticket", "Reported that the Kaveri AC was too cold (ticket TKT-3044)", ["kaveri", "ac"]),
]
OTHER_SEED = ("2026-11-20", "booking", "Booked Sahyadri for analytics quarterly review", ["sahyadri"])

QUERIES = [
    ("Book the same room as our design review", 0),
    ("Is the Hampi projector I reported fixed?", 1),
    ("I need the whiteboard room again for sprint planning", 5),
    ("What happened with the all-hands booking?", 3),
    ("Set up another QA sync like last time", 4),
    ("Book a small room for a vendor call", 6),
    ("Any news on the cold AC complaint?", 7),
    ("Book a small room for a 1:1 with a new joiner", 2),
]


def _paths(out: Path) -> tuple[Path, Path]:
    out.mkdir(parents=True, exist_ok=True)
    return out / "memory.db", out / "visits.jsonl"


def _log(out: Path, record: dict) -> None:
    with _paths(out)[1].open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, default=str) + "\n")


def _stub_book(proposal: dict, employee_id: str, _db) -> dict:
    return {"status": "SUCCESS", "message": "stub booking (memory test only)",
            "data": {"booking_id": f"BK-STUB-{proposal['action_id'][:8]}"}}


def _graph(memory_db: Path):
    from servicemate.memory.checkpoints import open_checkpointer
    from servicemate.memory.stub_graph import build_booking_graph

    saver = open_checkpointer(memory_db)
    return saver, build_booking_graph(saver, office_db=None, book_fn=_stub_book)


# ---------------------------------------------------------------------------

def seed_and_compare(out: Path) -> dict:
    from servicemate.memory.long_term import LongTermMemory
    from servicemate.memory.short_term import count_tokens

    memory_db, _ = _paths(out)
    mem = LongTermMemory(memory_db)
    for d, kind, text, tags in SEED:
        mem.add_event(EMP, date.fromisoformat(d), kind, text, tags)
    mem.add_event(OTHER, date.fromisoformat(OTHER_SEED[0]), *OTHER_SEED[1:])
    events = mem.get_events(EMP)
    today = date(2026, 12, 6)

    rows, totals = [], {}
    for strategy in ("recency", "relevance"):
        hit1 = hit3 = rr = toks = 0
        for query, gold in QUERIES:
            got = mem.retrieve(EMP, query, today, k=3, strategy=strategy)
            ids = [e.event_id for e in got]
            gold_id = events[gold].event_id
            rank = ids.index(gold_id) + 1 if gold_id in ids else None
            hit1 += rank == 1
            hit3 += rank is not None
            rr += 1 / rank if rank else 0
            ctx = "\n".join(e.render() for e in got)
            toks += count_tokens(ctx)
            rows.append({"strategy": strategy, "query": query, "expected": events[gold].text,
                         "retrieved": [e.text for e in got], "rank_of_expected": rank,
                         "context_tokens": count_tokens(ctx)})
        n = len(QUERIES)
        totals[strategy] = {"hit@1": round(hit1 / n, 3), "hit@3": round(hit3 / n, 3),
                            "mrr": round(rr / n, 3), "avg_context_tokens": round(toks / n, 1)}
    mem.close()
    result = {"today": today.isoformat(), "k": 3, "queries": len(QUERIES), "summary": totals, "rows": rows}
    (out / "retrieval_comparison.json").write_text(json.dumps(result, indent=2))
    lines = ["# A04 retrieval comparison (k=3, 8 labelled queries, EMP101, today 2026-12-06)", "",
             "| Strategy | Hit@1 | Hit@3 | MRR | Avg context tokens |", "|---|---|---|---|---|"]
    lines += [f"| {s} | {t['hit@1']} | {t['hit@3']} | {t['mrr']} | {t['avg_context_tokens']} |"
              for s, t in totals.items()]
    lines += ["", "| Strategy | Query | Rank of expected event |", "|---|---|---|"]
    lines += [f"| {r['strategy']} | {r['query']} | {r['rank_of_expected'] or 'missed'} |" for r in rows]
    (out / "retrieval_comparison.md").write_text("\n".join(lines) + "\n")
    return result


def visit(n: int, session_date: str, out: Path) -> dict:
    from servicemate.memory.checkpoints import checkpoint_text_dump, list_conversations
    from servicemate.memory.long_term import LongTermMemory
    from servicemate.memory.stub_graph import resume_booking, start_booking

    memory_db, _ = _paths(out)
    today = date.fromisoformat(session_date)
    conv = f"visit{n}-{uuid4().hex[:8]}"
    mem = LongTermMemory(memory_db)
    rec: dict = {"visit": n, "session_date": session_date, "employee_id": EMP, "conversation_id": conv,
                 "previous_conversations": list_conversations(memory_db, EMP)}

    if n == 1:
        user = "Book a room for 6 with video conferencing on 8 Dec at 10:00 for our design review. I usually prefer floor 3."
        rec["context_at_start"] = mem.build_context(EMP, user, today)
        saver, graph = _graph(memory_db)
        proposal = start_booking(graph, EMP, conv, {"room_name": "Kaveri", "booking_date": "2026-12-08",
                                 "start_time": "10:00", "duration_hours": 1, "capacity": 6, "equipment": ["VC"]},
                                 user, session_date, rec["context_at_start"])
        rec["proposal"] = proposal["proposal"]["text"]
        state = resume_booking(graph, EMP, conv, "yes")
        rec["booking"] = state["result"]
        saver.conn.close()
        mem.add_event(EMP, today, "booking", "Booked Kaveri for the design review on 2026-12-08, 10:00-11:00",
                      ["kaveri", "design", "review"])
        ask = mem.propose_preference(EMP, "preferred_floor", "3")
        rec["consent_question_floor"] = ask.question
        rec["consent_floor_saved"] = mem.answer_consent(ask, approved=True, today=today)
        ask2 = mem.propose_preference(EMP, "preferred_room", "Hampi")
        rec["consent_question_room"] = ask2.question
        rec["consent_room_saved"] = mem.answer_consent(ask2, approved=False, today=today)
        mem.save_summary(EMP, conv, today, "Booked Kaveri for the design review. Preferred floor: 3 saved with consent.")

    elif n == 2:
        user = "Can you book the same room as our design review again, Friday at 14:00?"
        rec["context_relevance"] = mem.build_context(EMP, user, today, strategy="relevance")
        rec["context_recency"] = mem.build_context(EMP, user, today, strategy="recency")
        ask = mem.propose_preference(EMP, "preferred_floor", "5")
        rec["consent_question_floor"] = ask.question
        rec["update_saved"] = mem.answer_consent(ask, approved=True, today=today, checkpoint_db=memory_db)
        rec["preferred_floor_now"] = mem.get_preference(EMP, "preferred_floor")
        context_after_update = mem.build_context(EMP, user, today)
        saver, graph = _graph(memory_db)
        start_booking(graph, EMP, conv, {"room_name": "Kaveri", "booking_date": "2026-12-11", "start_time": "14:00",
                      "duration_hours": 1, "capacity": 6, "equipment": ["VC"]},
                      user, session_date, context_after_update,
                      extra_messages=[{"role": "user", "content": "By the way, I moved desks: my preferred floor is now 5."}])
        rec["left_pending_with_value_in_checkpoint"] = "floor is now 5" in checkpoint_text_dump(memory_db, EMP)
        saver.conn.close()
        mem.save_summary(EMP, conv, today, "Asked to rebook Kaveri. Preferred floor: 5 (updated from earlier).")

    elif n == 3:
        rec["context_at_start"] = mem.build_context(EMP, "book a room near me", today)
        rec["what_do_you_remember"] = mem.describe_memory(EMP)
        report = mem.forget_preference(EMP, "preferred_floor", today, checkpoint_db=memory_db)
        rec["forget_report"] = report.as_dict()
        rec["what_do_you_remember_after_forget"] = mem.describe_memory(EMP)
        mem.save_summary(EMP, conv, today, "Employee asked what was remembered and asked to forget a preference.")

    elif n == 4:  # verification in a fresh process after the forget
        dump = mem.raw_dump() + "\n" + checkpoint_text_dump(memory_db, EMP)
        ctx = mem.build_context(EMP, "book a room on my usual floor", today)
        other_ctx = mem.build_context(OTHER, "design review Kaveri floor", today)
        rec["context_after_restart"] = ctx
        rec["checks"] = {
            "preference_absent_in_table": mem.get_preference(EMP, "preferred_floor") is None,
            "old_value_3_not_in_context": "floor: 3" not in ctx.lower(),
            "forgotten_value_5_not_in_context": "floor: 5" not in ctx.lower(),
            "forgotten_value_not_in_storage_or_checkpoints": not any(
                s in dump.lower() for s in ("preferred floor: 5", "floor is now 5", "floor 5")),
            "old_value_3_not_in_storage_or_checkpoints": not any(
                s in dump.lower() for s in ("preferred floor: 3", "prefer floor 3", "floor 3")),
            "declined_preference_never_stored": mem.get_preference(EMP, "preferred_room") is None,
            "past_event_still_recalled": "design review" in ctx.lower() or "Kaveri" in mem.build_context(
                EMP, "same room as design review", today),
            "other_employee_isolated": "Kaveri" not in other_ctx and "design review" not in other_ctx,
            "each_visit_new_conversation_id": len(set(rec["previous_conversations"])) >= 2,
        }
        rec["all_passed"] = all(rec["checks"].values())

    mem.close()
    _log(out, rec)
    return rec


def run_all(out: Path) -> dict:
    for f in _paths(out):
        if f.exists():
            f.unlink()
    comparison = seed_and_compare(out)
    dates = {1: "2026-12-07", 2: "2026-12-09", 3: "2026-12-11", 4: "2026-12-11"}
    results = {}
    for n, d in dates.items():
        proc = subprocess.run([sys.executable, "-m", "scripts.memory_visits", "--visit", str(n), "--date", d,
                               "--out", str(out)], capture_output=True, text=True)
        if proc.returncode:
            raise SystemExit(proc.stderr)
        results[n] = json.loads(proc.stdout.strip().splitlines()[-1])
    summary = {"retrieval": comparison["summary"], "visits": results,
               "all_passed": results[4]["all_passed"]}
    (out / "visits_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--visit", type=int)
    ap.add_argument("--date")
    ap.add_argument("--out", default="evidence/A04")
    a = ap.parse_args()
    if a.all:
        s = run_all(Path(a.out))
        print("Retrieval:", json.dumps(s["retrieval"]))
        for k, v in s["visits"][4]["checks"].items():
            print(f"{'PASS' if v else 'FAIL'}  {k}")
        sys.exit(0 if s["all_passed"] else 1)
    print(json.dumps(visit(a.visit, a.date, Path(a.out)), default=str))
