"""A02 / A04 – Long-Term Employee Memory

ServiceMate stores two types of memory for each employee.
All records are linked to the employee ID to keep their information private.

1. Preferences (Semantic Memory)
- Stores preferences such as the employee's preferred floor.
- Asks for permission before saving a preference.
- Replaces the old value and removes old copies, so only the current value can be recalled..
- Only approved preference keys can be saved.

2. Events (Episodic Memory)
- Stores short notes about past requests with dates.
- Helps ServiceMate recall previous activities.

A separate `memory_summaries` table stores visit summaries.

Privacy Rules
- Preferences are saved only after employee consent.
- Employees can ask what ServiceMate remembers about them.
- When an employee asks to forget something, it is removed from preferences, summaries, event notes and
    saved conversation checkpoints.
- Audit records store only the employee ID, key, action and time, not the actual preference value.

Testing
Time-dependent functions use a fixed date during testing to ensure consistent results.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from uuid import uuid4

DEFAULT_MEMORY_DB = Path("servicemate_memory.db")

# key -> label used everywhere the preference is rendered as text.
PREFERENCE_KEYS: dict[str, str] = {
    "preferred_floor": "Preferred floor",
    "preferred_room": "Preferred room",
    "usual_group_size": "Usual group size",
    "equipment_needs": "Equipment needs",
    "preferred_start_time": "Preferred start time",
    "usual_duration": "Usual meeting length",
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_preferences (
    employee_id TEXT NOT NULL,
    pref_key    TEXT NOT NULL,
    pref_value  TEXT NOT NULL,
    created_on  TEXT NOT NULL,
    updated_on  TEXT NOT NULL,
    PRIMARY KEY (employee_id, pref_key)
);
CREATE TABLE IF NOT EXISTS memory_events (
    event_id    TEXT PRIMARY KEY,
    employee_id TEXT NOT NULL,
    event_date  TEXT NOT NULL,
    kind        TEXT NOT NULL,
    text        TEXT NOT NULL,
    tags        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_memory_events_emp
    ON memory_events (employee_id, event_date);
CREATE TABLE IF NOT EXISTS memory_summaries (
    employee_id     TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    session_date    TEXT NOT NULL,
    summary         TEXT NOT NULL,
    PRIMARY KEY (employee_id, conversation_id)
);
CREATE TABLE IF NOT EXISTS memory_audit (
    employee_id TEXT NOT NULL,
    pref_key    TEXT NOT NULL,
    action      TEXT NOT NULL,
    on_date     TEXT NOT NULL
);
"""


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------
"""A preference the assistant has *asked* to save. Not stored yet."""
@dataclass(frozen=True)
class PendingPreference:
    employee_id: str
    key: str
    value: str
    question: str

    def as_dict(self) -> dict:
        return {
            "employee_id": self.employee_id,
            "key": self.key,
            "value": self.value,
            "question": self.question,
        }


@dataclass(frozen=True)
class MemoryEvent:
    event_id: str
    employee_id: str
    event_date: str
    kind: str
    text: str
    tags: tuple[str, ...] = field(default_factory=tuple)

    def render(self) -> str:
        return f"[{self.event_date}] {self.text}"

"""Where a forgotten value was found and removed."""
@dataclass
class ForgetReport:
    employee_id: str
    key: str
    preference_rows_deleted: int = 0
    summaries_scrubbed: int = 0
    events_scrubbed: int = 0
    checkpoint_rows_scrubbed: int = 0

    def as_dict(self) -> dict:
        return self.__dict__.copy()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def label_for(key: str) -> str:
    if key not in PREFERENCE_KEYS:
        raise ValueError(f"'{key}' is not a permitted preference key.")
    return PREFERENCE_KEYS[key]


def render_preference(key: str, value: str) -> str:
    """The single text form used for preferences in context and summaries."""
    return f"{label_for(key)}: {value}"

