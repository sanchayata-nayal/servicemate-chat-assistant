"""ServiceMate Streamlit demo (A05).

    streamlit run app.py

Uses the shared conversation service. Set SERVICEMATE_SAMPLE_REPLIES=true
to run the standalone memory demonstration.

Screen layout:

* **Sidebar** - pick the employee and date, start a **New visit** or **Resume chat**,
  switch the office back-end to "fails once" or "down" (V04 reliability test), and the
  privacy button **Forget everything about me**.
* **Chat** tab - the conversation, an approval card for any change that is waiting
  for "yes" (book, cancel or maintenance ticket), and example requests to click.
* **Bookings & tickets** tab - upcoming bookings with a calendar (.ics) download and a
  Cancel button (own bookings only), plus the employee's maintenance tickets.
* **My memory** tab - saved preferences, each with a Forget button, and past-visit notes.
"""

from __future__ import annotations

import csv
import os
from datetime import date
from pathlib import Path

import streamlit as st

from servicemate.memory.checkpoints import list_conversations, thread_id_for
from servicemate.memory.demo_service import calendar_file, my_tickets, upcoming_bookings
from servicemate.memory.long_term import PREFERENCE_KEYS
from servicemate.agent.tool_runner import FaultPolicy
from servicemate.agent.workflows import proposal_label
from servicemate.event_log import EventLogger

MEMORY_DB = os.getenv("SERVICEMATE_MEMORY_DB", "servicemate_memory.db")
OFFICE_DB = os.getenv("SERVICEMATE_DB")  # default: data/servicemate.db (seeded fixture)
EXAMPLES = [
    "Book a room for 6 people with VC on 2026-12-22 at 10:00 for 1 hour",
    "My preferred floor is 3",
    "What do you remember about me?",
    "The projector in Kaveri is not working",
    "Cancel my booking",
    "When does the facilities desk close?",
]
FAILURE_MODES = {
    "Normal": "off", "Random V04 (20%)": "random", "Fails once, then recovers": "once", "Down (3 failures)": "down",
}


def load_employees(path="data/employees.csv"):
    """Read all employees from the team's data file."""
    with open(path, newline="", encoding="utf-8") as f:
        rows = csv.DictReader(f)
        return {r["employee_id"]: r for r in rows}


EMPLOYEES = load_employees()


@st.cache_resource
def get_service(memory_path, office_path, sample_mode, agent_mode):
    """Share the conversation service. Keep the standalone sample mode for its demo tests."""
    if not sample_mode:
        from servicemate.service import ConversationService

        log = EventLogger(Path("logs/local/streamlit.jsonl"))
        log.path = log.path.with_name(f"{log.run_id}-streamlit.jsonl")
        return ConversationService(
            memory_path, office_path, logger=log, mode=agent_mode,
        ), "ServiceMate agent"
    from servicemate.memory.demo_service import DemoService

    return DemoService(memory_path, office_path), "Sample replies (offline)"


sample = os.getenv("SERVICEMATE_SAMPLE_REPLIES", "").lower() in {"1", "true", "yes"}
svc, mode = get_service(MEMORY_DB, OFFICE_DB, sample, os.getenv("SERVICEMATE_MODE", "fixed"))
office_db = getattr(svc, "office_db", None) or OFFICE_DB or "data/servicemate.db"
memory = getattr(svc, "memory", None)


def send_turn(employee_id, conversation_id, text, today, backend):
    if mode == "ServiceMate agent":
        return svc.handle_turn(employee_id, conversation_id, text, today, fault_policy=FaultPolicy(mode=backend))
    svc.failure_mode = backend
    return svc.handle_turn(employee_id, conversation_id, text, today)


def forget_everything(employee_id: str, today: date) -> None:
    """Remove this employee's preferences, notes and saved chats. Bookings stay."""
    if memory is not None:
        memory.forget_everything(employee_id, today, checkpoint_db=MEMORY_DB)
    saver = getattr(svc, "saver", None)
    if saver is not None:
        for conv in list_conversations(MEMORY_DB, employee_id):
            saver.delete_thread(thread_id_for(employee_id, conv))


