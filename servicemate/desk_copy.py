"""Plain-language chat copy for the facilities desk."""

import re

from servicemate.desk_records import issue_text

REFERENCE = r"\b(?:BK|MT)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b"
APPROVAL_QUESTION = re.compile(r"(?m)^Do you confirm (?:this action|all these actions)\? Say yes or no\.$")
GREETING = re.compile(r"^Hello[.!] I can find (?:and|or) book (?:a )?rooms?[, ]", flags=re.I)


def user_copy(text):
    if re.fullmatch(rf"Cancel {REFERENCE}\.?\s*", text, re.I):
        return "Cancel my booking."
    return re.sub(REFERENCE, "the reference", issue_text(text))


def assistant_copy(text, pending=None):
    if GREETING.match(text):
        return "Hi! How can I help you today?"
    if APPROVAL_QUESTION.search(text):
        parts = [
            line.strip() for line in APPROVAL_QUESTION.sub("", text).splitlines()
            if not (pending and line.startswith(("- Book ", "- Cancel ", "- Raise a ticket ")))
        ]
        text = "\n".join(line.removeprefix("- ") for line in parts if line)
        if not text and pending:
            return {
                "booking": "Review this room and time before booking.",
                "cancel": "Review the booking you’re about to cancel.",
                "maintenance": "Your report is ready to review.",
                "batch": "Your requests are ready to review.",
            }[pending["kind"]]

    text = re.sub(rf"Booking {REFERENCE} was cancelled successfully\.", "Your booking was cancelled.", text)
    text = re.sub(rf"\s+(?:Booking|Ticket) ID:\s*{REFERENCE}\.?", "", text)
    text = re.sub(rf"{REFERENCE} in ", "", text)
    text = re.sub(rf"^Cancel {REFERENCE}\s+(?:in\s+)?", "Cancel ", text, flags=re.M)
    return re.sub(REFERENCE, "your reference", text)
