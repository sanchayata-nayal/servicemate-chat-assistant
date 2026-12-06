"""Deterministic dispatch and approval parsing."""
import re

POLICY = (
    "The facilities desk is staffed 08:00–20:00 IST. "
    "Room bookings must be within those hours. You can cancel only your own bookings."
)
OUT_OF_SCOPE = "Sorry, I can't help with that. I handle Tower B rooms, your own bookings and room maintenance."
NOTHING_PENDING = "There is no pending proposal to approve."

_POLICY = re.compile(
    r"(?i)(?:what (?:time|are)|when|tell me).{0,45}(?:desk|facilities|office|booking).{0,30}"
    r"(?:close|open|hours|rules|policy)(?:\s+(?:today|in IST))?[?.!]*$"
)
_YES = re.compile(r"(?i)(?:yes(?:\s*[, ]\s*(?:confirm|go ahead|cancel it|remember that|(?:to )?both))?|confirm(?: both)?|go ahead)[.!]*")
_NO = re.compile(r"(?i)(?:no(?:\s*[, ]\s*(?:thanks|do not proceed|don't save that|don't book it|cancel that))?|decline)[.!]*")


def is_direct_policy(text):
    return not re.search(r"[,;]|\band\b", text, re.I) and _POLICY.fullmatch(text.strip()) is not None


def is_bulk_change(text):
    return re.search(r"\b(?:cancel|delete|remove)\s+(?:(?:all|every)\s+(?:the\s+)?)(?:room\s+)?(?:bookings?|reservations?)\b",
                     text, re.I) is not None


def approval(text):
    if _YES.fullmatch(text.strip()):
        return "yes"
    if _NO.fullmatch(text.strip()):
        return "no"
    return None
