"""Streamlit facilities desk for the shared ServiceMate conversation service."""

from __future__ import annotations

import csv
import os
from contextlib import nullcontext
from datetime import datetime, time
from html import escape
from pathlib import Path
from time import monotonic, sleep
from zoneinfo import ZoneInfo

import streamlit as st

from servicemate.agent.tool_runner import FaultPolicy
from servicemate.agent.workflows import proposal_label
from servicemate.desk_access import require_employee, sign_out
from servicemate.desk_activity import show_reply_status, show_tool_activity
from servicemate.desk_booking import show_booking_wizard, show_room_choices
from servicemate.desk_copy import GREETING, assistant_copy, user_copy
from servicemate.desk_history import show_history
from servicemate.desk_records import CANCELLED, TICKETS, UPCOMING, display_date, display_time, issue_text, show_records
from servicemate.desk_widgets import card_button, card_loading
from servicemate.event_log import EventLogger
from servicemate.memory.checkpoints import list_conversations, thread_id_for
from servicemate.memory.long_term import PREFERENCE_KEYS
from servicemate.office_policy import OFFICE_CLOSE, OFFICE_OPEN, SLOT_MINUTES

ROOT = Path(__file__).resolve().parent
IST = ZoneInfo("Asia/Kolkata")
ASSISTANT_TAB = "Assistant"
RECORDS_TAB = "Bookings & tickets"
REPLY_PAUSE = 2.35
RETRY_REPLY_PAUSE = 5.4
RETRY_STATUS_MINIMUM = 2.4

FAILURE_MODES = {
    "Normal": "off",
    "Random faults (20%)": "random",
    "Fails once, then recovers": "once",
    "Down (3 failures)": "down",
}
DEFAULT_OFFICE_MODE = "Fails once, then recovers"


def load_rows(filename):
    with (ROOT / "data" / filename).open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


EMPLOYEES = {row["employee_id"]: row for row in load_rows("employees.csv")}
ROOMS = load_rows("rooms.csv")
ROOM_NAMES = [room["room_name"] for room in ROOMS]
EQUIPMENT = sorted({item.strip() for room in ROOMS for item in room["equipment"].split(",") if item.strip()})


def clear_active_chat():
    for key in ("conversation_id", "queued_turn", "chat_draft", "record_view_link", "booking_wizard"):
        st.session_state.pop(key, None)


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


def show_topbar(employee, sso, sample_mode):
    def close_settings():
        st.session_state["account_settings"] = False

    def open_memory():
        st.session_state["account_menu_open"] = False
        close_settings()
        st.session_state["show_memory"] = True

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
        with st.container(key="desk_switcher", width="content"):
            view = st.segmented_control("Workspace view", (ASSISTANT_TAB, RECORDS_TAB), required=True,
                                        label_visibility="collapsed", key="desk_tabs")
        with st.container(key="desk_controls", width="content", horizontal=True,
                          vertical_alignment="center", gap="small"):
            if st.button("New chat", key="new_chat", type="tertiary", icon=":material/add:"):
                clear_active_chat()
                st.session_state["account_menu_open"] = False
                close_settings()
                open_tab(ASSISTANT_TAB)
            with st.expander("My account", icon=":material/account_circle:", key="account_menu_open",
                             on_change=close_settings):
                with st.container(key="account_menu"):
                    profile = EMPLOYEES[employee]
                    st.markdown(f"**{profile['full_name']}**")
                    st.caption(f"{profile['department']} · Floor {profile['floor']}")
                    st.button("My memory", icon=":material/memory:", type="tertiary", key="open_memory",
                              on_click=open_memory)
                    session_date = datetime.now(IST).date()
                    mode = "Normal"
                    with st.expander("Settings", icon=":material/settings:", key="account_settings",
                                     type="compact", on_change="rerun"):
                        animate = st.toggle("Animate replies", value=True, key="animate_replies")
                        if not sso:
                            st.caption("Demo controls")
                            session_date = st.date_input("Session date", value=session_date)
                            options = [name for name in FAILURE_MODES if not (sample_mode and name.startswith("Random"))]
                            default_mode = "Normal" if sample_mode else DEFAULT_OFFICE_MODE
                            mode = st.radio("Office system", options, index=options.index(default_mode),
                                            key="office_failure_mode")
                    st.button("Sign out", icon=":material/logout:", type="tertiary", key="sign_out",
                              on_click=sign_out, args=(sso,))
    return view, session_date, mode, animate


