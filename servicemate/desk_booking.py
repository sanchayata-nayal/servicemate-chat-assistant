"""A one-question-at-a-time room search in the chat composer."""

from datetime import date, datetime, time, timedelta

import streamlit as st

from servicemate.desk_records import display_date, display_time
from servicemate.desk_widgets import card_button
from servicemate.office_policy import OFFICE_CLOSE, OFFICE_OPEN, SLOT_MINUTES, next_booking_day, slot_problem

FIELDS = ("booking_date", "start_time", "minutes", "capacity", "equipment")
STEP_COUNT = len(FIELDS)


def _minutes(value):
    clock = time.fromisoformat(value)
    return clock.hour * 60 + clock.minute


def _start_times():
    for minute in range(_minutes(OFFICE_OPEN), _minutes(OFFICE_CLOSE), SLOT_MINUTES):
        yield f"{minute // 60:02d}:{minute % 60:02d}"


def _step_field(step, fields, today, equipment_choices, key):
    if step == 0:
        default = date.fromisoformat(fields.get("booking_date", next_booking_day(today).isoformat()))
        return st.date_input("What day do you need the room?", value=max(default, today),
                             min_value=today, format="DD/MM/YYYY", required=True, key=key)
    if step == 1:
        starts = list(_start_times())
        default = starts.index(fields.get("start_time", "10:00"))
        return st.selectbox("What time should it start? (IST)", starts, index=default,
                            format_func=display_time, key=key)
    if step == 2:
        minutes_left = _minutes(OFFICE_CLOSE) - _minutes(fields["start_time"])
        durations = list(range(SLOT_MINUTES, min(240, minutes_left) + 1, SLOT_MINUTES))
        default = durations.index(min(fields.get("minutes", 60), durations[-1]))
        return st.selectbox("How long do you need the room?", durations, index=default,
                            format_func=lambda minutes: f"{minutes} minutes", key=key)
    if step == 3:
        return st.number_input("How many people will attend?", min_value=1, max_value=50,
                               value=fields.get("capacity", 4), key=key)
    return st.multiselect("Do you need any equipment?", equipment_choices, key=key,
                          default=fields.get("equipment", []), placeholder="Optional")


@st.fragment
def show_booking_wizard(now, session_date, equipment_choices, submit):
    state = st.session_state.get("booking_wizard")
    if state is None:
        st.rerun()
    step, fields = state["step"], dict(state["fields"])
    last = step == STEP_COUNT - 1
    today = max(now.date(), session_date)
    field = FIELDS[step]
    key = f"booking_question_{field}"

    def back():
        st.session_state["booking_wizard"] = {"step": step - 1, "fields": fields}

    def advance():
        value = st.session_state[key]
        if step == 0:
            if value is None or value < max(datetime.now(now.tzinfo).date(), session_date) or value.weekday() >= 5:
                state["error"] = "Choose a weekday from today onwards."
                return
            value = value.isoformat()
        fields[field] = value
        if not last:
            st.session_state["booking_wizard"] = {"step": step + 1, "fields": fields}
            return

        duration = fields.pop("minutes")
        start = datetime.combine(date.fromisoformat(fields["booking_date"]), time.fromisoformat(fields["start_time"]))
        end = start + timedelta(minutes=duration)
        problem = slot_problem(start.date(), start.time(), end.time())
        if problem or start <= datetime.now(now.tzinfo).replace(tzinfo=None):
            state["error"] = problem or "Go back and choose a start time in the future."
            return
        fields["duration_hours"] = duration / 60
        st.session_state.pop("booking_wizard", None)
        summary = (
            f"Find a room for {fields['capacity']} on {display_date(fields['booking_date'])} "
            f"at {display_time(fields['start_time'])} for {duration} minutes."
        )
        if fields["equipment"]:
            summary += f" I need {', '.join(fields['equipment'])}."
        submit(summary, action={"kind": "find_rooms", "slot": fields}, source="find_rooms", rerun=False)

    with st.container(key="booking_wizard_panel", gap="xsmall"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", gap="xsmall"):
            st.caption(f"Book a room · Step {step + 1} of {STEP_COUNT}")
            st.button("Close", key="close_booking_wizard", icon=":material/close:", type="tertiary",
                      on_click=st.session_state.pop, args=("booking_wizard", None))
        with st.form("booking_questions", border=False):
            with st.container(key="booking_wizard_field"):
                _step_field(step, fields, today, equipment_choices, key)
            with st.container(key="booking_wizard_actions", horizontal=True, horizontal_alignment="right",
                              gap="xsmall"):
                st.form_submit_button("Find rooms" if last else "Continue", type="secondary", on_click=advance,
                                      icon=":material/search:" if last else ":material/arrow_forward:")
                st.form_submit_button("Back", type="tertiary", disabled=step == 0, on_click=back)
        if error := state.get("error"):
            st.error(error)


def show_room_choices(search, submit):
    slot = search["slot"]
    with st.container(key="room_results", gap="small"):
        st.markdown("#### Available rooms")
        st.caption(f"{display_date(slot['booking_date'])} · {display_time(slot['start_time'])} IST · "
                   f"{round(slot['duration_hours'] * 60)} minutes")
        rooms = search["rooms"]
        for index in range(0, len(rooms), 2):
            for column, room in zip(st.columns(2, gap="small"), rooms[index:index + 2]):
                name = room["room_name"]
                with column, st.container(border=True, key=f"room_option_{room['room_id']}", gap="xsmall"):
                    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                        st.markdown(f"**{name}**", width="content")
                        st.badge(f"Seats {room['capacity']}", icon=":material/group:", color="primary")
                    st.caption(f"Floor {room['floor']}")
                    st.caption(room["equipment"].replace(",", " · ") or "No equipment listed")
                    key = f"choose_room_{room['room_id']}"
                    if card_button(f"Choose {name}", loading=f"Checking {name}…", key=key,
                                   type="tertiary", icon=":material/arrow_forward:", width="stretch"):
                        submit(f"I’d like {name}.", action={"kind": "select_room", "room_name": name,
                                                           "search_id": search["id"]}, source=key)
