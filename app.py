"""Streamlit facilities desk for the shared ServiceMate conversation service."""

from __future__ import annotations

import csv
import os
from datetime import date, datetime, time, timedelta
from pathlib import Path
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import streamlit as st

from servicemate.agent.tool_runner import FaultPolicy
from servicemate.agent.workflows import approval_prompt, proposal_label
from servicemate.event_log import EventLogger
from servicemate.memory.checkpoints import list_conversations, thread_id_for
from servicemate.memory.demo_service import calendar_file, my_tickets, upcoming_bookings
from servicemate.memory.long_term import PREFERENCE_KEYS
from servicemate.office_policy import OFFICE_CLOSE, OFFICE_OPEN, SLOT_MINUTES, next_booking_day, slot_problem

ROOT = Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")
ASSISTANT_TAB = "Assistant"
RECORDS_TAB = "Bookings & tickets"
REPLY_PAUSE = 2.35

FAILURE_MODES = {
    "Normal": "off",
    "Random faults (20%)": "random",
    "Fails once, then recovers": "once",
    "Down (3 failures)": "down",
}
QUICK_REQUESTS = {
    "availability": ("Check availability", ":material/search:"),
    "booking": ("Book a room", ":material/event_available:"),
    "maintenance": ("Report a problem", ":material/build:"),
}


def load_rows(filename):
    with (ROOT / "data" / filename).open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


EMPLOYEES = {row["employee_id"]: row for row in load_rows("employees.csv")}
ROOMS = load_rows("rooms.csv")
ROOM_NAMES = [room["room_name"] for room in ROOMS]
EQUIPMENT = sorted({item.strip() for room in ROOMS for item in room["equipment"].split(",") if item.strip()})


@st.cache_resource
def get_service(memory_path, office_path, sample_mode, agent_mode):
    """Reuse a service across Streamlit reruns."""
    if sample_mode:
        from servicemate.memory.demo_service import DemoService

        return DemoService(memory_path, office_path)

    from servicemate.service import ConversationService

    log = EventLogger(Path("logs/local/streamlit.jsonl"))
    log.path = log.path.with_name(f"{log.run_id}-streamlit.jsonl")
    return ConversationService(memory_path, office_path, logger=log, mode=agent_mode)


def display_date(value):
    day = date.fromisoformat(value)
    return f"{day:%a}, {day.day} {day:%b %Y}"


def show_topbar(service, memory_db, sample_mode):
    with st.container(key="desk_topbar", horizontal=True, vertical_alignment="center",
                      horizontal_alignment="distribute", gap="small"):
        st.html(
            """
            <div class="desk-brand">
                <span class="desk-mark" aria-hidden="true">S</span>
                <div><strong>ServiceMate</strong><span>Tower B Facilities</span></div>
            </div>
            """,
            width="content",
        )

        with st.container(key="desk_controls", width="content", horizontal=True,
                          vertical_alignment="center", gap="small"):
            start = st.button("New chat", key="new_chat", type="tertiary", icon=":material/add:")
            employee = st.session_state.get("desk_employee", next(iter(EMPLOYEES)))
            with st.popover("History", icon=":material/history:", type="tertiary"):
                saved = list_conversations(memory_db, employee)
                choice = None
                if saved:
                    def chat_name(conversation_id):
                        messages = service.transcript(employee, conversation_id)
                        first = next((line["content"] for line in messages if line["role"] == "user"), "New chat")
                        subject = first if len(first) <= 38 else first[:35] + "…"
                        return f"{subject} · {conversation_id[-6:]}"

                    selected = st.selectbox("Saved conversations", saved, format_func=chat_name, key=f"saved_{employee}")
                    if st.button("Resume chat", type="primary"):
                        choice = selected
                else:
                    st.write("Your saved chats will appear here.")

            with st.popover("Workspace", icon=":material/tune:", type="tertiary"):
                employee = st.selectbox(
                    "Employee", list(EMPLOYEES), key="desk_employee",
                    format_func=lambda key: f"{EMPLOYEES[key]['full_name']} · {key}",
                )
                st.caption(EMPLOYEES[employee]["department"])
                animate = st.toggle("Animate replies", value=True, key="animate_replies")
                with st.expander("Demo settings"):
                    session_date = st.date_input("Session date", value=datetime.now(IST).date())
                    options = [name for name in FAILURE_MODES if not (sample_mode and name.startswith("Random"))]
                    mode = st.selectbox("Office system", options)
                    st.caption("Use this control to test temporary office-system failures.")

    if st.session_state.get("employee") != employee:
        st.session_state["employee"] = employee
        for key in ("conversation_id", "quick_request", "queued_turn"):
            st.session_state.pop(key, None)
        choice = None

    return employee, session_date, mode, animate, start, choice


