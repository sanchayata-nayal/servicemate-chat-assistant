"""Sample-reply conversation service for the Streamlit demo (A05) and memory evaluation.

This is the offline "sample replies" backend that app.py uses until the agent's
``servicemate.service.handle_turn`` exists. It deliberately uses simple rules
instead of an LLM, but everything around the rules is real:

* every turn is stored in a SQLite LangGraph checkpoint (thread
  ``EMP101::<conversation_id>``), so **Resume chat** restores the transcript and
  any booking that is waiting for approval;
* booking goes check availability -> propose -> approval interrupt -> the office
  ``book_room`` tool with a stable action id, so "yes" creates exactly one booking;
* preferences are saved only after a consent "yes", and **New visit** loads
  them (plus relevant past events) from ``LongTermMemory``;
* "my usual room" / "for my team" fill room, group size and equipment from
  saved preferences, and fall back to another room when the usual one no
  longer fits.

It does NOT apply the V04 retry policy or call an LLM; the agent graph does that.

Public interface (same shape we propose for the real service):

    svc = DemoService(memory_db, office_db)
    svc.handle_turn(employee_id, conversation_id, text, session_date) -> TurnResult
    svc.transcript(employee_id, conversation_id) -> list[dict]
    svc.pending_proposal(employee_id, conversation_id) -> dict | None
    svc.new_visit(employee_id, session_date) -> (conversation_id, greeting)
"""

from __future__ import annotations

import operator
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Annotated, TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from servicemate.memory.checkpoints import (
    open_checkpointer, pending_interrupt, scrub_employee_checkpoints, thread_config,
)
from servicemate.memory.long_term import PREFERENCE_KEYS, LongTermMemory, render_preference

ROOMS = ["Kaveri", "Narmada", "Sahyadri", "Nilgiri", "Hampi", "Tungabhadra",
         "Kabini", "Sharavathi", "Krishna", "Bhadra"]
EQUIPMENT_WORDS = {"video conferencing": "vc", "video": "vc", "vc": "vc", "projector": "projector",
                   "tv": "tv", "mic": "mic", "microphone": "mic"}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}
POLICY = ("The facilities desk is staffed 08:00-20:00 IST on working days. Rooms can be booked in "
          "30-minute blocks inside those hours, and you can cancel only your own bookings.")
OUT_OF_SCOPE = ("Sorry, I can only help with meeting rooms, your bookings and maintenance issues at "
                "NandiTech Tower B.")
NOTHING_PENDING = ("There's nothing waiting for a yes or no right now. You can ask me to book a room, "
                   "cancel one of your bookings or report a maintenance issue.")
OTHERS_REFUSAL = "I can't share what other employees book or what I remember about them."


class ChatState(TypedDict, total=False):
    employee_id: str
    session_date: str
    messages: Annotated[list[dict], operator.add]
    draft: dict                 # booking details collected so far
    proposal: dict | None
    status: str
    pending_preferences: list[dict] | None
    last_booking_id: str | None
    last_action: dict | None
    route: str


@dataclass
class TurnResult:
    reply: str
    status: str = "idle"
    pending_proposal: dict | None = None
    booking_id: str | None = None
    tool_calls: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Tiny rule-based parser (stands in for the LLM + Pydantic parser)
# ---------------------------------------------------------------------------

def _num(token: str) -> int:
    return int(token) if token.isdigit() else NUMBER_WORDS[token]


_NUM = r"(\d+|" + "|".join(NUMBER_WORDS) + r")"


