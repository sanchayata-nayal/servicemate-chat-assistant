"""Render the live reply status and details for office-tool retries."""

from html import escape
from itertools import groupby

import streamlit as st

TOOL_NAMES = {
    "check_availability": "Check room availability",
    "list_own_bookings": "Find your bookings",
    "book_room": "Book room",
    "cancel_booking": "Cancel booking",
    "raise_maintenance_ticket": "Create maintenance ticket",
}

OUTCOMES = {
    "SUCCESS": "Succeeded",
    "TEMPORARY_FAILURE": "Temporary failure",
    "CONFLICT": "Conflict",
    "INVALID_INPUT": "Invalid request",
    "PERMISSION_DENIED": "Permission denied",
    "UNCERTAIN": "Outcome could not be verified",
}


def show_reply_status(target, label):
    target.html(
        '<div class="desk-reply-status" role="status">'
        '<span class="desk-typing" aria-hidden="true"><span></span><span></span><span></span></span>'
        f'<span>{escape(label)}</span></div>'
    )


def _activity_line(event):
    kind = event["event"]
    if kind == "ATTEMPT":
        outcome = OUTCOMES.get(event["status"], event["status"].replace("_", " ").capitalize())
        return f"Attempt {event['attempt']} · {outcome}"
    if kind == "RETRY_WAIT":
        return f"Retrying after {round(event['delay_seconds'] * 1000)} ms"
    if kind == "CIRCUIT_OPENED":
        return f"Retries stopped after {event['consecutive_failures']} failures · Circuit opened"
    if kind == "BLOCKED":
        return "Call blocked · Circuit already open"
    return None


def show_tool_activity(events, index):
    if not events:
        return
    with st.expander("Tool activity", icon=":material/sync:", key=f"tool_activity_{index}"):
        for tool, entries in groupby(events, key=lambda event: event["tool_name"]):
            trace = list(entries)
            tool_name = TOOL_NAMES.get(tool, tool.replace("_", " ").capitalize())
            simulated = " · Simulated failure" if any(event["injected"] for event in trace) else ""
            st.markdown(f"**{tool_name}**{simulated}")
            lines = [_activity_line(event) for event in trace]
            st.markdown("  \n".join(line for line in lines if line))
