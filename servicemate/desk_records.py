"""Readable, employee-scoped booking and ticket views."""

from contextlib import closing
from datetime import date, time
import re

import streamlit as st

from servicemate.database.connection import connect
from servicemate.memory.demo_service import calendar_file, my_tickets

PAGE_SIZE = 6


def display_date(value):
    day = date.fromisoformat(value)
    return f"{day:%a}, {day.day} {day:%b %Y}"


def display_time(value):
    clock = time.fromisoformat(value)
    return clock.strftime("%I:%M %p").lstrip("0")


def issue_text(value):
    return re.sub(r"^\s*Raise a maintenance ticket for [^:\r\n]{1,80}:\s*", "", value, flags=re.I)


def own_bookings(database, employee, category, day, clock, room_query):
    if category == "Cancelled":
        condition, filters = "b.status = 'CANCELLED'", ()
    else:
        operator = ">" if category == "Upcoming" else "<="
        condition = f"b.status = 'CONFIRMED' AND (b.booking_date, b.end_time) {operator} (?, ?)"
        filters = (day.isoformat(), clock.strftime("%H:%M"))
    order = "ASC" if category == "Upcoming" else "DESC"
    with closing(connect(database)) as db:
        return db.execute(
            f"""SELECT b.booking_id, r.room_name, r.floor, b.booking_date, b.start_time,
                b.end_time, b.attendees FROM bookings b JOIN rooms r ON r.room_id = b.room_id
                WHERE b.employee_id = ? AND {condition} AND instr(lower(r.room_name), ?) > 0
                ORDER BY b.booking_date {order}, b.start_time {order}, b.booking_id""",
            (employee, *filters, room_query.casefold()),
        ).fetchall()


def _page(rows, key):
    pages = (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE
    if st.session_state.get(key, 1) > pages:
        st.session_state.pop(key, None)
    page = st.pagination(pages, key=key, max_visible_pages=5) if pages > 1 else 1
    offset = (page - 1) * PAGE_SIZE
    return rows[offset:offset + PAGE_SIZE]


def _booking_card(item, category, database, employee, pending, cancel):
    with st.container(border=True, key=f"booking_card_{category.lower()}_{item['booking_id']}"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", gap="small"):
            st.markdown(f"#### {item['room_name']}", width="content")
            st.badge("Confirmed" if category == "Upcoming" else category,
                     color={"Upcoming": "primary", "Past": "gray", "Cancelled": "orange"}[category])
        st.write(f"**{display_date(item['booking_date'])}** · "
                 f"{display_time(item['start_time'])} – {display_time(item['end_time'])} IST")
        people = item["attendees"]
        st.caption(f"Floor {item['floor']} · {people} {'person' if people == 1 else 'people'}")
        if category == "Upcoming":
            booking_id = item["booking_id"]
            actions = st.container(horizontal=True, gap="small")
            if ics := calendar_file(database, employee, booking_id):
                actions.download_button("Calendar", ics, file_name=f"{item['room_name']}.ics", mime="text/calendar",
                                        key=f"ics_{booking_id}", icon=":material/download:", on_click="ignore")
            if actions.button("Request cancellation", key=f"cancel_{booking_id}", type="tertiary",
                              icon=":material/event_busy:", disabled=bool(pending)):
                cancel(booking_id, item["room_name"])


def show_records(database, employee, day, clock, pending, cancel):
    st.header("Bookings & tickets")
    st.session_state.setdefault("record_section", "Bookings")
    section = st.segmented_control("Records", ["Bookings", "Tickets"], required=True,
                                   label_visibility="collapsed", key="record_section")
    if section == "Tickets":
        tickets = my_tickets(database, employee)
        if not tickets:
            st.info("You have no maintenance tickets yet.")
            return
        st.caption(f"{len(tickets)} {'ticket' if len(tickets) == 1 else 'tickets'}")
        page = _page(tickets, "tickets_page")
        for index in range(0, len(page), 2):
            for column, ticket in zip(st.columns(2), page[index:index + 2]):
                with column, st.container(border=True, key=f"ticket_card_{ticket['ticket_id']}"):
                    status = ticket["status"]
                    st.badge(status.replace("_", " ").title(), color="gray" if status == "RESOLVED" else "primary")
                    st.markdown(f"#### {ticket['room_name']}")
                    st.write(issue_text(ticket["issue"]))
        return

    st.session_state.setdefault("booking_status", "Upcoming")
    status_filter, room_search = st.columns([1, 1], vertical_alignment="center")
    category = status_filter.segmented_control("Booking status", ["Upcoming", "Past", "Cancelled"],
                                              required=True, key="booking_status")
    query = room_search.text_input("Find a booking", placeholder="Search by room", key="booking_query").strip()
    filter_key = (category, query)
    if st.session_state.get("booking_filter") != filter_key:
        st.session_state["booking_filter"] = filter_key
        st.session_state.pop("booking_page", None)
    rows = own_bookings(database, employee, category, day, clock, query)
    if not rows:
        st.info("No bookings match your search." if query else f"You have no {category.lower()} bookings.")
        return
    st.caption(f"{len(rows)} {category.lower()} {'booking' if len(rows) == 1 else 'bookings'}")
    page = _page(rows, "booking_page")
    for index in range(0, len(page), 2):
        for column, item in zip(st.columns(2), page[index:index + 2]):
            with column:
                _booking_card(item, category, database, employee, pending, cancel)