def show_welcome():
    st.html(
        f"""
        <section class="desk-welcome" aria-label="Facilities assistant">
            <p class="desk-kicker">NandiTech Tower B</p>
            <h1>How can we help?</h1>
            <p>Find a meeting room, manage a booking or report an issue.</p>
            <span class="desk-hours">Weekdays · {OFFICE_OPEN}–{OFFICE_CLOSE} IST · {SLOT_MINUTES}-minute slots</span>
        </section>
        """
    )


def show_approval(pending, submit):
    with st.container(border=True, key="approval_panel"):
        st.badge("Approval required", icon=":material/pending_actions:", color="primary")
        kind = pending["kind"]
        if kind == "booking":
            st.markdown(f"#### Book {pending['room_name']}?")
            st.write(
                f"{display_date(pending['booking_date'])} · {pending['start_time']} IST · "
                f"{pending['duration_hours']:g} h · {pending['capacity']} people"
            )
            if pending.get("equipment"):
                st.caption("Equipment requested: " + ", ".join(pending["equipment"]))
        elif kind == "cancel":
            st.markdown(f"#### Cancel your {pending['room_name']} booking?")
            st.write(f"{display_date(pending['booking_date'])} · {pending['start_time']}–{pending['end_time']} IST")
            st.caption(f"Booking {pending['booking_id']}")
        elif kind == "batch":
            st.markdown("#### Review these changes")
            for item in pending["proposals"]:
                st.write(proposal_label(item))
        else:
            st.markdown(f"#### Report a problem in {pending['room_name']}?")
            st.write(pending["issue"])

        st.caption(f"Changes are applied after approval. Action ID `{pending['action_id'][:8]}`.")
        approve, decline = st.columns(2)
        if approve.button("Yes, confirm", key="confirm_action", type="primary", icon=":material/check:", width="stretch"):
            submit("yes")
        if decline.button("No, decline", key="decline_action", width="stretch"):
            submit("no")


def request_form(guide, session_date, now):
    label, icon = QUICK_REQUESTS[guide]
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.markdown(f"#### {label}")
        if st.button("Close form", icon=":material/close:", type="tertiary"):
            st.session_state.pop("quick_request", None)
            st.rerun()

    with st.form(f"guide_{guide}"):
        if guide == "maintenance":
            room = st.selectbox("Room", ROOM_NAMES)
            issue = st.text_area("What needs fixing?", placeholder="e.g. The projector does not turn on.", max_chars=440)
        else:
            room = st.selectbox("Room", ["Any suitable room", *ROOM_NAMES])
            date_field, time_field = st.columns(2)
            booked_date = date_field.date_input("Date", value=next_booking_day(max(session_date, now.date())),
                                                min_value=now.date(), format="DD/MM/YYYY", required=True)
            start = time_field.time_input(
                "Start time (IST)", value=time(10, 0), step=timedelta(minutes=SLOT_MINUTES), required=True,
            )
            duration_field, people_field = st.columns(2)
            length = duration_field.selectbox("Duration", range(SLOT_MINUTES, 4 * 60 + 1, SLOT_MINUTES),
                                               index=1, format_func=lambda minutes: f"{minutes} min")
            people = people_field.number_input("People", min_value=1, max_value=50, value=4)
            equipment = st.multiselect("Equipment", EQUIPMENT, placeholder="Any equipment")
        sent = st.form_submit_button("Send request", type="primary", icon=icon, width="stretch")

    if not sent:
        return None
    if guide == "maintenance":
        if len(issue.strip()) < 5:
            st.error("Add a short description of the issue before sending.")
            return None
        return f"Raise a maintenance ticket for {room}: {issue.strip()}"

    start_at = datetime.combine(booked_date, start)
    end_at = start_at + timedelta(minutes=length)
    problem = (
        "The meeting must end on its booking date."
        if end_at.date() != booked_date else slot_problem(booked_date, start, end_at.time())
    )
    if problem or start_at < now.replace(tzinfo=None):
        st.error(problem or "Choose a start time in the future.")
        return None

    target = "a meeting room" if room == "Any suitable room" else room
    verb = "Book" if guide == "booking" else "Check availability for"
    request = f"{verb} {target} on {booked_date} at {start:%H:%M} for {length} minutes for {people} people"
    return f"{request} with {', '.join(equipment)}." if equipment else f"{request}."


def open_tab(tab):
    st.session_state["next_tab"] = tab
    st.rerun()


def reply_text(text, pending):
    """Use the card for details already shown in an approval prompt."""
    if not pending:
        return text
    items = pending["proposals"] if pending["kind"] == "batch" else [pending]
    prompt = approval_prompt(items)
    if not text.endswith(prompt):
        return text
    return text.removesuffix(prompt).rstrip() or {
        "booking": "I found a room that fits. Review the booking below.",
        "cancel": "I found the booking. Review the cancellation below.",
        "maintenance": "Your maintenance report is ready to review.",
        "batch": "Your requests are ready to review.",
    }[pending["kind"]]


