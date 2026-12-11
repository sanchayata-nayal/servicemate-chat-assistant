"""Typed office proposals, guarded writes and verified replies."""
from contextlib import closing
from uuid import uuid4
import sqlite3

from pydantic import ValidationError

from servicemate.agent.router import OUT_OF_SCOPE, POLICY
from servicemate.agent.react import search_rooms
from servicemate.database.connection import connect
from servicemate.schemas.actions import (
    AvailabilityInput, BookingInput, CancellationInput, MaintenanceInput,
    SessionContext, ToolResult, ToolStatus,
)
from servicemate.tools.availability import check_availability
from servicemate.tools.booking import book_room
from servicemate.tools.cancellation import cancel_booking
from servicemate.tools.confirmation import record_confirmed_action
from servicemate.tools.maintenance import raise_maintenance_ticket

SLOT_LABELS = {
    "booking_date": "the date", "start_time": "the start time", "capacity": "how many people will attend",
    "booking_id": "the booking ID or room", "room_name": "the room name", "issue": "what is broken",
}
WRITES = {
    "booking": (BookingInput, book_room),
    "cancel": (CancellationInput, cancel_booking),
    "maintenance": (MaintenanceInput, raise_maintenance_ticket),
}


def error_reply(result):
    if result.status in {ToolStatus.TEMPORARY_FAILURE, ToolStatus.CIRCUIT_OPEN}:
        return "I couldn't complete that action because the facilities system is unavailable. Please try again."
    if result.status == ToolStatus.UNCERTAIN:
        return "I could not verify whether the change was saved. Please check the booking before trying again."
    if result.status == ToolStatus.CONFLICT:
        return "That slot is no longer available. Nothing was booked for that proposal."
    errors = result.data.get("errors", [])
    if errors:
        return "I couldn't use those details. " + " ".join(item["message"].removeprefix("Value error, ") for item in errors)
    return result.message


def proposal(kind, payload):
    return {"kind": kind, "action_id": str(uuid4()), **payload}


def proposal_label(item):
    if item["kind"] == "booking":
        return (f"Book {item['room_name']} on {item['booking_date']} at {item['start_time']} IST "
                f"for {item['duration_hours']:g} h for {item['capacity']} people")
    if item["kind"] == "cancel":
        return (f"Cancel {item['booking_id']} in {item['room_name']} on {item['booking_date']} "
                f"from {item['start_time']} to {item['end_time']} IST")
    return f"Raise a ticket for {item['room_name']} about {item['issue']}"


def approval_prompt(items):
    listing = "\n".join(f"- {proposal_label(item)}" for item in items)
    question = "Do you confirm this action?" if len(items) == 1 else "Do you confirm all these actions?"
    return f"{listing}\n{question} Say yes or no."


def owned_bookings(office_db, employee, *, booking_id=None, room=None, today=None):
    with closing(connect(office_db)) as db:
        rows = db.execute("""
            SELECT b.booking_id, b.booking_date, b.start_time, b.end_time, b.status, r.room_name
            FROM bookings b JOIN rooms r ON r.room_id = b.room_id
            WHERE b.employee_id = ?
              AND (? IS NULL OR b.booking_id = ? COLLATE NOCASE)
              AND (? IS NULL OR r.room_name = ? COLLATE NOCASE)
              AND (? IS NULL OR (b.booking_date >= ? AND b.status = 'CONFIRMED'))
            ORDER BY b.booking_date, b.start_time, b.booking_id
        """, (employee, booking_id, booking_id, room, room, today, today)).fetchall()
    return ToolResult(status=ToolStatus.SUCCESS, message="Looked up own bookings.",
                      data={"bookings": [dict(row) for row in rows]})


def available(context, args):
    return context.tools.call("check_availability", lambda: check_availability(args, context.office_db))


