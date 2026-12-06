"""Search and resume the current employee's saved conversations."""

from datetime import datetime
import re
from zoneinfo import ZoneInfo

import streamlit as st

from servicemate.desk_copy import user_copy
from servicemate.desk_widgets import card_button
from servicemate.memory.checkpoints import list_conversations, thread_config

IST = ZoneInfo("Asia/Kolkata")


def matching_chats(service, memory_db, employee, query, queued=None):
    tokens = query.casefold().split()
    matches = []
    for conversation in list_conversations(memory_db, employee):
        snapshot = service.graph.get_state(thread_config(employee, conversation))
        messages = snapshot.values.get("messages", [])
        if queued and queued["conversation"] == conversation:
            messages = [*messages, {"role": "user", "content": queued["message"]}]
        requests = [" ".join(user_copy(message["content"]).split()) for message in messages if message["role"] == "user"]
        if not requests:
            continue
        searchable = " ".join(message["content"].casefold() for message in messages)
        if all(token in searchable for token in tokens):
            matches.append((snapshot.created_at or "", conversation, requests[0]))
    return sorted(matches, reverse=True)


def _confirm_deletion(conversation, title, delete):
    @st.dialog("Delete conversation?", width="small")
    def show():
        st.text(title)
        st.write("This permanently removes the messages and any pending request in this chat.")
        with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
            if st.button("Keep chat", key="keep_history_chat"):
                st.rerun()
            if st.button("Delete conversation", key="confirm_delete_chat", type="primary"):
                delete(conversation)

    show()


def show_history(service, memory_db, employee, resume, delete, active_conversation, queued=None):
    with st.container(key="history_panel"):
        st.markdown("### History")
        query = st.text_input("Search conversations", placeholder="Search history", label_visibility="collapsed",
                              icon=":material/search:",
                              key="history_query", persist_state="session")
        with st.container(height=320, border=False, key="history_list", gap="xsmall"):
            matches = matching_chats(service, memory_db, employee, query, queued)
            if not matches:
                st.caption("No conversations match your search." if query else "Your chats will appear here.")
            for updated, conversation, title in matches:
                active = conversation == active_conversation
                safe_title = re.sub(r"([\\\x60*_\[\]<>!:])", r"\\\1", title)
                label = f"**{safe_title}**"
                if updated:
                    day = datetime.fromisoformat(updated).astimezone(IST)
                    label += f"  \n*{day.day} {day:%b %Y}*"
                with st.container(key=f"history_row_{conversation}", horizontal=True,
                                  vertical_alignment="center", gap="xxsmall"):
                    if card_button(label, loading="Opening chat…", key=f"resume_{conversation}",
                                   type="primary" if active else "secondary", width="stretch", help=safe_title):
                        resume(conversation)
                    if st.button("Delete conversation", key=f"history_delete_{conversation}", type="tertiary",
                                 icon=":material/delete_outline:", help="Delete this conversation"):
                        _confirm_deletion(conversation, title, delete)