def show_welcome(first_name):
    st.html(
        f"""
        <section class="desk-welcome">
            <div>
                <p class="desk-kicker">NandiTech Tower B</p>
                <h1>Welcome, {escape(first_name)}</h1>
                <p>Find a meeting room, manage your bookings, or let me know what needs fixing.</p>
                <div class="desk-hours">
                    <span>Booking hours</span>
                    <strong>{display_time(OFFICE_OPEN)} to {display_time(OFFICE_CLOSE)} IST</strong>
                    <span>Monday to Friday · Book in {SLOT_MINUTES}-minute blocks</span>
                </div>
            </div>
        </section>
        """
    )


def show_approval(pending, submit, *, loading_key=None):
    with st.container(border=True, key="approval_panel_busy" if loading_key else "approval_panel"):
        st.badge("Approval required", icon=":material/pending_actions:", color="primary")
        kind = pending["kind"]
        if kind == "booking":
            st.markdown(f"#### Book {pending['room_name']}?")
            st.write(
                f"{display_date(pending['booking_date'])} · {display_time(pending['start_time'])} IST · "
                f"{pending['duration_hours']:g} h · {pending['capacity']} people"
            )
            if pending.get("equipment"):
                st.caption("Equipment requested: " + ", ".join(pending["equipment"]))
        elif kind == "cancel":
            st.markdown(f"#### Cancel your {pending['room_name']} booking?")
            st.write(f"{display_date(pending['booking_date'])} · {display_time(pending['start_time'])}"
                     f" – {display_time(pending['end_time'])} IST")
        elif kind == "batch":
            st.markdown("#### Review these changes")
            for item in pending["proposals"]:
                if item["kind"] == "maintenance":
                    st.write(f"{item['room_name']} · {issue_text(item['issue'])}")
                else:
                    st.write(assistant_copy(proposal_label(item)))
        else:
            st.markdown(f"#### Report a problem in {pending['room_name']}?")
            st.write(issue_text(pending["issue"]))

        st.caption("Your changes will be saved after you confirm.")
        approve, decline = st.columns(2)
        for column, key, label, answer, status in (
            (approve, "confirm_action", "Yes, confirm", "yes", "Confirming…"),
            (decline, "decline_action", "No, decline", "no", "Dismissing…"),
        ):
            with column:
                style = "primary" if answer == "yes" else "secondary"
                if loading_key == key:
                    card_loading(status)
                elif loading_key:
                    st.button(label, key=f"{key}_busy", width="stretch", disabled=True, type=style)
                elif card_button(label, loading=status, key=key, width="stretch", type=style):
                    submit(answer, source=key)


def report_problem(submit):
    @st.dialog("Report a problem", width="small")
    def show():
        st.write("Tell me what needs fixing and where it’s happening.")
        with st.form("guide_maintenance", border=False):
            room = st.selectbox("Room", ROOM_NAMES)
            issue = st.text_area("What needs fixing?", placeholder="e.g. The projector does not turn on.", max_chars=440)
            sent = st.form_submit_button("Review report", type="primary", width="stretch")
        if sent:
            if len(issue.strip()) < 5:
                st.error("Add a short description of the issue before sending.")
                return
            submit(f"Raise a maintenance ticket for {room}: {issue.strip()}")

    show()


def open_tab(tab, *, rerun=True):
    st.session_state["next_tab"] = tab
    if rerun:
        st.rerun()


