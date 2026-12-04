"""A01 - Durable conversation checkpoints (save and resume after a restart).
### A01 – Saving and Resuming Conversations After a Restart

ServiceMate uses SQLite and LangGraph Checkpointer to save unfinished conversations. 
This allows a conversation to continue even if the application is restarted.

Each conversation is stored as a LangGraph thread.
Its ID is created using the employee ID and conversation ID:

`<employee_id>::<conversation_id>`

This provides three important benefits:

- **Resume after restart:** 
When the same employee opens the same conversation again, ServiceMate loads the previously saved state. 
This includes the pending proposal, action ID and current workflow step.

- **Employee data security:** 
One employee cannot access another employee's conversation. 
The employee ID is taken from the trusted session, not from the text entered by the user.

- **Find employee conversations:** 
ServiceMate can find all conversations belonging to an employee using a query such as 
`thread_id LIKE 'EMP101::%'`. These conversations can also be cleared when the employee requests to 
forget their saved information.

### How the Graph Owner Can Use It

The following steps show how the graph owner can use the checkpointer:

1. Open the SQLite checkpointer. One checkpointer is used for each application process.
2. Compile the graph with the checkpointer.
3. Create the conversation configuration using the employee ID and conversation ID.
4. Run the graph. It pauses when it reaches `interrupt()`.
5. If the application restarts, retrieve the pending proposal using the same employee ID and conversation ID.
6. When the employee approves the proposal, resume the graph using `Command(resume="yes")`.

### Important Implementation Detail

Any information that must be available after an application restart must be saved 
in the graph state. This includes the proposal, action ID and current workflow step.

The action ID must be created in a node **before** the node that calls `interrupt()`.

This is important because LangGraph runs the interrupted node again from the 
beginning when the conversation resumes. If the action ID is generated inside that node,
a new ID may be created after resuming. Creating it earlier ensures that the same action ID
is maintained throughout the process.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver

DEFAULT_CHECKPOINT_DB = Path("servicemate_memory.db")
_SEP = "::"
_EMPLOYEE_ID = re.compile(r"^[A-Z]{3}\d{3,}$")


# ---------------------------------------------------------------------------
# Thread ids and the checkpointer
# ---------------------------------------------------------------------------

def thread_id_for(employee_id: str, conversation_id: str) -> str:
    if not _EMPLOYEE_ID.match(employee_id):
        raise ValueError(f"Unexpected Employee ID {employee_id!r}")
    if not conversation_id or _SEP in conversation_id:
        raise ValueError("Conversation Id must be non-empty and must not contain '::'")
    return f"{employee_id}{_SEP}{conversation_id}"


def thread_config(employee_id: str, conversation_id: str) -> dict:
    thread_id = thread_id_for(employee_id, conversation_id)
    return {"configurable": { "thread_id": thread_id }}


"""Opens/creates a SQLite file.A SqliteSaver on its own connection. Data survives process restarts."""
def open_checkpointer(db_path: str | Path = DEFAULT_CHECKPOINT_DB) -> SqliteSaver:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    return saver

"""Which all chat the person has.Conversation ids that have saved state for this employee only."""
def list_conversations(db_path: str | Path, employee_id: str) -> list[str]:
    conn = sqlite3.connect(str(db_path))
    try:
        if not _has_tables(conn):
            return []
        rows = conn.execute(
            "SELECT DISTINCT thread_id FROM checkpoints WHERE thread_id LIKE ? ORDER BY thread_id",
            (f"{employee_id}{_SEP}%",),
        ).fetchall()
    finally:
        conn.close()
    return [r[0].split(_SEP, 1)[1] for r in rows]

"""The value passed to ``interrupt()`` if the thread is waiting, else None."""
def pending_interrupt(graph, employee_id: str, conversation_id: str) -> dict | None:
    snapshot = graph.get_state(thread_config(employee_id, conversation_id))
    for task in snapshot.tasks:
        for intr in getattr(task, "interrupts", ()) or ():
            return intr.value
    return None

"""Checkpoint history for evidence: id, step, source, which keys were written."""
def checkpoint_trace(db_path: str | Path, employee_id: str, conversation_id: str) -> list[dict]:
    saver = open_checkpointer(db_path)
    try:
        trace = []
        for tup in saver.list(thread_config(employee_id, conversation_id)):
            meta = tup.metadata or {}
            trace.append({
                "checkpoint_id": tup.checkpoint["id"],
                "step": meta.get("step"),
                "source": meta.get("source"),
                "channels": sorted(k for k in tup.checkpoint.get("channel_values", {})
                                   if not k.startswith("__")),
                "pending_writes": [w[1] for w in (tup.pending_writes or [])],
            })
        return list(reversed(trace))
    finally:
        saver.conn.close()


# ---------------------------------------------------------------------------
# Forget: scrub a value out of every saved checkpoint for one employee
# ---------------------------------------------------------------------------
"""Return a copy of ``obj`` with the preference removed, plus a hit count.
    Handles plain data (str/dict/list/tuple) and Pydantic-style objects such as
    LangChain messages. In dicts, an entry named ``key`` is dropped, and a
    ``{"key": key, "value": ...}`` record (a pending consent) is blanked.