st.set_page_config(page_title="ServiceMate", page_icon="🏢", layout="wide")
st.markdown(
    """<style>
    .block-container {padding-top: 2rem; max-width: 1100px;}
    div[data-testid="stMetricValue"] {font-size: 1.3rem;}
    </style>""",
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.markdown("## 🏢 ServiceMate")
    st.caption("NandiTech Tower B facilities desk")
    st.badge(mode, icon="🤖" if "agent" in mode else "📴", color="green" if "agent" in mode else "orange")

    employee = st.selectbox(
        "Employee", list(EMPLOYEES),
        format_func=lambda e: f"{e} · {EMPLOYEES[e]['full_name']}",
    )
    info = EMPLOYEES[employee]
    with st.container(border=True):
        st.markdown(f"**{info['full_name']}**  \n{info['department']} · floor {info['floor']}")
    session_date = st.date_input("Session date", value=date.today())

    if st.button("➕ New visit", use_container_width=True, type="primary"):
        conv, _greeting = svc.new_visit(employee, session_date)
        st.session_state.update(employee=employee, conversation_id=conv)

    saved = list_conversations(MEMORY_DB, employee)
    choice = st.selectbox("Saved conversations", saved[::-1] or ["(none)"], disabled=not saved)
    if st.button("↩️ Resume chat", use_container_width=True, disabled=not saved):
        st.session_state.update(employee=employee, conversation_id=choice)

    st.divider()
    st.markdown("**Office back-end (V04 test)**")
    choices = list(FAILURE_MODES) if mode == "ServiceMate agent" else [x for x in FAILURE_MODES if "Random" not in x]
    failure = st.radio("Back-end behaviour", choices, label_visibility="collapsed")
    backend = FAILURE_MODES[failure]
    st.caption("Simulates an unreliable office system: retries with back-off, and stops after 3 failures.")

    st.divider()
    st.markdown("**Privacy**")
    sure = st.checkbox("I understand this can't be undone", key=f"sure_{employee}")
    if st.button("🗑️ Forget everything about me", use_container_width=True, disabled=not sure):
        forget_everything(employee, session_date)
        st.session_state.pop("conversation_id", None)
        st.toast("Removed your saved preferences, notes and chats. Bookings are kept.")
        st.rerun()
    st.caption("Removes preferences, past-visit notes and saved chats for this employee only. "
               "Bookings are office records: cancel them in **Bookings & tickets**.")

# Changing employee closes the open chat: one employee never sees another's.
if st.session_state.get("employee") != employee:
    st.session_state.pop("conversation_id", None)

conv = st.session_state.get("conversation_id")

st.title(f"Hello, {info['full_name'].split()[0]} 👋")
tab_chat, tab_bookings, tab_memory = st.tabs(["💬 Chat", "📅 Bookings & tickets", "🧠 My memory"])

# ---------------------------------------------------------------- chat
with tab_chat:
    if not conv:
        st.info("Press **New visit** to start, or **Resume chat** to continue a saved conversation.")
    else:
        st.caption(f"Conversation `{conv}`")
        for msg in svc.transcript(employee, conv):
            with st.chat_message(msg["role"], avatar="🧑" if msg["role"] == "user" else "🏢"):
                st.markdown(msg["content"])

        pending = svc.pending_proposal(employee, conv)
        if pending:
            kind = pending.get("kind", "booking")
            with st.container(border=True):
                if kind == "booking":
                    st.markdown("#### ⏳ Book this room?")
                    c = st.columns(4)
                    c[0].metric("Room", pending["room_name"])
                    c[1].metric("Date", pending["booking_date"])
                    c[2].metric("Time", f"{pending['start_time']} · {pending['duration_hours']:g} h")
                    c[3].metric("People", pending["capacity"])
                elif kind == "cancel":
                    st.markdown("#### ⏳ Cancel this booking?")
                    c = st.columns(3)
                    c[0].metric("Room", pending["room_name"])
                    c[1].metric("Date", pending["booking_date"])
                    c[2].metric("Time", f"{pending['start_time']}–{pending['end_time']}")
                elif kind == "batch":
                    st.markdown("#### ⏳ Confirm these actions?")
                    for item in pending["proposals"]:
                        st.markdown(f"- {proposal_label(item)}")
                else:
                    st.markdown("#### ⏳ Raise this maintenance ticket?")
                    st.metric("Room", pending["room_name"])
                    st.write(f"Issue: {pending['issue']}")
                st.caption(f"Action ID `{pending['action_id'][:8]}` · nothing changes until you say yes")
                b1, b2 = st.columns(2)
                if b1.button("✅ Yes", use_container_width=True, type="primary"):
                    send_turn(employee, conv, "yes", session_date, backend)
                    st.rerun()
                if b2.button("✖️ No", use_container_width=True):
                    send_turn(employee, conv, "no", session_date, backend)
                    st.rerun()
        else:
            st.caption("Try one:")
            cols = st.columns(3)
            for i, example in enumerate(EXAMPLES):
                col = cols[i % 3]
                if col.button(example, use_container_width=True):
                    send_turn(employee, conv, example, session_date, backend)
                    st.rerun()

# ---------------------------------------------------------------- bookings
with tab_bookings:
    st.markdown("#### Upcoming bookings")
    rows = upcoming_bookings(office_db, employee, session_date)
    if not rows:
        st.info("No upcoming bookings.")
    for b in rows:
        with st.container(border=True):
            left, cal, right = st.columns([4, 1, 1])
            ics = calendar_file(office_db, employee, b["booking_id"])
            if ics:
                cal.download_button("📅 .ics", ics, file_name=f"{b['booking_id']}.ics", mime="text/calendar",
                                    key=f"ics_{b['booking_id']}", use_container_width=True)
            left.markdown(
                f"**{b['room_name']}** (floor {b['floor']}) · {b['booking_date']} · "
                f"{b['start_time']}–{b['end_time']}  \n"
                f"<small>`{b['booking_id']}`</small>",
                unsafe_allow_html=True,
            )
            if right.button("Cancel", key=f"cancel_{b['booking_id']}", use_container_width=True):
                current = conv
                if current is None:
                    current, _ = svc.new_visit(employee, session_date)
                    st.session_state.update(employee=employee, conversation_id=current)
                send_turn(employee, current, f"Cancel {b['booking_id']}.", session_date, backend)
                st.toast("Open Chat to review the cancellation proposal.")
                st.rerun()

    st.markdown("#### My maintenance tickets")
    tickets = my_tickets(office_db, employee)
    if not tickets:
        st.info("No tickets. Try: “The projector in Kaveri is not working”.")
    for t in tickets:
        icon = {"OPEN": "🟠", "IN_PROGRESS": "🔵", "RESOLVED": "🟢"}.get(t["status"], "⚪")
        st.markdown(f"{icon} **{t['room_name']}** · {t['status']}  \n"
                    f"{t['ticket_id']} · {t['created_at'][:16].replace('T', ' ')} UTC")
        st.text(t["issue"])

# ---------------------------------------------------------------- memory
with tab_memory:
    if memory is None:
        st.info("Memory view is available in sample-reply mode.")
    else:
        prefs = memory.get_preferences(employee)
        st.markdown("#### Saved preferences")
        st.caption("Saved only after you said yes. Only you can see them.")
        if not prefs:
            st.write("Nothing saved.")
        for key, value in prefs.items():
            left, right = st.columns([5, 1])
            left.markdown(f"**{PREFERENCE_KEYS[key]}:** {value}")
            if right.button("Forget", key=f"forget_{key}", use_container_width=True):
                memory.forget_preference(employee, key, session_date, checkpoint_db=MEMORY_DB)
                st.toast(f"Forgot your {PREFERENCE_KEYS[key].lower()}.")
                st.rerun()
        st.markdown("#### Notes from past visits")
        events = memory.get_events(employee)
        if not events:
            st.write("No notes yet.")
        for e in reversed(events[-5:]):
            st.markdown(f"- {e.render()}")

if conv:
    if text := st.chat_input("Ask about rooms, bookings or maintenance"):
        send_turn(employee, conv, text, session_date, backend)
        st.rerun()
