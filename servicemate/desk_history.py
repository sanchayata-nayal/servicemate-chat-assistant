"""Search and resume the current employee's saved conversations."""

from datetime import datetime
import re
from zoneinfo import ZoneInfo

import streamlit as st

from servicemate.desk_copy import user_copy
from servicemate.desk_widgets import card_button
from servicemate.memory.checkpoints import list_conversations, thread_config

IST = ZoneInfo("Asia/Kolkata")


def matching_chats(service, memory_db, employee, query):
    tokens = query.casefold().split()
    matches = []
    for conversation in list_conversations(memory_db, employee):
        snapshot = service.graph.get_state(thread_config(employee, conversation))
        messages = snapshot.values.get("messages", [])
        requests = [" ".join(user_copy(message["content"]).split()) for message in messages if message["role"] == "user"]
        if not requests:
            continue
        searchable = " ".join(message["content"].casefold() for message in messages)
        if all(token in searchable for token in tokens):
            matches.append((snapshot.created_at or "", conversation, requests[0]))
    return sorted(matches, reverse=True)


def show_history(service, memory_db, employee, resume, active_conversation):
    with st.container(key="history_panel"):
        st.markdown("### History")
        query = st.text_input("Search conversations", placeholder="Search history", label_visibility="collapsed",
                              icon=":material/search:",
                              key="history_query", persist_state="session")
        with st.container(height=320, border=False, key="history_list", gap="xsmall"):
            matches = matching_chats(service, memory_db, employee, query)
            if not matches:
                st.caption("No conversations match your search." if query else "Your chats will appear here.")
            for updated, conversation, title in matches:
                active = conversation == active_conversation
                safe_title = re.sub(r"([\\\x60*_\[\]<>!:])", r"\\\1", title)
                label = f"**{safe_title}**"
                if updated:
                    day = datetime.fromisoformat(updated).astimezone(IST)
                    label += f"  \n*{day.day} {day:%b %Y}*"
                if card_button(label, loading="Opening chat…", key=f"resume_{conversation}",
                               type="primary" if active else "secondary", width="stretch", help=safe_title):
                    resume(conversation)