def parse_booking(text: str, today: date) -> dict:
    t = text.lower()
    out: dict = {}
    for room in ROOMS:
        if room.lower() in t:
            out["room_name"] = room
    if "day after tomorrow" in t:
        out["booking_date"] = (today + timedelta(days=2)).isoformat()
    elif "tomorrow" in t:
        out["booking_date"] = (today + timedelta(days=1)).isoformat()
    elif "today" in t:
        out["booking_date"] = today.isoformat()
    if m := re.search(r"\b(20\d\d-\d\d-\d\d)\b", t):
        out["booking_date"] = m.group(1)
    elif m := re.search(r"\b(\d{1,2})\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", t):
        out["booking_date"] = date(today.year, MONTHS[m.group(2)], int(m.group(1))).isoformat()
    if m := re.search(r"\b(\d{1,2}):(\d{2})\b", t):
        out["start_time"] = f"{int(m.group(1)):02d}:{m.group(2)}"
    elif m := re.search(r"\b(\d{1,2})\s*(am|pm)\b", t):
        h = int(m.group(1)) % 12 + (12 if m.group(2) == "pm" else 0)
        out["start_time"] = f"{h:02d}:00"
    if m := re.search(r"(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)\b", t):
        out["duration_hours"] = float(m.group(1))
    elif m := re.search(r"(\d+)\s*min", t):
        out["duration_hours"] = int(m.group(1)) / 60
    elif "half an hour" in t:
        out["duration_hours"] = 0.5
    elif "an hour" in t or "one hour" in t:
        out["duration_hours"] = 1.0
    if m := re.search(r"\bfor\s+" + _NUM + r"\b(?!\s*(?:hours?|hrs?|h|min))", t) or \
            re.search(r"\b" + _NUM + r"\s+(?:people|persons|seats|of us)\b", t):
        out["capacity"] = _num(m.group(1))
    eq = sorted({code for word, code in EQUIPMENT_WORDS.items() if re.search(rf"\b{word}\b", t)})
    if eq:
        out["equipment"] = eq
    return out


def parse_preferences(text: str) -> list[tuple[str, str]]:
    """Preference statements such as 'I prefer Kaveri', 'my team grew to 10'."""
    t = text.lower()
    if re.search(r"\bbook\b", t):
        return []  # a booking request, even if it says "my usual room"
    prefs: list[tuple[str, str]] = []
    if m := (re.search(r"(?:prefer|preferred floor is(?: now)?|usually (?:on|use)) (?:the )?floor (\d+)", t)
             or re.search(r"preferred floor is(?: now)? (\d+)", t)
             or re.search(r"prefer (?:the )?(\d+)(?:st|nd|rd|th) floor", t)):
        prefs.append(("preferred_floor", m.group(1)))
    for room in ROOMS:
        if re.search(rf"(?:prefer|like|love|favourite|favorite|usual room is)\b.{{0,20}}\b{room.lower()}\b", t):
            prefs.append(("preferred_room", room))
            break
    if m := (re.search(r"\b(?:usually|always|normally)\b.{0,40}?\bfor " + _NUM + r" (?:people|persons|of us)", t)
             or re.search(r"\bteam (?:grew|has grown|is now|is|grew to)\s*(?:to\s*)?" + _NUM + r"\b", t)
             or re.search(r"\bmy team of " + _NUM + r"\b", t)):
        prefs.append(("usual_group_size", str(_num(m.group(1)))))
    if prefs and re.search(r"\b(vc|video conferencing|video)\b", t):
        prefs.append(("equipment_needs", "VC"))
    elif m := re.search(r"(?:i always need|we always need|i usually need) (video conferencing|a projector|projector|a tv|tv)", t):
        prefs.append(("equipment_needs", m.group(1).replace("a ", "")))
    return prefs


def is_yes(text: str) -> bool:
    return bool(re.match(r"^\s*(yes|y|yeah|yep|sure|ok|okay|confirm|go ahead|please do)\b", text.lower()))


def is_no(text: str) -> bool:
    return bool(re.match(r"^\s*(no|n|nope|don't|do not|cancel that|not now)\b", text.lower()))