def type_reply(target, text):
    chunk_size = max(2, (len(text) + 79) // 80)
    for length in range(chunk_size, len(text), chunk_size):
        target.markdown(text[:length] + "▍")
        sleep(0.019)
    target.markdown(text)


def show_message(role, text, index):
    avatar = ":material/apartment:" if role == "assistant" else ":material/person:"
    with st.container(key=f"chat_{role}_{index}"), st.chat_message(role, avatar=avatar):
        st.markdown(text)


def show_turn(queued, process, animate):
    show_message("user", queued["message"], "queued")
    with st.chat_message("assistant", avatar=":material/apartment:"):
        indicator = st.empty()
        indicator.html(
            '<div class="desk-typing" role="status"><span></span><span></span><span></span>'
            '<span class="desk-typing-label">ServiceMate is working on your request</span></div>'
        )
        started = monotonic()
        response = process(queued["conversation"], queued["message"])
        if animate:
            sleep(max(0.0, REPLY_PAUSE - (monotonic() - started)))
        text = reply_text(response.reply, response.pending_proposal)
        if animate:
            type_reply(indicator, text)
        else:
            indicator.markdown(text)
    st.rerun()


def show_assistant(messages, pending, session_date, now, submit, show_record_link, process, animate):
    guide = st.session_state.get("quick_request") if not pending else None
    queued = st.session_state.pop("queued_turn", None)
    with st.container(key="assistant_panel"):
        if messages or queued:
            scroll = len(messages) > 6
            with st.container(height=400 if scroll else "content", border=False,
                              autoscroll=True if scroll else None, key="desk_transcript"):
                for index, message in enumerate(messages):
                    role = message["role"]
                    text = message["content"]
                    if index == len(messages) - 1 and role == "assistant":
                        text = reply_text(text, pending)
                    show_message(role, text, index)
                if queued:
                    show_turn(queued, process, animate)
        elif not guide:
            show_welcome()

        if pending:
            show_approval(pending, submit)
        elif guide and (request := request_form(guide, session_date, now)):
            submit(request)
        elif show_record_link and st.button("View bookings & tickets", icon=":material/arrow_forward:"):
            open_tab(RECORDS_TAB)
        placeholder = "Message the facilities desk" if not pending else "Type a correction, or confirm above"
        if message := st.chat_input(placeholder, key="desk_message"):
            submit(message)

        if not pending and not guide:
            with st.container(key="quick_actions", horizontal=True, horizontal_alignment="center", gap="small"):
                for guide, (label, icon) in QUICK_REQUESTS.items():
                    if st.button(label, key=f"quick_{guide}", icon=icon):
                        st.session_state["quick_request"] = guide
                        st.rerun()


def show_records(service, employee, session_date, pending, submit):
    bookings = upcoming_bookings(service.office_db, employee, session_date)
    tickets = my_tickets(service.office_db, employee)
    booking_list, ticket_list = st.columns([1.2, 1], gap="medium")

    with booking_list:
        st.markdown("### Upcoming bookings")
        if not bookings:
            st.info("You have no upcoming bookings. Use the Assistant to find a room.")
        for item in bookings:
            booking_id = item["booking_id"]
            with st.container(border=True):
                st.markdown(f"#### {item['room_name']}")
                st.write(
                    f"{display_date(item['booking_date'])} · {item['start_time']}–{item['end_time']} IST · "
                    f"{item['attendees']} people"
                )
                st.caption(f"Floor {item['floor']} · {booking_id}")
                actions = st.container(horizontal=True, gap="small")
                if ics := calendar_file(service.office_db, employee, booking_id):
                    actions.download_button("Calendar", ics, file_name=f"{booking_id}.ics", mime="text/calendar",
                                            key=f"ics_{booking_id}", icon=":material/download:", on_click="ignore")
                if actions.button("Request cancellation", key=f"cancel_{booking_id}", icon=":material/event_busy:",
                                  disabled=bool(pending), help="Review and confirm the change in the Assistant."):
                    submit(f"Cancel {booking_id}.")

    with ticket_list:
        st.markdown("### Maintenance tickets")
        if not tickets:
            st.info("You have no maintenance tickets. Use Report a problem in the Assistant to raise one.")
        for ticket in tickets:
            status = ticket["status"]
            with st.container(border=True):
                st.badge(status.replace("_", " ").title(),
                         color="primary" if status in {"OPEN", "IN_PROGRESS"} else "gray")
                st.markdown(f"#### {ticket['room_name']}")
                st.text(ticket["issue"])
                st.caption(f"{ticket['ticket_id']} · {ticket['created_at'][:16].replace('T', ' ')} UTC")


def show_preferences(service, employee, session_date, memory_db):
    memory = service.memory
    saved = memory.get_preferences(employee)
    prefs, notes = st.columns(2, gap="medium")
    with prefs:
        st.markdown("### Saved preferences")
        st.caption("Preferences are saved with your permission and scoped to this employee.")
        for key, value in saved.items():
            with st.container(border=True, horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                st.write(f"**{PREFERENCE_KEYS[key]}**  \n{value}")
                if st.button("Forget", key=f"forget_{key}", help=f"Forget {PREFERENCE_KEYS[key].lower()}"):
                    memory.forget_preference(employee, key, session_date, checkpoint_db=memory_db)
                    st.toast("Preference removed.")
                    st.rerun()
        if not saved:
            st.info("Nothing saved yet. Try telling the Assistant “My preferred floor is 3.”")

    with notes:
        st.markdown("### Notes from past visits")
        events = memory.get_events(employee)
        if not events:
            st.info("No past-visit notes yet.")
        for event in reversed(events[-5:]):
            with st.container(border=True):
                st.write(event.render())

    with st.expander("Clear saved memory", icon=":material/delete_outline:"):
        st.write("This clears preferences, notes and saved chats for this employee. Office records are kept.")
        sure = st.checkbox("I want to clear this employee’s saved memory", key=f"sure_{employee}")
        if st.button("Clear saved memory", key="clear_memory", disabled=not sure):
            conversations = list_conversations(memory_db, employee)
            memory.forget_everything(employee, session_date, checkpoint_db=memory_db)
            for conversation_id in conversations:
                service.saver.delete_thread(thread_id_for(employee, conversation_id))
            st.session_state.pop("conversation_id", None)
            st.toast("Saved memory cleared.")
            st.rerun()


def main():
    st.set_page_config(
        page_title="ServiceMate | Facilities desk", page_icon=":material/apartment:",
        layout="wide", initial_sidebar_state="collapsed",
    )
    st.html(ROOT / "app.css")

    memory_db = os.getenv("SERVICEMATE_MEMORY_DB", "servicemate_memory.db")
    office_db = os.getenv("SERVICEMATE_DB")
    sample_mode = os.getenv("SERVICEMATE_SAMPLE_REPLIES", "").lower() in {"1", "true", "yes"}
    service = get_service(memory_db, office_db, sample_mode, os.getenv("SERVICEMATE_MODE", "fixed"))
    employee, session_date, mode, animate, start, choice = show_topbar(service, memory_db, sample_mode)

    if start:
        choice, _ = service.new_visit(employee, session_date)
    if choice:
        st.session_state["conversation_id"] = choice
        st.session_state.pop("quick_request", None)
        open_tab(ASSISTANT_TAB)

    def submit(message):
        conversation = st.session_state.get("conversation_id")
        if not conversation:
            conversation, _ = service.new_visit(employee, session_date)
            st.session_state["conversation_id"] = conversation
        st.session_state["queued_turn"] = {"conversation": conversation, "message": message}
        st.session_state.pop("quick_request", None)
        open_tab(ASSISTANT_TAB)

    def process(conversation, message):
        backend = FAILURE_MODES[mode]
        if sample_mode:
            service.failure_mode = backend
            result = service.handle_turn(employee, conversation, message, session_date)
        else:
            result = service.handle_turn(employee, conversation, message, session_date, fault_policy=FaultPolicy(mode=backend))

        if not service.transcript(employee, conversation):
            st.session_state.pop("conversation_id", None)
            st.toast(result.reply)
        if any(
            call["name"] in {"book_room", "cancel_booking", "raise_maintenance_ticket"} and call["status"] == "SUCCESS"
            for call in result.tool_calls
        ):
            st.session_state["record_link"] = conversation
        else:
            st.session_state.pop("record_link", None)
        return result

    if mode != "Normal":
        st.info(f"Demo mode · {mode}", icon=":material/science:")
    if tab := st.session_state.pop("next_tab", None):
        st.session_state["desk_tabs"] = tab
    assistant, records, preferences = st.tabs(
        [ASSISTANT_TAB, RECORDS_TAB, "My memory"], key="desk_tabs", on_change="rerun",
    )

    conversation = st.session_state.get("conversation_id")
    messages = service.transcript(employee, conversation) if conversation else []
    pending = service.pending_proposal(employee, conversation) if conversation else None
    with assistant:
        show_assistant(
            messages, pending, session_date, datetime.now(IST), submit,
            show_record_link=bool(conversation and st.session_state.get("record_link") == conversation),
            process=process, animate=animate,
        )
    with records:
        show_records(service, employee, session_date, pending, submit)
    with preferences:
        show_preferences(service, employee, session_date, memory_db)


if __name__ == "__main__":
    main()