def guided_room_request(context, action, previous_search):
    """Check a typed booking request or prepare the exact room the user selected."""
    selection = action["kind"] == "select_room"
    if selection:
        room = action.get("room_name")
        if (not previous_search or action.get("search_id") != previous_search["id"]
                or not any(row["room_name"] == room for row in previous_search["rooms"])):
            return "Please start a new search before choosing a room.", None, None
        raw_slot = {**previous_search["slot"], "room_name": room}
    else:
        raw_slot = action["slot"] if action["kind"] == "find_rooms" else {}

    try:
        slot = AvailabilityInput.model_validate(raw_slot).model_dump(mode="json")
    except ValidationError as exc:
        details = " ".join(error["msg"].removeprefix("Value error, ") for error in exc.errors())
        return f"I couldn't use those booking details. {details}", None, None

    context.event("plan", route="room_selection" if selection else "room_search")
    result = available(context, slot)
    context.event("observe", outcome=result.status.value)
    if result.status != ToolStatus.SUCCESS:
        return error_reply(result), None, None
    rooms = result.data["rooms"]
    if not rooms:
        message = "That room is no longer available. Try another search." if selection else (
            "No rooms match. Try a different time or fewer equipment requirements."
        )
        return message, None, None
    if len(rooms) == 1:
        item = proposal("booking", {**slot, "room_name": rooms[0]["room_name"]})
        return approval_prompt([item]), item, None
    return "These rooms are available. Choose one to review your booking.", None, {
        "id": str(uuid4()), "slot": slot, "rooms": rooms,
    }


def _booking_args(request):
    return {
        "room_name": request.room_name,
        "booking_date": request.booking_date,
        "start_time": request.start_time,
        "duration_hours": request.duration_hours or 1.0,
        "capacity": request.capacity or 1,
        "equipment": request.equipment or [],
    }


def _eligible_room(office_db, args):
    with closing(connect(office_db)) as conn:
        room = conn.execute("SELECT status, capacity, equipment FROM rooms WHERE room_name = ? COLLATE NOCASE",
                            (args["room_name"],)).fetchone()
    return bool(
        room and room["status"] == "AVAILABLE" and room["capacity"] >= args["capacity"]
        and {e.casefold() for e in args["equipment"]}
        <= {e.strip().casefold() for e in room["equipment"].split(",")}
    )


def _prepare_room(context, request):
    args = _booking_args(request)
    try:
        AvailabilityInput.model_validate(args)
    except ValidationError as exc:
        return ("I couldn't use those details. " +
                " ".join(e["msg"].removeprefix("Value error, ") for e in exc.errors())), None
    fallback = []
    if args["room_name"] and request.alternate_room:
        fallback.append(request.alternate_room)
    if args["room_name"] and (request.flexible_room or (
        request.intent == "book_room" and _eligible_room(context.office_db, args)
    )):
        if not fallback or request.flexible_room:
            fallback.append(None)
    if context.mode == "react":
        result, candidates = search_rooms(args, fallback, lambda data: available(context, data), context.event)
    else:
        result = available(context, args)
        if result.status == ToolStatus.SUCCESS and not result.data["rooms"] and fallback:
            context.event("plan", route="fixed_fallback", reason="requested_room_unavailable")
            result = available(context, {**args, "room_name": fallback[0]})
        candidates = result.data.get("rooms", [])
    if result.status != ToolStatus.SUCCESS:
        return error_reply(result), None
    if not candidates:
        return "A suitable room is not available for that request.", None
    if request.intent == "check_availability":
        names = ", ".join(room["room_name"] for room in candidates)
        return f"Available for {args['duration_hours']:g} h at {args['start_time']} IST: {names}.", None
    chosen = candidates[0]["room_name"]
    alternative = args["room_name"] and chosen.casefold() != args["room_name"].casefold()
    prefix = f"{args['room_name']} is unavailable at that time. I found this alternative." if alternative else ""
    return prefix, proposal("booking", {
        **args, "room_name": chosen, "flexible_room": request.flexible_room,
        "alternate_room": request.alternate_room,
    })