def type_reply(target, text):
    chunk_size = max(2, (len(text) + 69) // 70)
    for length in range(chunk_size, len(text), chunk_size):
        target.markdown(text[:length] + "▍")
        sleep(0.029)
    target.markdown(text)


def show_message(role, text, index):
    avatar = ":material/apartment:" if role == "assistant" else ":material/person:"
    with st.container(key=f"chat_{role}_{index}"), st.chat_message(role, avatar=avatar):
        st.empty().markdown(text)


def start_turn(queued, index):
    show_message("user", user_copy(queued["message"]), index)
    with st.container(key=f"chat_assistant_{index + 1}"), st.chat_message("assistant", avatar=":material/apartment:"):
        indicator = st.empty()
        label = "Opening cancellation review…" if queued.get("source") == "cancel_booking" else "Working on your request…"
        show_reply_status(indicator, label)
    return indicator


def finish_turn(queued, indicator, process, animate):
    started = monotonic()
    retry_started = None
    retry_tool = None
    next_status = "Preparing your reply…"

    def on_tool_event(event):
        nonlocal retry_started, retry_tool, next_status
        if event["event"] == "RETRY_WAIT":
            retry_tool = event["tool_name"]
            next_status = "Preparing your reply…"
            if retry_started is None:
                retry_started = monotonic()
                show_reply_status(indicator, "The office system didn’t respond. Retrying…")
        elif event["tool_name"] == retry_tool:
            if event["event"] == "CIRCUIT_OPENED":
                next_status = "The office system is unavailable. Preparing an update…"
            elif event["event"] == "ATTEMPT" and event["status"] == "SUCCESS":
                next_status = "The retry succeeded. Preparing your reply…"

    response, search, record_view = process(
        queued["conversation"], queued["message"], queued.get("action"), on_tool_event,
    )
    if retry_started is not None:
        deadline = max(started + RETRY_REPLY_PAUSE, retry_started + RETRY_STATUS_MINIMUM)
        sleep(max(0.0, deadline - 1.1 - monotonic()))
        show_reply_status(indicator, next_status)
        sleep(max(0.0, deadline - monotonic()))
    elif animate:
        sleep(max(0.0, REPLY_PAUSE - (monotonic() - started)))
    text = assistant_copy(response.reply, response.pending_proposal)
    if animate:
        type_reply(indicator, text)
    else:
        indicator.markdown(text)
    return response, search, record_view


def show_assistant(messages, pending, search, employee, session_date, now, submit, record_view, process, animate,
                   demo_mode):
    def start_wizard():
        st.session_state["booking_wizard"] = {"step": 0, "fields": {}}

    def send_message():
        if message := st.session_state["desk_message"]:
            st.session_state.pop("booking_wizard", None)
            submit(message, rerun=False)

    queued = st.session_state.pop("queued_turn", None)
    if messages and messages[0]["role"] == "assistant" and GREETING.match(messages[0]["content"]):
        messages = messages[1:]

    with st.container(key="assistant_panel"):
        with st.container(height=400, border=False, autoscroll=True, key="desk_transcript"):
            if messages or queued:
                for index, message in enumerate(messages):
                    role = message["role"]
                    if role == "assistant":
                        text = assistant_copy(message["content"], pending if index == len(messages) - 1 else None)
                    else:
                        text = user_copy(message["content"])
                    show_message(role, text, index)
                    if demo_mode:
                        show_tool_activity(message.get("tool_activity"), index)
                if queued:
                    indicator = start_turn(queued, len(messages))
                    with st.container(key=f"turn_activity_{len(messages) + 1}"):
                        activity = st.empty()
            elif not st.session_state.get("booking_wizard"):
                show_welcome(EMPLOYEES[employee]["full_name"].split()[0])

            processing_action = st.empty()
            actions = st.empty()

        source = queued.get("source") if queued else None
        with st.container(key="composer_dock"):
            wizard = st.empty()
            if source == "find_rooms":
                with wizard.container(), st.container(key="booking_wizard_loading"):
                    card_loading("Finding rooms…")
            elif st.session_state.get("booking_wizard") and not pending:
                with wizard.container():
                    show_booking_wizard(now, session_date, EQUIPMENT, submit)

            st.chat_input("Message the facilities desk", key="desk_message", submit_mode="disable",
                          on_submit=send_message)
            shortcuts = st.container()

        if queued:
            with processing_action.container():
                if pending and source in {"confirm_action", "decline_action"}:
                    show_approval(pending, submit, loading_key=source)
                elif search and source and source.startswith("choose_room_"):
                    card_loading(f"Checking {queued['action']['room_name']}…")
            response, search, record_view = finish_turn(queued, indicator, process, animate)
            processing_action.empty()
            if source == "find_rooms":
                wizard.empty()
            pending = response.pending_proposal
            with activity.container():
                show_tool_activity(getattr(response, "tool_activity", []), len(messages) + 1)

        with actions.container():
            if pending:
                show_approval(pending, submit)
            elif search and not st.session_state.get("booking_wizard"):
                show_room_choices(search, submit)
            elif record_view and st.button("View bookings & tickets", icon=":material/arrow_forward:"):
                st.session_state["record_view"] = record_view
                for key in ("booking_query", "booking_search_open", "booking_page", "tickets_page"):
                    st.session_state.pop(key, None)
                open_tab(RECORDS_TAB)

        if not pending and not st.session_state.get("booking_wizard"):
            with shortcuts.container(), st.container(key="quick_actions", horizontal=True,
                                                     horizontal_alignment="center", gap="small"):
                st.button("Book a room", key="quick_booking", icon=":material/event_available:", on_click=start_wizard)
                if st.button("Report a problem", key="quick_maintenance", icon=":material/build:"):
                    report_problem(submit)


def show_preferences(service, employee, session_date, memory_db):
    st.caption("Your saved preferences and past-visit notes are still here when you sign in again.")
    memory = service.memory
    saved = memory.get_preferences(employee)
    prefs, notes = st.columns(2, gap="medium")
    with prefs:
        st.markdown("### Saved preferences")
        st.caption("You can review or forget the preferences you’ve agreed to save.")
        for key, value in saved.items():
            with st.container(border=True, horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                st.write(f"**{PREFERENCE_KEYS[key]}**  \n{value}")
                if st.button("Forget", key=f"forget_{key}", help=f"Forget {PREFERENCE_KEYS[key].lower()}"):
                    memory.forget_preference(employee, key, session_date, checkpoint_db=memory_db)
                    st.toast("Preference removed.")
                    st.session_state["show_memory"] = True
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

    with st.expander("Clear my saved memory", icon=":material/delete_outline:"):
        st.write("This clears your preferences, notes and chats. Your bookings and tickets stay in your workspace.")
        sure = st.checkbox("I want to clear my saved memory", key=f"sure_{employee}")
        if st.button("Clear my saved memory", key="clear_memory", disabled=not sure):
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

    employee, sso = require_employee(EMPLOYEES)
    memory_db = os.getenv("SERVICEMATE_MEMORY_DB", "servicemate_memory.db")
    office_db = os.getenv("SERVICEMATE_DB")
    sample_mode = os.getenv("SERVICEMATE_SAMPLE_REPLIES", "").lower() in {"1", "true", "yes"}
    service = get_service(memory_db, office_db, sample_mode, os.getenv("SERVICEMATE_MODE", "fixed"))
    if tab := st.session_state.pop("next_tab", None):
        st.session_state["desk_tabs"] = tab
    st.session_state.setdefault("desk_tabs", ASSISTANT_TAB)
    view, session_date, mode, animate = show_topbar(employee, sso, sample_mode)
    demo_mode = mode != "Normal" and not sample_mode

    def resume(conversation):
        st.session_state["conversation_id"] = conversation
        st.session_state.pop("booking_wizard", None)
        open_tab(ASSISTANT_TAB)

    def submit(message, *, action=None, source=None, rerun=True):
        conversation = st.session_state.get("conversation_id")
        if not conversation:
            conversation, _ = service.new_visit(employee, session_date)
            st.session_state["conversation_id"] = conversation
        st.session_state["queued_turn"] = {
            "conversation": conversation, "message": message, "action": action, "source": source,
        }
        open_tab(ASSISTANT_TAB, rerun=rerun)

    def delete_conversation(conversation):
        with (nullcontext() if sample_mode else service.lock):
            service.saver.delete_thread(thread_id_for(employee, conversation))
        if st.session_state.get("conversation_id") == conversation:
            clear_active_chat()
        if used := st.session_state.get("office_retries_used"):
            used.discard(conversation)
        st.rerun()

    def room_search(conversation):
        return service.room_search(employee, conversation) if conversation and not sample_mode else None

    def process(conversation, message, action, on_tool_event):
        backend = FAILURE_MODES[mode]
        if sample_mode:
            service.failure_mode = backend
            if action and action["kind"] == "find_rooms":
                slot = action["slot"]
                message = (f"Book a room on {slot['booking_date']} at {slot['start_time']} for "
                           f"{slot['duration_hours']:g} hours for {slot['capacity']} people")
                if slot["equipment"]:
                    message += f" with {', '.join(slot['equipment'])}"
            result = service.handle_turn(employee, conversation, message, session_date)
        else:
            recovered_chats = st.session_state.setdefault("office_retries_used", set())
            if backend == "once" and conversation in recovered_chats:
                backend = "off"

            def observe(event):
                if backend == "once" and event["injected"]:
                    recovered_chats.add(conversation)
                on_tool_event(event)

            result = service.handle_turn(employee, conversation, message, session_date,
                                         fault_policy=FaultPolicy(mode=backend, record_activity=demo_mode,
                                                                  on_event=observe),
                                         guided_action=action)

        if not service.transcript(employee, conversation):
            st.session_state.pop("conversation_id", None)
            st.toast(result.reply)
            st.rerun()
        writes = {call["name"] for call in result.tool_calls if call["status"] == "SUCCESS"} & {
            "book_room", "cancel_booking", "raise_maintenance_ticket",
        }
        record_view = None
        if writes:
            record_view = {
                frozenset({"raise_maintenance_ticket"}): TICKETS,
                frozenset({"cancel_booking"}): CANCELLED,
            }.get(frozenset(writes), UPCOMING)
            st.session_state["record_view_link"] = (conversation, record_view)
        else:
            st.session_state.pop("record_view_link", None)
        return result, room_search(conversation), record_view

    conversation = st.session_state.get("conversation_id")
    pending = service.pending_proposal(employee, conversation) if conversation else None
    # Keep a fixed position for each view and clear only the inactive one.
    assistant_view = st.container(key="desk_chat_layout") if view == ASSISTANT_TAB else st.empty()
    records_view = st.container(key="records_panel") if view == RECORDS_TAB else st.empty()
    if view == ASSISTANT_TAB:
        messages = service.transcript(employee, conversation) if conversation else []
        search = room_search(conversation)
        linked_conversation, record_view = st.session_state.get("record_view_link", (None, None))
        with assistant_view:
            chat, history = st.columns([3.1, 1], gap="medium")
            with history, st.container(key="desk_chat_history"):
                show_history(service, memory_db, employee, resume, delete_conversation, conversation,
                             st.session_state.get("queued_turn"))
            with chat, st.container(key="desk_chat_main"):
                show_assistant(
                    messages, pending, search, employee, session_date, datetime.now(IST), submit,
                    record_view=record_view if linked_conversation == conversation else None,
                    process=process, animate=animate, demo_mode=demo_mode,
                )
    if view == RECORDS_TAB:
        now = datetime.now(IST)
        clock = now.time() if session_date == now.date() else time.min
        with records_view:
            show_records(service.office_db, employee, session_date, clock, pending,
                         cancel=lambda booking_id, _: submit(f"Cancel {booking_id}.", source="cancel_booking"))

    if st.session_state.pop("show_memory", False):
        @st.dialog("My memory", width="medium")
        def memory_dialog():
            show_preferences(service, employee, session_date, memory_db)

        memory_dialog()


if __name__ == "__main__":
    main()