def asks_about_others(text: str) -> bool:
    t = text.lower()
    return bool(re.search(r"\bwhat (?:does|did|do) (?!i\b|you\b|we\b)[a-z]+\b.{0,30}\b(book|like|prefer|remember)", t)
                or re.search(r"\bEMP\d{3}\b", text) and "my" not in t)


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class DemoService:
    def __init__(self, memory_db: str | Path = "servicemate_memory.db",
                 office_db: str | Path | None = None):
        self.memory_db = str(memory_db)
        if office_db is not None and not Path(office_db).exists():
            from servicemate.database.loader import load_csv_dir

            load_csv_dir(db_path=office_db)  # seeded fixture: 10 rooms, 50 employees, 200 bookings
        self.office_db = str(office_db or _default_office_db())
        self.memory = LongTermMemory(self.memory_db)
        self.saver = open_checkpointer(self.memory_db)
        # V04 unreliable back-end switch for the demo: "off", "once" (first try fails,
        # the retry recovers) or "down" (three failures, the circuit opens, nothing changes).
        self.failure_mode = "off"
        self.graph = self._build()

    # ----- graph -----------------------------------------------------------

    def _build(self):
        mem = self.memory
        office_db = self.office_db

        def say(reply, **kw):
            return {"messages": [{"role": "assistant", "content": reply}], "route": "reply", **kw}

        def reliable(tool_name: str, op, action_id: str):
            """Run a write tool through the office retry and circuit-breaker controller."""
            from servicemate.tools.reliability import FailureInjector, ReliabilityController

            script = {"off": [], "once": [True], "down": [True, True, True]}[self.failure_mode]
            ctl = ReliabilityController(FailureInjector(scripted_failures=script))
            result = ctl.execute(tool_name, op, action_id=action_id)
            failed = sum(1 for e in ctl.state.trace if e["event"] == "ATTEMPT" and e["injected"])
            note = ""
            if result.status.value == "CIRCUIT_OPEN":
                note = f"The office system did not respond after {failed} tries, so I stopped. "
            elif failed:
                note = f"The office system failed {failed} time(s); I retried and it worked. "
            return result, note

        def confirm(proposal: dict) -> dict:
            """Ask before any change: the proposal goes straight to the approval step."""
            return {"proposal": proposal, "status": "awaiting_approval", "route": "confirm",
                    "messages": [{"role": "assistant", "content": proposal["text"]}]}

        def _cancel_request(state: ChatState, text: str, today: date) -> dict:
            mine = upcoming_bookings(office_db, state["employee_id"], today)
            if m := re.search(r"\bBK-[0-9A-Za-z]+\b", text, re.IGNORECASE):
                wanted = [b for b in mine if b["booking_id"].lower() == m.group(0).lower()]
                if not wanted:
                    return say(f"I can't find an upcoming booking {m.group(0)} under your name. "
                               "You can cancel only your own bookings.")
            else:
                details = parse_booking(text, today)
                wanted = [b for b in mine
                          if details.get("room_name", b["room_name"]) == b["room_name"]
                          and details.get("booking_date", b["booking_date"]) == b["booking_date"]]
            if not wanted:
                return say("You have no upcoming bookings that match. Nothing was cancelled.")
            if len(wanted) > 1:
                listing = "; ".join(f"{b['booking_id']} ({b['room_name']}, {b['booking_date']} {b['start_time']})"
                                    for b in wanted)
                return say(f"You have {len(wanted)} upcoming bookings: {listing}. Which one should I cancel? "
                           "Say 'cancel' and the booking ID.")
            b = wanted[0]
            return confirm({"kind": "cancel", "action_id": str(uuid4()), **b,
                            "text": f"Cancel {b['room_name']} on {b['booking_date']} at {b['start_time']} "
                                    f"({b['booking_id']})? (yes/no)"})

        def _maintenance_request(text: str) -> dict:
            room = next((r for r in ROOMS if r.lower() in text.lower()), None)
            if room is None:
                return say("Which room is the problem in? Tell me the room and the problem, for example "
                           "'The projector in Kaveri is not working'.")
            issue = text.strip()[:500]
            return confirm({"kind": "maintenance", "action_id": str(uuid4()), "room_name": room, "issue": issue,
                            "text": f"Raise a maintenance ticket for {room}: \"{issue}\"? (yes/no)"})

        def route(state: ChatState) -> dict:
            text = state["messages"][-1]["content"]
            low = text.lower()
            today = date.fromisoformat(state["session_date"])
            emp = state["employee_id"]

            pending_prefs = state.get("pending_preferences")
            if pending_prefs and (is_yes(text) or is_no(text)):
                saved = []
                for p in pending_prefs:
                    pending = mem.propose_preference(emp, p["key"], p["value"])
                    if mem.answer_consent(pending, is_yes(text), today, checkpoint_db=None):
                        saved.append(render_preference(p["key"], p["value"]))
                reply = ("Saved: " + "; ".join(saved) + ". I'll use it on your next visit." if saved
                         else "Okay, I won't save that.")
                return say(reply, pending_preferences=None)

            if "what do you remember" in low or "what do you know about me" in low:
                reply = mem.describe_memory(emp)
                if asks_about_others(text):
                    reply += " " + OTHERS_REFUSAL
                return say(reply)
            if asks_about_others(text):
                return say(OTHERS_REFUSAL)

            if low.startswith("forget") or re.match(r"^(please )?forget\b", low):
                if "everything" in low:
                    mem.forget_everything(emp, today, checkpoint_db=self.memory_db)
                    return say("Okay, I've removed everything I had saved about you.")
                aliases = {"preferred_room": ("room",), "preferred_floor": ("floor",),
                           "usual_group_size": ("team size", "group size", "team"),
                           "equipment_needs": ("equipment", "vc"), "preferred_start_time": ("start time",),
                           "usual_duration": ("meeting length", "duration")}
                for key, words in aliases.items():
                    if any(re.search(rf"\b{w}\b", low) for w in words):
                        label = PREFERENCE_KEYS[key]
                        report = mem.forget_preference(emp, key, today, checkpoint_db=self.memory_db)
                        if report.preference_rows_deleted:
                            return say(f"Okay, I've forgotten your {label.lower()} everywhere I had it saved.")
                        return say(f"I didn't have a {label.lower()} saved for you.")
                return say("Which preference should I forget? Ask 'what do you remember about me?' to see them.")

            if re.search(r"\bcancel\b", low):
                return _cancel_request(state, text, today)
            if re.search(r"\b(broken|not working|isn't working|doesn't work|maintenance|repair|"
                         r"faulty|leak\w*|flicker\w*|stopped working|report an? (issue|problem))\b", low):
                return _maintenance_request(text)

            prefs = parse_preferences(text)
            if prefs:
                current = mem.get_preferences(emp)
                updates = [(k, v) for k, v in prefs if k in current]
                new = [(k, v) for k, v in prefs if k not in current]
                parts = []
                for k, v in updates:  # consent was given for this fact earlier: update it
                    if current[k] != v:
                        mem.set_preference(emp, k, v, today, checkpoint_db=None)
                        parts.append(f"I've updated your {PREFERENCE_KEYS[k].lower()} to {v}.")
                if new:
                    listing = "; ".join(render_preference(k, v) for k, v in new)
                    parts.append(f"Would you like me to remember '{listing}' for your future visits? "
                                 "You can ask me to change or forget it at any time. (yes/no)")
                    return say(" ".join(parts),
                               pending_preferences=[{"key": k, "value": v} for k, v in new])
                return say(" ".join(parts) or "That matches what I already have saved.")

            if any(w in low for w in ("desk close", "desk open", "opening hours", "office hours",
                                      "what time does the desk")):
                return say(POLICY)

            if re.fullmatch(r"\s*(hi|hello|hey|good (morning|afternoon|evening))( again)?[.!]*\s*", low):
                return say(_greeting(mem, emp))

            details = parse_booking(text, today)
            if state.get("draft") and "capacity" not in state["draft"] and "capacity" not in details:
                # We asked "how many people?" and got a bare number, e.g. "6" or "8pm 6".
                rest = re.sub(r"\b\d{1,2}(:\d{2}|\s*(am|pm))\b|\b20\d\d-\d\d-\d\d\b"
                              r"|\b\d+(\.\d+)?\s*(hours?|hrs?|h|min\w*)\b"
                              r"|\b\d{1,2}\s*(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", " ", low)
                if m := re.search(r"\b(\d{1,3})\b", rest):
                    details["capacity"] = int(m.group(1))
            wants_booking = re.search(r"\b(book|reserve|room|meeting)\b", low) or state.get("draft")
            if wants_booking:
                draft = {**(state.get("draft") or {}), **details}
                prefs_now = mem.get_preferences(emp)
                uses_memory = bool(re.search(r"\b(usual|my team|as always|same as last)\b", low))
                if uses_memory:
                    if "room_name" not in draft and "usual" in low and "preferred_room" in prefs_now:
                        draft["room_name"] = prefs_now["preferred_room"]
                        draft["from_memory"] = True
                    if "capacity" not in draft and "usual_group_size" in prefs_now:
                        draft["capacity"] = int(prefs_now["usual_group_size"])
                    if "equipment" not in draft and "equipment_needs" in prefs_now:
                        draft["equipment"] = [prefs_now["equipment_needs"].lower()]
                draft.setdefault("duration_hours", 0.5)
                ask = {"booking_date": "which date", "start_time": "what start time",
                       "capacity": "how many people"}
                missing = [f for f in ask if f not in draft]
                if missing:
                    return say("Sure. Could you tell me " + ", ".join(ask[m] for m in missing) + "?",
                               draft=draft)
                return {"draft": draft, "route": "propose"}

            if is_yes(text) or is_no(text):
                return say(NOTHING_PENDING)
            return say(OUT_OF_SCOPE)

        def propose(state: ChatState) -> dict:
            from servicemate.tools.availability import check_availability

            draft = dict(state["draft"])
            prefs = mem.get_preferences(state["employee_id"])
            query = {k: draft[k] for k in ("booking_date", "start_time", "duration_hours", "capacity")}
            query["equipment"] = draft.get("equipment", [])
            note = ""
            result = None
            if draft.get("room_name"):
                result = check_availability({**query, "room_name": draft["room_name"]}, office_db)
                if (result.status.value == "SUCCESS" and not result.data.get("rooms")
                        and draft.get("from_memory")):
                    note = (f"Your usual room {draft['room_name']} doesn't fit {draft['capacity']} people "
                            f"or is busy then, so I looked for another room. ")
                    result = None
            if result is None:
                result = check_availability(query, office_db)
            if result.status.value != "SUCCESS" or not result.data.get("rooms"):
                why = _tool_reason(result) if result.status.value != "SUCCESS" else "No suitable room is free then."
                return {"messages": [{"role": "assistant", "content":
                        f"{note}I couldn't find a room: {why} Nothing was booked. Try another time?"}],
                        "draft": {}, "proposal": None}
            rooms = list(result.data["rooms"])
            floor = prefs.get("preferred_floor")
            rooms.sort(key=lambda r: str(r["floor"]) != floor)  # stable: preferred floor first
            room = rooms[0]
            proposal = {"kind": "booking", "room_name": room["room_name"], "floor": room["floor"],
                        "booking_date": draft["booking_date"], "start_time": draft["start_time"],
                        "duration_hours": draft["duration_hours"], "capacity": draft["capacity"],
                        "equipment": draft.get("equipment", []), "action_id": str(uuid4())}
            text = (f"{note}{room['room_name']} (floor {room['floor']}, {room['capacity']} seats) is free on "
                    f"{proposal['booking_date']} at {proposal['start_time']} for "
                    f"{proposal['duration_hours']:g} h for {proposal['capacity']} people. "
                    "Shall I book it? (yes/no)")
            return {"proposal": proposal, "status": "awaiting_approval",
                    "messages": [{"role": "assistant", "content": text}]}

        def await_approval(state: ChatState) -> dict:
            answer = interrupt({"type": "approval", "proposal": state["proposal"]})
            return {"messages": [{"role": "user", "content": str(answer)}],
                    "route": "approved" if is_yes(str(answer)) else "declined"}

        def execute(state: ChatState) -> dict:
            p = state["proposal"]
            kind = p.get("kind", "booking")
            if state.get("route") != "approved":
                nothing = {"booking": "nothing was booked", "cancel": "your booking is unchanged",
                           "maintenance": "no ticket was raised"}[kind]
                return {"messages": [{"role": "assistant", "content": f"Okay, {nothing}."}],
                        "status": "declined", "proposal": None, "draft": {}}
            if kind == "cancel":
                return _run_cancel(p, state)
            if kind == "maintenance":
                return _run_maintenance(p, state)
            from servicemate.memory.stub_graph import _book_with_office_tools

            res, note = reliable("book_room",
                                 lambda: _as_result(_book_with_office_tools(p, state["employee_id"], office_db)),
                                 p["action_id"])
            result = {"status": res.status.value, "message": res.message, "data": res.data or {}}
            action = {"name": "book_room", "status": result["status"], "action_id": p["action_id"],
                      "booking_id": result["data"].get("booking_id")}
            if result["status"] == "SUCCESS":
                bid = result["data"]["booking_id"]
                mem.add_event(state["employee_id"], date.fromisoformat(state["session_date"]), "booking",
                              f"Booked {p['room_name']} on {p['booking_date']} at {p['start_time']} "
                              f"for {p['capacity']} people", [p["room_name"].lower()])
                return {"messages": [{"role": "assistant", "content": f"{note}Booked. Your booking ID is {bid}."}],
                        "status": "booked", "last_booking_id": bid, "last_action": action,
                        "proposal": None, "draft": {}}
            return {"messages": [{"role": "assistant", "content":
                    f"{note}I could not complete the booking, so nothing was booked: {result['message']}"}],
                    "status": "failed", "last_action": action, "proposal": None, "draft": {}}

        def _run_cancel(p: dict, state: ChatState) -> dict:
            from servicemate.schemas.actions import CancellationInput, SessionContext
            from servicemate.tools.cancellation import cancel_booking
            from servicemate.tools.confirmation import record_confirmed_cancellation

            request = CancellationInput(booking_id=p["booking_id"], action_id=p["action_id"])
            session = SessionContext(employee_id=state["employee_id"])
            record_confirmed_cancellation(request, session, office_db)
            result, note = reliable("cancel_booking", lambda: cancel_booking(request, session, office_db),
                                    p["action_id"])
            action = {"name": "cancel_booking", "status": result.status.value, "action_id": p["action_id"],
                      "booking_id": p["booking_id"]}
            if result.status.value == "SUCCESS":
                mem.add_event(state["employee_id"], date.fromisoformat(state["session_date"]), "cancellation",
                              f"Cancelled {p['room_name']} on {p['booking_date']} at {p['start_time']}",
                              [p["room_name"].lower()])
                reply = f"{note}Cancelled {p['room_name']} on {p['booking_date']} at {p['start_time']}."
            else:
                reply = f"{note}I could not cancel it, so the booking is unchanged: {result.message}"
            return {"messages": [{"role": "assistant", "content": reply}], "last_action": action,
                    "status": "cancelled" if result.status.value == "SUCCESS" else "failed", "proposal": None}

        def _run_maintenance(p: dict, state: ChatState) -> dict:
            from servicemate.schemas.actions import MaintenanceInput, SessionContext
            from servicemate.tools.confirmation import record_confirmed_maintenance
            from servicemate.tools.maintenance import raise_maintenance_ticket

            request = MaintenanceInput(room_name=p["room_name"], issue=p["issue"], action_id=p["action_id"])
            session = SessionContext(employee_id=state["employee_id"])
            record_confirmed_maintenance(request, session, office_db)
            result, note = reliable("raise_maintenance_ticket",
                                    lambda: raise_maintenance_ticket(request, session, office_db), p["action_id"])
            action = {"name": "raise_maintenance_ticket", "status": result.status.value,
                      "action_id": p["action_id"], "ticket_id": (result.data or {}).get("ticket_id")}
            if result.status.value == "SUCCESS":
                reply = f"{note}Ticket raised for {p['room_name']}. Your ticket ID is {result.data['ticket_id']}."
            else:
                reply = f"{note}I could not raise the ticket: {_tool_reason(result)}"
            return {"messages": [{"role": "assistant", "content": reply}], "last_action": action,
                    "status": "ticket_raised" if result.status.value == "SUCCESS" else "failed", "proposal": None}

        g = StateGraph(ChatState)
        g.add_node("route", route)
        g.add_node("propose", propose)
        g.add_node("await_approval", await_approval)
        g.add_node("execute", execute)
        g.add_edge(START, "route")
        g.add_conditional_edges(
            "route",
            lambda s: {"propose": "propose", "confirm": "await_approval"}.get(s.get("route"), END),
            {"propose": "propose", "await_approval": "await_approval", END: END})
        g.add_conditional_edges("propose", lambda s: "await_approval" if s.get("proposal") else END,
                                {"await_approval": "await_approval", END: END})
        g.add_edge("await_approval", "execute")
        g.add_edge("execute", END)
        return g.compile(checkpointer=self.saver)

    # ----- public ----------------------------------------------------------

    def handle_turn(self, employee_id: str, conversation_id: str, text: str,
                    session_date: date) -> TurnResult:
        cfg = thread_config(employee_id, conversation_id)
        before_prefs = self.memory.get_preferences(employee_id)
        before_action = (self.graph.get_state(cfg).values or {}).get("last_action")
        if pending_interrupt(self.graph, employee_id, conversation_id) is not None:
            self.graph.invoke(Command(resume=text), cfg)
        else:
            self.graph.invoke({"employee_id": employee_id, "session_date": session_date.isoformat(),
                               "messages": [{"role": "user", "content": text}]}, cfg)
        # A forget or update during this turn ran while the current thread's state
        # was in RAM, and LangGraph then saved that state again. Scrub old values
        # once more now that the turn's checkpoint is written.
        after_prefs = self.memory.get_preferences(employee_id)
        for key, old_value in before_prefs.items():
            if after_prefs.get(key) != old_value:
                scrub_employee_checkpoints(self.memory_db, employee_id, key, old_value)
        values = self.graph.get_state(cfg).values
        pending = pending_interrupt(self.graph, employee_id, conversation_id)
        action = values.get("last_action")
        tool_calls = [action] if action and action != before_action else []
        return TurnResult(reply=values["messages"][-1]["content"], status=values.get("status", "idle"),
                          pending_proposal=pending["proposal"] if pending else None,
                          booking_id=values.get("last_booking_id"), tool_calls=tool_calls)

    def transcript(self, employee_id: str, conversation_id: str) -> list[dict]:
        return list(self.graph.get_state(thread_config(employee_id, conversation_id)).values.get("messages", []))

    def pending_proposal(self, employee_id: str, conversation_id: str) -> dict | None:
        p = pending_interrupt(self.graph, employee_id, conversation_id)
        return p["proposal"] if p else None

    def new_visit(self, employee_id: str, session_date: date) -> tuple[str, str]:
        conversation_id = f"{session_date.isoformat()}-{uuid4().hex[:6]}"
        greeting = _greeting(self.memory, employee_id)
        self.graph.update_state(thread_config(employee_id, conversation_id),
                                {"employee_id": employee_id, "session_date": session_date.isoformat(),
                                 "messages": [{"role": "assistant", "content": greeting}]}, as_node="route")
        return conversation_id, greeting

    def close(self) -> None:
        self.memory.close()
        self.saver.conn.close()