def after_booking_conflict(context, item):
    """Look for another explicitly permitted room. A new proposal requires a new yes."""
    if context.mode != "react" or not (item.get("flexible_room") or item.get("alternate_room")):
        return None
    alternate = item.get("alternate_room")
    if alternate and alternate.casefold() == item["room_name"].casefold():
        alternate = None
    if alternate is None and not item.get("flexible_room"):
        return None
    args = {key: item[key] for key in AvailabilityInput.model_fields}
    args["room_name"] = alternate
    context.event("plan", route="react", reason="conflict_after_approval")
    fallback = [None] if alternate and item.get("flexible_room") else []
    result, candidates = search_rooms(
        args, fallback, lambda data: available(context, data), context.event, excluded_room=item["room_name"],
    )
    if result.status != ToolStatus.SUCCESS or not candidates:
        return None
    return proposal("booking", {**args, "room_name": candidates[0]["room_name"]})


def prepare_request(context, request):
    if request.intent in {"book_room", "check_availability"}:
        return _prepare_room(context, request)
    if request.intent in {"cancel_booking", "list_bookings"}:
        result = context.tools.call("list_own_bookings", lambda: owned_bookings(
            context.office_db, context.employee, booking_id=request.booking_id, room=request.room_name,
            today=context.today.isoformat() if request.booking_id is None else None,
        ))
        if result.status != ToolStatus.SUCCESS:
            return error_reply(result), None
        rows = result.data["bookings"]
        if request.intent == "list_bookings":
            listing = "; ".join(f"{r['booking_id']} in {r['room_name']} on {r['booking_date']} at {r['start_time']}" for r in rows)
            return (f"Your bookings: {listing}." if listing else "You have no upcoming bookings."), None
        if not rows:
            return "I can only cancel your own bookings. I couldn't find that booking in your account.", None
        if len(rows) > 1:
            return "Which booking ID do you want to cancel? " + ", ".join(row["booking_id"] for row in rows), None
        if rows[0]["status"] != "CONFIRMED":
            return "That booking is already cancelled or no longer active.", None
        return "", proposal("cancel", rows[0])
    if request.intent == "raise_maintenance_ticket":
        return "", proposal("maintenance", {"room_name": request.room_name, "issue": request.issue})
    if request.intent == "policy":
        return POLICY, None
    if request.intent == "out_of_scope":
        return OUT_OF_SCOPE, None
    return "Could you rephrase the room, booking or maintenance request?", None


def execute_write(context, item):
    kind = item["kind"]
    schema, operation = WRITES[kind]
    payload = {key: item[key] for key in schema.model_fields if key in item}
    try:
        req = schema.model_validate(payload)
        trusted = SessionContext(employee_id=context.employee)
        recorded = record_confirmed_action(req, trusted, context.office_db)
    except (ValidationError, PermissionError, sqlite3.Error):
        return ToolResult(status=ToolStatus.INVALID_INPUT,
                          message="I couldn't validate or record that approval. Please ask for a new proposal.")
    recovery = (req, trusted, recorded.payload_hash, context.office_db) if kind == "booking" else None
    return context.tools.call(
        recorded.tool_name, lambda: operation(req, trusted, context.office_db),
        action_id=req.action_id, recovery=recovery,
    )


def write_reply(kind, result):
    if result.status != ToolStatus.SUCCESS:
        if result.status == ToolStatus.CIRCUIT_OPEN:
            action = {"booking": "book the room", "cancel": "cancel the booking",
                      "maintenance": "file the maintenance ticket"}[kind]
            return f"I couldn't {action} because the facilities system is unavailable. Please try again."
        return error_reply(result)
    if kind == "booking":
        return f"Booked {result.data['room_name']}. Booking ID: {result.data['booking_id']}."
    if kind == "cancel":
        return f"Booking {result.data['booking_id']} was cancelled successfully."
    message = result.message if result.data.get("already_reported") else "Ticket created."
    return f"{message} Ticket ID: {result.data['ticket_id']}."
