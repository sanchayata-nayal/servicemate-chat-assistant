"""Search and resume the current employee's saved conversations."""

from datetime import datetime

import streamlit as st

from servicemate.desk_copy import user_copy
from servicemate.memory.checkpoints import list_conversations, thread_config

PAGE_SIZE = 5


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


def show_history(service, memory_db, employee, resume, timezone, active_conversation):
    with st.container(key="history_panel"):
        st.markdown("### Chat history")
        query = st.text_input("Search conversations", placeholder="Search by topic or phrase",
                              key="history_query", persist_state="session")
        if st.session_state.get("last_history_query") != query:
            st.session_state["last_history_query"] = query
            st.session_state.pop("history_page", None)
        matches = matching_chats(service, memory_db, employee, query)
        if not matches:
            st.caption("No conversations match your search." if query else "Your conversations will appear here after your first request.")
            return

        page_count = (len(matches) + PAGE_SIZE - 1) // PAGE_SIZE
        if st.session_state.get("history_page", 1) > page_count:
            st.session_state.pop("history_page", None)
        page = st.pagination(page_count, key="history_page") if page_count > 1 else 1
        st.caption(f"{len(matches)} conversation{'s' if len(matches) != 1 else ''}")
        for updated, conversation, title in matches[(page - 1) * PAGE_SIZE:page * PAGE_SIZE]:
            active = conversation == active_conversation
            with st.container(border=True, key=f"history_entry_{conversation}"):
                label = title[:49] + "…" if len(title) > 49 else title
                if st.button(label, key=f"resume_{conversation}", icon=":material/chat_bubble_outline:",
                             type="secondary" if active else "tertiary", width="stretch",
                             help=f"{'Current chat' if active else 'Resume chat'}: {title}"):
                    resume(conversation)
                if updated:
                    day = datetime.fromisoformat(updated).astimezone(timezone)
                    st.caption(f"{day:%d %b %Y · %H:%M} IST")