"""These regular expressions find saved preference values in text.
- Always match values written with labels.
- Match values without labels only when they are unique enough to avoid accidental deletion.
- For example, floor preferences can match phrases like "floor 3", "floor is now 3" and "3rd floor".
- Short numbers like "3" are not matched alone because they could remove unrelated information.
"""
def mention_patterns(key: str, value: str) -> list[re.Pattern]:
    v = re.escape(value.strip())
    patterns = [rf"{re.escape(label_for(key))}\s*:\s*{v}\b"]
    if len(value.strip()) >= 3 and not value.strip().isdigit():
        patterns.append(rf"\b{v}\b")
    if key == "preferred_floor":
        # "floor 3", "floor is now 3", "3rd floor"
        patterns += [rf"\bfloor\b[^.\n\d]{{0,15}}\b{v}\b", rf"\b{v}(?:st|nd|rd|th)?\s+floor\b"]
    return [re.compile(p, re.IGNORECASE) for p in patterns]


def scrub_text(text: str, patterns: list[re.Pattern]) -> tuple[str, int]:
    hits = 0
    for pattern in patterns:
        text, n = pattern.subn("[forgotten]", text)
        hits += n
    return text, hits

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {
    "a", "an", "the", "for", "to", "of", "on", "in", "at", "and", "or", "i",
    "me", "my", "we", "our", "is", "it", "can", "you", "please", "book",
    "room", "same", "as", "with", "like", "last", "time", "need", "want",
}

def tokenize(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]

# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
"""SQLite-backed long-term memory. Safe to open in a fresh process."""
class LongTermMemory:
    def __init__(self, db_path: str | Path = DEFAULT_MEMORY_DB):
        self.db_path = str(db_path)
        self.conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ----- consent ---------------------------------------------------------
    """Build the consent question. Writes nothing."""
    @staticmethod
    def propose_preference(employee_id: str, key: str, value: str) -> PendingPreference:
        label = label_for(key)
        question = (
            f"Would you like me to remember '{label}: {value}' for your future "
            "visits? You can ask me to change or forget it at any time. (yes/no)"
        )
        return PendingPreference(employee_id, key, value.strip(), question)

    def answer_consent(self, pending: PendingPreference, approved: bool, today: date,
                       checkpoint_db: str | Path | None = None) -> bool:
        """Store the preference only when the employee said yes."""
        if not approved:
            self._audit(pending.employee_id, pending.key, "consent_declined", today)
            return False
        self.set_preference(pending.employee_id, pending.key, pending.value, today, checkpoint_db)
        return True

    # ----- preferences -----------------------------------------------------
    """This function saves a new preference or updates an existing one. 
        It runs only after the employee gives consent.When a preference is updated, 
        the old value is also removed from summaries, events and checkpoints (if provided).
        This prevents ServiceMate from retrieving outdated information later.
    """
    def set_preference(self, employee_id: str, key: str, value: str, today: date,
                       checkpoint_db: str | Path | None = None) -> None:
        label_for(key)
        old = self.get_preference(employee_id, key)
        existed = old is not None
        if existed and old != value.strip():
            self._scrub_copies(employee_id, key, old, ForgetReport(employee_id, key), checkpoint_db)
        self.conn.execute(
            """
            INSERT INTO memory_preferences (employee_id, pref_key, pref_value, created_on, updated_on)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (employee_id, pref_key)
            DO UPDATE SET pref_value = excluded.pref_value, updated_on = excluded.updated_on
            """,
            (employee_id, key, value.strip(), today.isoformat(), today.isoformat()),
        )
        self.conn.commit()
        self._audit(employee_id, key, "updated" if existed else "saved", today)

    def get_preference(self, employee_id: str, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT pref_value FROM memory_preferences WHERE employee_id = ? AND pref_key = ?",
            (employee_id, key),
        ).fetchone()
        return row["pref_value"] if row else None

    def get_preferences(self, employee_id: str) -> dict[str, str]:
        rows = self.conn.execute(
            "SELECT pref_key, pref_value FROM memory_preferences WHERE employee_id = ? ORDER BY pref_key",
            (employee_id,),
        ).fetchall()
        return {r["pref_key"]: r["pref_value"] for r in rows}

    # ----- events ----------------------------------------------------------

    def add_event(self, employee_id: str, event_date: date, kind: str, text: str,
                  tags: list[str] | tuple[str, ...] = ()) -> MemoryEvent:
        event = MemoryEvent(
            event_id=f"EV-{uuid4().hex[:10]}",
            employee_id=employee_id,
            event_date=event_date.isoformat(),
            kind=kind,
            text=text.strip(),
            tags=tuple(t.lower() for t in tags),
        )
        self.conn.execute(
            "INSERT INTO memory_events VALUES (?, ?, ?, ?, ?, ?)",
            (event.event_id, employee_id, event.event_date, kind, event.text, ",".join(event.tags)),
        )
        self.conn.commit()
        return event

    def get_events(self, employee_id: str) -> list[MemoryEvent]:
        rows = self.conn.execute(
            "SELECT * FROM memory_events WHERE employee_id = ? ORDER BY event_date, rowid",
            (employee_id,),
        ).fetchall()
        return [
            MemoryEvent(r["event_id"], r["employee_id"], r["event_date"], r["kind"], r["text"],
                        tuple(t for t in r["tags"].split(",") if t))
            for r in rows
        ]

    # ----- summaries -------------------------------------------------------

    def save_summary(self, employee_id: str, conversation_id: str, session_date: date, summary: str) -> None:
        self.conn.execute(
            """
            INSERT INTO memory_summaries VALUES (?, ?, ?, ?)
            ON CONFLICT (employee_id, conversation_id) DO UPDATE SET summary = excluded.summary
            """,
            (employee_id, conversation_id, session_date.isoformat(), summary),
        )
        self.conn.commit()

    def get_summaries(self, employee_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT conversation_id, session_date, summary FROM memory_summaries "
            "WHERE employee_id = ? ORDER BY session_date",
            (employee_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ----- forget ----------------------------------------------------------

    def forget_preference(self, employee_id: str, key: str, today: date,
                          checkpoint_db: str | Path | None = None) -> ForgetReport:
        """Delete a preference and scrub saved copies of its value.
        Removes it from: the preferences table, visit summaries, event text and
        (when ``checkpoint_db`` is given) every LangGraph checkpoint and pending
        write that belongs to this employee.
        """
        report = ForgetReport(employee_id, key)
        value = self.get_preference(employee_id, key)
        if value is None:
            return report
        cur = self.conn.execute(
            "DELETE FROM memory_preferences WHERE employee_id = ? AND pref_key = ?",
            (employee_id, key),
        )
        report.preference_rows_deleted = cur.rowcount
        self.conn.commit()
        self._scrub_copies(employee_id, key, value, report, checkpoint_db)
        self._audit(employee_id, key, "forgotten", today)
        return report

    def _scrub_copies(self, employee_id: str, key: str, value: str, report: ForgetReport,
                      checkpoint_db: str | Path | None) -> None:
        """Remove copies of ``value`` from summaries, events and checkpoints."""
        patterns = mention_patterns(key, value)
        for row in self.conn.execute(
            "SELECT conversation_id, summary FROM memory_summaries WHERE employee_id = ?",
            (employee_id,),
        ).fetchall():
            new, hits = scrub_text(row["summary"], patterns)
            if hits:
                self.conn.execute(
                    "UPDATE memory_summaries SET summary = ? WHERE employee_id = ? AND conversation_id = ?",
                    (new, employee_id, row["conversation_id"]),
                )
                report.summaries_scrubbed += 1

        # Events are booking history, not preferences, so only *labelled* or
        # floor-style mentions are scrubbed there (never a room name in a
        # booking record).
        labelled = [patterns[0]] + ([p for p in patterns[1:] if "floor" in p.pattern] if key == "preferred_floor" else [])
        for row in self.conn.execute(
            "SELECT event_id, text FROM memory_events WHERE employee_id = ?", (employee_id,)
        ).fetchall():
            new, hits = scrub_text(row["text"], labelled)
            if hits:
                self.conn.execute("UPDATE memory_events SET text = ? WHERE event_id = ?", (new, row["event_id"]))
                report.events_scrubbed += 1
        self.conn.commit()

        if checkpoint_db is not None:
            from servicemate.memory.checkpoints import scrub_employee_checkpoints

            report.checkpoint_rows_scrubbed = scrub_employee_checkpoints(
                checkpoint_db, employee_id, key, value
            )

    def forget_everything(self, employee_id: str, today: date,
                          checkpoint_db: str | Path | None = None) -> list[ForgetReport]:
        reports = [self.forget_preference(employee_id, k, today, checkpoint_db)
                   for k in list(self.get_preferences(employee_id))]
        self.conn.execute("DELETE FROM memory_events WHERE employee_id = ?", (employee_id,))
        self.conn.execute("DELETE FROM memory_summaries WHERE employee_id = ?", (employee_id,))
        self.conn.commit()
        self._audit(employee_id, "*", "forget_everything", today)
        return reports

    # ----- retrieval (A04) -------------------------------------------------

    def retrieve(self, employee_id: str, query: str, today: date, k: int = 3,
                 strategy: str = "relevance") -> list[MemoryEvent]:
        """Pick up to ``k`` past events for this employee.

        * ``recency``   - newest first, ignores the request text.
        * ``relevance`` - keyword overlap (BM25-style IDF weighting over this
          employee's own events) plus a small recency bonus as tie-breaker.
          Events that share no word (numbers alone do not count) are not returned.
        """
        events = [e for e in self.get_events(employee_id) if e.event_date <= today.isoformat()]
        if strategy == "recency":
            return sorted(events, key=lambda e: e.event_date, reverse=True)[:k]
        if strategy != "relevance":
            raise ValueError(f"Unknown strategy {strategy!r}")

        q = set(tokenize(query))
        if not q or not events:
            return []
        docs = [set(tokenize(e.text)) | set(e.tags) for e in events]
        n = len(docs)
        idf = {t: math.log(1 + n / (1 + sum(t in d for d in docs))) for t in q}

        scored = []
        for event, doc in zip(events, docs):
            overlap = q & doc
            # Shared digits alone ("10", "00") are not evidence of relevance.
            if not any(not t.isdigit() for t in overlap):
                continue
            age = (today - date.fromisoformat(event.event_date)).days
            score = sum(idf[t] for t in overlap) + 0.5 / (1 + max(age, 0))
            scored.append((score, event.event_date, event))
        scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
        return [s[2] for s in scored[:k]]

    # ----- context for the prompt -----------------------------------------

    def build_context(self, employee_id: str, query: str, today: date, k: int = 3,
                      strategy: str = "relevance") -> str:
        """The memory block placed in the prompt for a new visit."""
        lines = ["Known preferences (saved with consent):"]
        prefs = self.get_preferences(employee_id)
        lines += [f"- {render_preference(k_, v)}" for k_, v in prefs.items()] or ["- none"]
        lines.append("Relevant past events:")
        events = self.retrieve(employee_id, query, today, k=k, strategy=strategy)
        lines += [f"- {e.render()}" for e in events] or ["- none"]
        return "\n".join(lines)

    def describe_memory(self, employee_id: str) -> str:
        """Truthful answer to 'What do you remember about me?'."""
        prefs = self.get_preferences(employee_id)
        events = self.get_events(employee_id)
        if not prefs and not events:
            return "I don't have anything saved about you."
        parts = []
        if prefs:
            parts.append("Saved preferences: " + "; ".join(render_preference(k, v) for k, v in prefs.items()) + ".")
        if events:
            parts.append(f"I also keep {len(events)} note(s) about past requests, most recently: "
                         f"{events[-1].render()}.")
        parts.append("Say 'forget my <preference>' or 'forget everything' to remove them.")
        return " ".join(parts)

    # ----- internal --------------------------------------------------------

    def _audit(self, employee_id: str, key: str, action: str, today: date) -> None:
        # No values here on purpose (privacy rule).
        self.conn.execute(
            "INSERT INTO memory_audit VALUES (?, ?, ?, ?)",
            (employee_id, key, action, today.isoformat()),
        )
        self.conn.commit()

    def raw_dump(self) -> str:
        """Every stored string, for 'is the value really gone?' checks."""
        out = []
        for table in ("memory_preferences", "memory_events", "memory_summaries", "memory_audit"):
            for row in self.conn.execute(f"SELECT * FROM {table}").fetchall():
                out.append(" | ".join(str(v) for v in tuple(row)))
        return "\n".join(out)
