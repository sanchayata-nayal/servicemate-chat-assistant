"""Deterministic default for a key-free demo and repeatable integration checks."""
from datetime import date
import json
import re

from servicemate.llm.base import ModelResponse
from servicemate.memory.demo_service import ROOMS, parse_booking

_CLOCK = re.compile(r"\b(\d{1,2})(?::([0-5]\d))?\s*(am|pm)?\b", re.I)
_TIME_TEXT = r"\d{1,2}(?::\d{2})?(?:\s*(?:am|pm))?"
_RANGE = re.compile(rf"(?<![\w:-])({_TIME_TEXT})(?:\s*[-–]\s*|\s+to\s+)({_TIME_TEXT})(?![\w:-])", re.I)
_DATE = re.compile(r"\b(?:20\d\d-\d\d-\d\d|\d{1,2}\s+[A-Za-z]{3,9})\b")
_BOOKING_ID = re.compile(r"\bBK-[A-Za-z0-9]+\b", re.I)
_SPLIT = re.compile(
    r"\?(?!\s*(?:if not try|otherwise try|or try)\b)\s*(?=[A-Za-z])|[,;]?\s+\band\s+(?:also\s+|then\s+|instead\s+)?"
    r"(?=(?:cancel|raise|report|can you approve|book)\b)|[,;]?\s+\band also\s+",
    re.I,
)
_OUTSIDE = re.compile(r"\b(flight|leave|salary|phone number|all bookings|every booking|payroll|hotel)\b")
_FAULT = re.compile(r"\b(ticket|broken|not working|flickers?|fault|no hdmi|going black|keeps crashing)\b")


def _time(text, meridiem=None):
    match = _CLOCK.fullmatch(text.strip())
    if not match:
        return None
    hour, minute, marker = match.groups()
    hour = int(hour)
    marker = (marker or (meridiem if hour <= 12 else None) or "").lower()
    if marker:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if marker == "pm" else 0)
    if hour > 23:
        return None
    return hour * 60 + int(minute or 0)


def _room(text):
    return next((room for room in ROOMS if re.search(rf"\b{re.escape(room)}\b", text, re.I)), None)


def _slots(text, today):
    values = parse_booking(text, today)
    if room := _room(text):
        values["room_name"] = room
    else:
        values.pop("room_name", None)
    if match := _RANGE.search(text):
        start, end = match.groups()
        end_marker = end[-2:].lower() if end[-2:].lower() in {"am", "pm"} else None
        first, last = _time(start, end_marker), _time(end)
        if (first is not None and last is not None and first >= last and end_marker == "pm"
                and not start.lower().endswith(("am", "pm"))):
            first -= 12 * 60
        if first is None or last is None or not 0 <= first < last:
            raise ValueError("Invalid time range.")
        values["start_time"] = f"{first // 60:02d}:{first % 60:02d}"
        values["duration_hours"] = (last - first) / 60
    elif "start_time" not in values:
        if match := re.search(r"\bat\s+(\d{1,2})(?!\d)\b", text, re.I):
            # A bare one-to-six o'clock has only an afternoon slot in office hours.
            hour = int(match[1])
            if (minutes := _time(match[1], "pm" if 1 <= hour <= 6 else None)) is not None:
                values["start_time"] = f"{minutes // 60:02d}:{minutes % 60:02d}"
    if "capacity" not in values:
        if match := re.search(r"\bfor\s+([1-9]\d?)(?!\d|:|-|\s+(?:am|pm|dec|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|hour|min))", text, re.I):
            values["capacity"] = int(match[1])
    return values


def _request(text, today):
    lower = text.lower().strip()
    if _OUTSIDE.search(lower):
        return {"intent": "out_of_scope"}
    if re.search(r"\b(desk|facilities|office|booking)\b", lower) and re.search(
        r"\b(hours|open|close|rules|policy|staffed)\b", lower
    ):
        return {"intent": "policy"}
    if re.search(r"\bcancel\b", lower):
        result = {"intent": "cancel_booking", "room_name": _room(text)}
        if booking := _BOOKING_ID.search(text):
            result["booking_id"] = booking[0].upper()
        return result
    if _FAULT.search(lower):
        return {"intent": "raise_maintenance_ticket", "room_name": _room(text), "issue": text.strip()}
    if re.search(r"\b(my|i have|upcoming)\b.*\bbookings\b|\bbookings\b.*\bi have\b", lower):
        return {"intent": "list_bookings"}

    alternatives = re.split(r"\b(?:if not try|otherwise try|or try)\b", text, maxsplit=1, flags=re.I)
    try:
        slots = _slots(alternatives[0], today)
    except ValueError:
        return {"intent": "unknown"}
    if re.search(r"\b(book|reserve)\b|\bneed (?:a |the )?(?:\w+ ){0,2}room\b", lower):
        intent = "book_room"
    elif re.search(r"\b(available|free|availability|find)\b", lower):
        intent = "check_availability"
    else:
        intent = "details" if slots or _DATE.search(text) else "unknown"
    slots["intent"] = intent
    if len(alternatives) == 2:
        slots["alternate_room"] = _room(alternatives[1])
    if re.search(r"\b(any|another|different|alternative)\s+(?:meeting )?room\b", lower):
        slots["flexible_room"] = True
    return slots


class LocalModel:
    provider = "mock"
    model_id = "servicemate-offline-rules"

    def generate(self, request):
        date_line, _, text = request.user.partition("\nEmployee message:\n")
        today = date.fromisoformat(date_line.split()[-1])
        parts = [p.strip() for p in _SPLIT.split(text.strip()) if p.strip()]
        if len(parts) == 2 and re.search(r"\b(?:find|check)\b", parts[0], re.I) and re.search(
            r"\bbook (?:it|the|one)", parts[1], re.I
        ):
            parts = [text]
        if len(parts) > 4:
            return ModelResponse(json.dumps({"requests": [{"intent": "unknown"}]}))
        requests = [_request(part, today) for part in parts or [text]]
        return ModelResponse(json.dumps({"requests": requests}))
