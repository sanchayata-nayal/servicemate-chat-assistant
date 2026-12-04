"""A03 evidence - compare short-term memory strategies on one first-session dialogue.

    python -m scripts.compare_short_term --out evidence/A03

The dialogue is a fixed first visit for EMP101. Its key booking facts are given
early, then the employee asks side questions, then says "yes, book it". The
context each strategy would send is rebuilt after every user turn; we record
tokens and which booking facts survive. The ``state`` entry on each user turn
is the structured update the parser would produce for that turn (scripted here
so the comparison does not depend on a model).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from servicemate.memory.short_term import (
    ActiveRequest, ContextBudget, RecentWindow, StructuredPlusRecent, count_messages, facts_present,
)

DIALOGUE = [
    {"role": "user", "content": "Hi, I need a meeting room on 8 Dec for our design review.",
     "state": {"intent": "book_room", "booking_date": "2026-12-08"}},
    {"role": "assistant", "content": "Sure. How many people will attend, and do you need any equipment?"},
    {"role": "user", "content": "Six people, and we need video conferencing.",
     "state": {"capacity": 6, "equipment": ["video conferencing"]}},
    {"role": "assistant", "content": "Got it. What time should it start, and for how long?"},
    {"role": "user", "content": "10:00 for one hour. Ideally on floor 3 near my team.",
     "state": {"start_time": "10:00", "duration_hours": 1, "floor": 3}},
    {"role": "assistant", "content": "Kaveri (floor 3, 8 seats, video conferencing) is free on 8 Dec "
     "from 10:00 to 11:00. Shall I book it? Reference A-7f3c.",
     "state": {"room_name": "Kaveri", "action_id": "A-7f3c", "status": "awaiting_approval"}},
    {"role": "user", "content": "Before that, when does the facilities desk close today?"},
    {"role": "assistant", "content": "The facilities desk is staffed from 08:00 to 20:00 IST on working "
     "days. Rooms can only be booked inside those hours."},
    {"role": "user", "content": "And is the Hampi projector fixed yet? It was flickering last week."},
    {"role": "assistant", "content": "There is an open maintenance ticket for the Hampi projector. "
     "The facilities team has not closed it yet, so I would avoid Hampi for presentations."},
    {"role": "user", "content": "Okay. What is the rule if I need to cancel a room later?"},
    {"role": "assistant", "content": "You can cancel your own booking before it starts. I will ask you "
     "to confirm the cancellation, and other employees cannot cancel it for you."},
    {"role": "user", "content": "Fine. Yes, go ahead and book the room we discussed."},
]

FACTS = {
    "date": ["8 Dec", "2026-12-08"],
    "group_size": ["Six people", "capacity=6"],
    "equipment": ["video conferencing"],
    "start_time": ["10:00"],
    "duration": ["one hour", "duration_hours=1", "10:00 to 11:00"],
    "floor": ["floor 3", "floor=3"],
    "room": ["Kaveri"],
    "action_id": ["A-7f3c"],
}


def run(out: Path) -> dict:
    budget = ContextBudget()
    pressure_budget = 150  # deliberately tight history share for the trimming comparison
    configs = {
        "A_recent_window_6": (RecentWindow(6), budget.history),
        "B_structured_plus_recent_4": (StructuredPlusRecent(4), budget.history),
        "C_pressure_oldest_first": (RecentWindow(len(DIALOGUE), trim="oldest_first"), pressure_budget),
        "D_pressure_preserve_active": (RecentWindow(len(DIALOGUE), trim="preserve_active"), pressure_budget),
    }
    active = ActiveRequest()
    history: list[dict] = []
    per_turn = {name: [] for name in configs}
    per_turn["full_history"] = []
    final = {}

    for msg in DIALOGUE:
        active.update(msg.get("state"))
        history.append({"role": msg["role"], "content": msg["content"]})
        if msg["role"] != "user":
            continue
        turn = len([m for m in history if m["role"] == "user"])
        per_turn["full_history"].append({"turn": turn, "tokens": count_messages(history)})
        for name, (strategy, b) in configs.items():
            res = strategy.build(history, active, b)
            kept = facts_present(res.text, FACTS)
            per_turn[name].append({"turn": turn, "tokens": res.tokens, "facts_kept": sum(kept.values()),
                                   "messages_kept": res.kept_messages})
            final[name] = {"strategy": res.strategy, "history_budget": b, "tokens": res.tokens,
                           "facts": kept, "facts_kept": sum(kept.values()), "facts_total": len(FACTS),
                           "dropped": [m["content"][:60] for m in res.dropped_messages],
                           "context": res.text}

    # Window-size sweep at the final turn (justifies the window setting).
    sweep = []
    for w in (2, 4, 6, 8, 10, len(DIALOGUE)):
        for name, strat in (("recent_window", RecentWindow(w)), ("structured_plus_recent", StructuredPlusRecent(w))):
            res = strat.build(history, active, budget.history)
            sweep.append({"strategy": name, "window": w, "tokens": res.tokens,
                          "facts_kept": sum(facts_present(res.text, FACTS).values())})

    report = {"budget": budget.as_dict(), "window_sweep": sweep, "pressure_history_budget": pressure_budget,
              "token_counter": "estimate: ceil(chars/4) + 4 per message",
              "final_turn": final, "per_turn": per_turn}
    out.mkdir(parents=True, exist_ok=True)
    (out / "short_term_comparison.json").write_text(json.dumps(report, indent=2))
    (out / "short_term_comparison.md").write_text(_markdown(report))
    return report


def _markdown(r: dict) -> str:
    lines = ["# A03 short-term memory comparison", "",
             f"Context budget: `{r['budget']}`. Tight history budget for C/D: {r['pressure_history_budget']} tokens.",
             f"Token counter: {r['token_counter']}.", "",
             "## Final turn (\"Yes, go ahead and book the room we discussed.\")", "",
             "| Config | Tokens | Facts kept | Missing facts |", "|---|---|---|---|"]
    for name, f in r["final_turn"].items():
        missing = ", ".join(k for k, v in f["facts"].items() if not v) or "none"
        lines.append(f"| {name} | {f['tokens']} | {f['facts_kept']}/{f['facts_total']} | {missing} |")
    lines += ["", "## Window-size sweep at the final turn", "", "| Strategy | Window (messages) | Tokens | Facts kept |",
              "|---|---|---|---|"]
    lines += [f"| {x['strategy']} | {x['window']} | {x['tokens']} | {x['facts_kept']}/{len(FACTS)} |"
              for x in r["window_sweep"]]
    lines += ["", "## Tokens per user turn", "", "| Turn | Full history | " +
              " | ".join(r["final_turn"]) + " |", "|---" * (2 + len(r["final_turn"])) + "|"]
    for i, full in enumerate(r["per_turn"]["full_history"]):
        cells = [str(r["per_turn"][n][i]["tokens"]) + f" ({r['per_turn'][n][i]['facts_kept']} facts)"
                 for n in r["final_turn"]]
        lines.append(f"| {full['turn']} | {full['tokens']} | " + " | ".join(cells) + " |")
    lines += ["", "## Context sent at the final turn", ""]
    for name, f in r["final_turn"].items():
        lines += [f"### {name}", "", "```", f["context"], "```", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="evidence/A03")
    report = run(Path(ap.parse_args().out))
    for name, f in report["final_turn"].items():
        missing = [k for k, v in f["facts"].items() if not v]
        print(f"{name:30s} tokens={f['tokens']:4d} facts={f['facts_kept']}/{f['facts_total']} missing={missing}")
