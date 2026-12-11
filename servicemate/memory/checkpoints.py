"""Persist employee conversations and pending approvals in SQLite.

Thread IDs use employee_id::conversation_id, with the employee from the session.
Create the action ID before the interrupt so a resumed node keeps the proposal.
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


def thread_id_for(employee_id: str, conversation_id: str) -> str:
    if not _EMPLOYEE_ID.match(employee_id):
        raise ValueError(f"Unexpected Employee ID {employee_id!r}")
    if not conversation_id or _SEP in conversation_id:
        raise ValueError("Conversation Id must be non-empty and must not contain '::'")
    return f"{employee_id}{_SEP}{conversation_id}"


def thread_config(employee_id: str, conversation_id: str) -> dict:
    thread_id = thread_id_for(employee_id, conversation_id)
    return {"configurable": {"thread_id": thread_id}}


def open_checkpointer(db_path: str | Path = DEFAULT_CHECKPOINT_DB) -> SqliteSaver:
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    return saver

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

def pending_interrupt(graph, employee_id: str, conversation_id: str) -> dict | None:
    """Return the payload if this conversation is waiting for approval."""
    snapshot = graph.get_state(thread_config(employee_id, conversation_id))
    for task in snapshot.tasks:
        for intr in getattr(task, "interrupts", ()) or ():
            return intr.value
    return None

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


def scrub_value(obj: Any, key: str, value: str, patterns: list[re.Pattern]) -> tuple[Any, int]:
    """Remove a preference from nested state and return the number of matches."""
    from servicemate.memory.long_term import scrub_text

    if isinstance(obj, str):
        return scrub_text(obj, patterns)
    if isinstance(obj, dict):
        hits = 0
        out = {}
        for k, v in obj.items():
            if k == key and v == value:
                hits += 1
                continue
            new, n = scrub_value(v, key, value, patterns)
            out[k] = new
            hits += n
        return out, hits
    if isinstance(obj, (list, tuple)):
        items, hits = [], 0
        for v in obj:
            # A saved consent prompt for the deleted value must not be
            # approvable later from an old chat.
            if isinstance(v, dict) and v.get("key") == key and v.get("value") == value:
                hits += 1
                continue
            new, n = scrub_value(v, key, value, patterns)
            items.append(new)
            hits += n
        return (type(obj)(items) if isinstance(obj, tuple) else items), hits
    if hasattr(obj, "model_copy") and hasattr(obj, "model_dump"):
        updates, hits = {}, 0
        for name in type(obj).model_fields:
            new, n = scrub_value(getattr(obj, name), key, value, patterns)
            if n:
                updates[name] = new
                hits += n
        return (obj.model_copy(update=updates) if updates else obj), hits
    return obj, 0

def scrub_employee_checkpoints(db_path: str | Path, employee_id: str, key: str, value: str) -> int:
    """Scrub current and historical state so replay cannot restore the value."""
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
            new_cp, n1 = scrub_value(checkpoint, key, value, patterns)
            new_meta, n2 = scrub_value(json.loads(meta) if meta else {}, key, value, patterns)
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
            new_val, n = scrub_value(value_obj, key, value, patterns)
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


def checkpoint_text_dump(db_path: str | Path, employee_id: str) -> str:
    """Decode an employee's checkpoint state for verification."""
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