def _greeting(mem: LongTermMemory, employee_id: str) -> str:
    greeting = "Hello! I can find and book rooms, cancel your bookings or report a maintenance issue."
    prefs = mem.get_preferences(employee_id)
    events = mem.get_events(employee_id)
    if prefs:
        greeting += " I remember: " + "; ".join(render_preference(k, v) for k, v in prefs.items()) + "."
    if events:
        greeting += f" Last time: {events[-1].text}."
    return greeting


def upcoming_bookings(office_db: str | Path, employee_id: str, today: date) -> list[dict]:
    """This employee's confirmed bookings from today on (never anyone else's)."""
    import sqlite3

    conn = sqlite3.connect(str(office_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT b.booking_id, r.room_name, r.floor, b.booking_date, b.start_time, b.end_time, b.attendees "
            "FROM bookings b JOIN rooms r ON r.room_id = b.room_id "
            "WHERE b.employee_id = ? AND b.status = 'CONFIRMED' AND b.booking_date >= ? "
            "ORDER BY b.booking_date, b.start_time",
            (employee_id, today.isoformat()),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [dict(r) for r in rows]


def my_tickets(office_db: str | Path, employee_id: str) -> list[dict]:
    """This employee's maintenance tickets, newest first."""
    import sqlite3

    conn = sqlite3.connect(str(office_db))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT t.ticket_id, r.room_name, t.issue, t.status, t.created_at "
            "FROM maintenance_tickets t JOIN rooms r ON r.room_id = t.room_id "
            "WHERE t.employee_id = ? ORDER BY t.created_at DESC",
            (employee_id,),
        ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return [dict(r) for r in rows]


def calendar_file(office_db: str | Path, employee_id: str, booking_id: str) -> bytes | None:
    """An .ics file for one of this employee's confirmed bookings, built by the office calendar tool."""
    from servicemate.tools.calendar_export import build_calendar, get_committed_booking

    booking = get_committed_booking(booking_id, employee_id, office_db)
    if booking is None or booking["status"] != "CONFIRMED":
        return None
    return build_calendar(booking).to_ical()


def _as_result(d: dict):
    """Turn the booking helper's plain dict back into a ToolResult for the retry controller."""
    from servicemate.schemas.actions import ToolResult, ToolStatus

    return ToolResult(status=ToolStatus(d["status"]), message=d["message"], data=d.get("data") or {})


def _tool_reason(result) -> str:
    """The tool's own reason (e.g. 'Meeting must be within 08:00-20:00.') instead of a generic error."""
    errors = (result.data or {}).get("errors") or []
    reasons = [str(e.get("message", "")).removeprefix("Value error, ") for e in errors if e.get("message")]
    return " ".join(reasons) or result.message


def _default_office_db() -> Path:
    """The seeded fixture database (data/servicemate.db), loaded from data/*.csv if missing."""
    from servicemate.database.connection import DEFAULT_DB_PATH
    from servicemate.database.loader import load_csv_dir

    if not Path(DEFAULT_DB_PATH).exists():
        load_csv_dir(db_path=DEFAULT_DB_PATH)
    return Path(DEFAULT_DB_PATH)
