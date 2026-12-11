"""Consent, privacy and permitted defaults in the shared conversation."""
import re

from servicemate.agent.router import approval
from servicemate.memory.demo_service import OTHERS_REFUSAL, asks_about_others, parse_preferences
from servicemate.memory.long_term import PREFERENCE_KEYS, render_preference
from servicemate.schemas.conversation import Request

FORGET_ALIASES = {
    "preferred_room": ("room",),
    "preferred_floor": ("floor",),
    "usual_group_size": ("team size", "group size", "team"),
    "equipment_needs": ("equipment", "vc"),
    "preferred_start_time": ("start time",),
    "usual_duration": ("duration", "meeting length"),
}

_BOOKING_RECALL = re.compile(
    r"(?:"
    r"(?:what|which) room did i (?:book|reserve|use) for "
    r"|when did i (?:book|reserve) "
    r"|tell me about my (?:past )?booking (?:for|in|at) "
    r")(?:my |the )?(?P<subject>[^.?!\r\n]+?)[.?!]*",
    re.IGNORECASE,
)
_ANOTHER_REQUEST = re.compile(
    r"\b(?:and|then|also)\s+(?:please\s+)?(?:book|reserve|cancel|check|report|raise|forget)\b",
    re.IGNORECASE,
)


def recall_booking(memory, ctx, text):
    """Answer an explicit request about a saved booking without making a change."""
    match = _BOOKING_RECALL.fullmatch(text.strip())
    if not match or _ANOTHER_REQUEST.search(match["subject"]):
        return None
    if asks_about_others(text):
        return OTHERS_REFUSAL
    events = memory.retrieve(ctx.employee, match["subject"], ctx.today, k=1,
                             kind="booking", match_all=True)
    ctx.event("memory", operation="recall_booking", matched=bool(events))
    if events:
        return f"From your saved booking history: {events[0].text}"
    return "I don’t have a saved booking that matches. Try the room name or check Bookings & tickets."


def greeting(memory, employee, today):
    text = "Hello. I can find or book a room, cancel one of your bookings, or raise a maintenance ticket."
    events = memory.retrieve(employee, "", today, k=1, strategy="recency")
    if events:
        text += f" Last time: {events[0].text}."
    return text


def memory_reply(memory, ctx, text, pending):
    low = text.lower().strip()
    decision = approval(text, kind="memory")
    if pending and decision == "mismatch":
        return "A preference is waiting for consent. Say yes to save it or no to decline.", pending
    if pending and decision in {"yes", "no"}:
        for item in pending:
            pref = memory.propose_preference(ctx.employee, item["key"], item["value"])
            memory.answer_consent(pref, approved=decision == "yes", today=ctx.today)
        ctx.event("memory", operation="consent", accepted=decision == "yes",
                  keys=[item["key"] for item in pending])
        return ("Saved with your permission." if decision == "yes" else "I won't save those preferences."), []

    if "what do you remember" in low or "what do you know about me" in low:
        reply = memory.describe_memory(ctx.employee)
        if asks_about_others(text):
            reply += " " + OTHERS_REFUSAL
        ctx.event("memory", operation="inspect")
        return reply, []
    if asks_about_others(text) and not re.match(r"^(?:please )?cancel ", low):
        ctx.event("memory", operation="refuse_other_employee")
        return OTHERS_REFUSAL, []
    if re.match(r"^(?:please )?forget\b", low):
        if re.search(r"\b(?:everything|all)\b", low):
            # The caller removes all employee checkpoints after this turn is saved.
            memory.forget_everything(ctx.employee, ctx.today, checkpoint_db=None)
            ctx.erase_checkpoints = True
            ctx.event("memory", operation="forget_all")
            return "I erased your saved preferences, notes and chats.", []
        for key, aliases in FORGET_ALIASES.items():
            if any(re.search(rf"\b{alias}\b", low) for alias in aliases):
                result = memory.forget_preference(ctx.employee, key, ctx.today, checkpoint_db=None)
                ctx.event("memory", operation="forget", keys=[key])
                label = PREFERENCE_KEYS[key].lower()
                return (f"I forgot your {label}." if result.preference_rows_deleted
                        else f"I didn't have a {label} saved."), []
        return "Which preference would you like me to forget?", []

    if re.fullmatch(r"(hi|hello|hey|good (morning|afternoon|evening))( again)?[.!]*", low):
        return greeting(memory, ctx.employee, ctx.today), []
    if re.search(r"\b(cancel|broken|ticket|available|maintenance|free)\b", low):
        return None
    prefs = parse_preferences(text)
    if not prefs:
        return None
    current = memory.get_preferences(ctx.employee)
    reply, ask = [], []
    for key, value in prefs:
        if key not in current:
            ask.append({"key": key, "value": value})
        elif current[key] != value:
            memory.set_preference(ctx.employee, key, value, ctx.today)
            reply.append(f"I updated your {PREFERENCE_KEYS[key].lower()} to {value}.")
            ctx.event("memory", operation="update", keys=[key])
    if ask:
        descriptions = "; ".join(render_preference(item["key"], item["value"]) for item in ask)
        reply.append(f"May I remember these for your future visits? {descriptions}. Say yes or no.")
    return " ".join(reply) or "That matches your saved preferences.", ask


def apply_defaults(memory, employee, request, text):
    if request.intent != "book_room" or not re.search(r"\b(usual|my team|as always|same as last)\b", text, re.I):
        return request
    prefs = memory.get_preferences(employee)
    data = request.model_dump()
    if request.room_name is None and "usual" in text.lower() and prefs.get("preferred_room"):
        data.update(room_name=prefs["preferred_room"], flexible_room=True)
    if request.capacity is None and (size := prefs.get("usual_group_size")):
        if size.isdigit() and 1 <= int(size) <= 50:
            data["capacity"] = int(size)
    if request.equipment is None and prefs.get("equipment_needs"):
        data["equipment"] = [prefs["equipment_needs"]]
    return Request.model_validate(data)


def remember_booking(memory, ctx, result, item):
    booking_id = result.data["booking_id"]
    tag = booking_id.lower()
    if any(tag in event.tags for event in memory.get_events(ctx.employee)):
        return
    memory.add_event(
        ctx.employee, ctx.today, "booking",
        f"Booked {item['room_name']} on {item['booking_date']} at {item['start_time']} for {item['capacity']} people",
        tags=[tag, "booking"],
    )
