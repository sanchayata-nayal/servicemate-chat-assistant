"""Deterministic dispatch and approval parsing."""
import re

from servicemate.office_policy import POLICY
OUT_OF_SCOPE = "Sorry, I can't help with that. I handle Tower B rooms, your own bookings and room maintenance."
NOTHING_PENDING = "There is no pending proposal to approve."

_POLICY = re.compile(
    r"(?i)(?:what (?:time|are)|when|tell me).{0,45}(?:desk|facilities|office|booking).{0,30}"
    r"(?:close|open|hours|rules|policy)(?:\s+(?:today|in IST))?[?.!]*$"
)
_YES = re.compile(r"(?i)(?:yes(?:\s*[, ]\s*(?:confirm|go ahead|(?:to )?both))?|confirm(?: both)?|go ahead)[.!]*")
_ACTION_YES = re.compile(r"(?i)yes\s*[, ]\s*(cancel it|remember that)[.!]*")
_NO = re.compile(r"(?i)(?:no(?:\s*[, ]\s*(?:thanks|do not proceed|don't save that|don't book it|cancel that))?|decline)[.!]*")


def is_direct_policy(text):
    return not re.search(r"[,;]|\band\b", text, re.I) and _POLICY.fullmatch(text.strip()) is not None


def is_bulk_change(text):
    return re.search(r"\b(?:cancel|delete|remove)\s+(?:(?:all|every)\s+(?:the\s+)?)(?:room\s+)?(?:bookings?|reservations?)\b",
                     text, re.I) is not None


def approval(text, *, kind=None):
    text = text.strip()
    if match := _ACTION_YES.fullmatch(text):
        target = {"cancel it": "cancel", "remember that": "memory"}[match[1].lower()]
        return "yes" if kind == target else "mismatch"
    if _YES.fullmatch(text):
        if kind in {"booking", "cancel", "maintenance"} and re.search(r"\bboth\b", text, re.I):
            return "mismatch"
        return "yes"
    if _NO.fullmatch(text):
        return "no"
    return None