"""
def scrub_value(obj: Any, key: str, patterns: list[re.Pattern]) -> tuple[Any, int]:
    
    from servicemate.memory.long_term import scrub_text

    if isinstance(obj, str):
        return scrub_text(obj, patterns)
    if isinstance(obj, dict):
        hits = 0
        out = {}
        for k, v in obj.items():
            if k == key:
                hits += 1
                continue
            new, n = scrub_value(v, key, patterns)
            out[k] = new
            hits += n
        if out.get("key") == key and "value" in out and out["value"] != "[forgotten]":
            out["value"] = "[forgotten]"
            hits += 1
        return out, hits
    if isinstance(obj, (list, tuple)):
        items, hits = [], 0
        for v in obj:
            new, n = scrub_value(v, key, patterns)
            items.append(new)
            hits += n
        return (type(obj)(items) if isinstance(obj, tuple) else items), hits
    if hasattr(obj, "model_copy") and hasattr(obj, "model_dump"):
        updates, hits = {}, 0
        for name in type(obj).model_fields:
            new, n = scrub_value(getattr(obj, name), key, patterns)
            if n:
                updates[name] = new
                hits += n
        return (obj.model_copy(update=updates) if updates else obj), hits
    return obj, 0

"""Rewrite this employee's checkpoints and pending writes without the value.
    Works on every historical checkpoint, not only the latest, so time-travel
    or replay cannot bring the forgotten value back. Returns rows changed.
"""
def scrub_employee_checkpoints(db_path: str | Path, employee_id: str, key: str, value: str) -> int:
    
    from servicemate.memory.long_term import mention_patterns

    patterns = mention_patterns(key, value)
    saver = open_checkpointer(db_path)
    conn = saver.conn
    serde = saver.serde
    like = f"{employee_id}{_SEP}%"
    changed = 0
    try:
        for thread_id, ns, cid, typ, blob, meta in conn.execute(
            "SELECT thread_id, checkpoint_ns, checkpoint_id, type, checkpoint, metadata "
            "FROM checkpoints WHERE thread_id LIKE ?", (like,)
        ).fetchall():
            checkpoint = serde.loads_typed((typ, blob))
            new_cp, n1 = scrub_value(checkpoint, key, patterns)
            new_meta, n2 = scrub_value(json.loads(meta) if meta else {}, key, patterns)
            if n1 or n2:
                new_typ, new_blob = serde.dumps_typed(new_cp)
                conn.execute(
                    "UPDATE checkpoints SET type = ?, checkpoint = ?, metadata = ? "
                    "WHERE thread_id = ? AND checkpoint_ns = ? AND checkpoint_id = ?",
                    (new_typ, new_blob, json.dumps(new_meta, ensure_ascii=False).encode(),
                     thread_id, ns, cid),
                )
                changed += 1
        for thread_id, ns, cid, task_id, idx, typ, blob in conn.execute(
            "SELECT thread_id, checkpoint_ns, checkpoint_id, task_id, idx, type, value "
            "FROM writes WHERE thread_id LIKE ?", (like,)
        ).fetchall():
            value_obj = serde.loads_typed((typ, blob))
            new_val, n = scrub_value(value_obj, key, patterns)
            if n:
                new_typ, new_blob = serde.dumps_typed(new_val)
                conn.execute(
                    "UPDATE writes SET type = ?, value = ? WHERE thread_id = ? AND checkpoint_ns = ? "
                    "AND checkpoint_id = ? AND task_id = ? AND idx = ?",
                    (new_typ, new_blob, thread_id, ns, cid, task_id, idx),
                )
                changed += 1
        conn.commit()
    finally:
        conn.close()
    return changed


"""Decoded text of every checkpoint and write for one employee (for checks)."""
def checkpoint_text_dump(db_path: str | Path, employee_id: str) -> str:
    
    saver = open_checkpointer(db_path)
    try:
        parts = []
        for typ, blob, meta in saver.conn.execute(
            "SELECT type, checkpoint, metadata FROM checkpoints WHERE thread_id LIKE ?",
            (f"{employee_id}{_SEP}%",),
        ).fetchall():
            parts.append(repr(saver.serde.loads_typed((typ, blob))))
            parts.append(meta.decode() if isinstance(meta, bytes) else str(meta))
        for typ, blob in saver.conn.execute(
            "SELECT type, value FROM writes WHERE thread_id LIKE ?", (f"{employee_id}{_SEP}%",)
        ).fetchall():
            parts.append(repr(saver.serde.loads_typed((typ, blob))))
        return "\n".join(parts)
    finally:
        saver.conn.close()


def _has_tables(conn: sqlite3.Connection) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='checkpoints'"
    ).fetchone() is not None
