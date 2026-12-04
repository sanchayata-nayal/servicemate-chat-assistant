"""A03 – Short-Term Memory Strategies and Context Budget

ServiceMate uses two methods to manage recent conversation history:

1. RecentWindow(n)
- Keeps only the last `n` messages.

2. StructuredPlusRecent(n)
- Stores important booking details separately, such as room, date, time, group size, 
   equipment and pending action ID.
- Also keeps the last `n` messages.

Message Trimming

When the conversation exceeds the context limit, ServiceMate uses two methods:

- `trim_oldest_first` – removes the oldest messages first.
- `trim_preserve_active` – removes messages without booking details first and tries to
    keep important active-booking information.

Token Counting

ServiceMate uses `count_tokens` to estimate token usage. When running offline,
it estimates around 4 characters per token.

For accurate results, `set_token_counter()` can be connected to the model's own token 
counter, such as Gemini's `models.count_tokens`.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable

Message = dict  # {"role": "user"|"assistant", "content": str}

_counter: Callable[[str], int] = lambda text: max(1, math.ceil(len(text) / 4))


def set_token_counter(fn: Callable[[str], int]) -> None:
    global _counter
    _counter = fn


def count_tokens(text: str) -> int:
    return _counter(text) if text else 0


def count_messages(messages: Iterable[Message]) -> int:
    # +4 per message for role markers / separators.
    return sum(count_tokens(m["content"]) + 4 for m in messages)


def render_messages(messages: Iterable[Message]) -> str:
    return "\n".join(f"{m['role']}: {m['content']}" for m in messages)


# ---------------------------------------------------------------------------
# Context budget (Task 4e)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ContextBudget:
    """How the prompt is shared. Totals are tokens per model call."""

    total: int = 2400
    system_prompt: int = 700
    reply_reserve: int = 400
    long_term_memory: int = 250
    active_state: int = 150
    tool_results: int = 300

    @property
    def history(self) -> int:
        return (self.total - self.system_prompt - self.reply_reserve - self.long_term_memory
                - self.active_state - self.tool_results)

    def as_dict(self) -> dict:
        return {"total": self.total, "system_prompt": self.system_prompt,
                "reply_reserve": self.reply_reserve, "long_term_memory": self.long_term_memory,
                "active_state": self.active_state, "tool_results": self.tool_results,
                "history": self.history}


# ---------------------------------------------------------------------------
# Active request state kept outside the LLM
# ---------------------------------------------------------------------------

ACTIVE_FIELDS = ("intent", "room_name", "booking_date", "start_time", "duration_hours",
                 "capacity", "equipment", "floor", "action_id", "status")


@dataclass
class ActiveRequest:
    """The structured state of the request in progress (Task 4a)."""

    values: dict = field(default_factory=dict)

    def update(self, changes: dict | None) -> None:
        for k, v in (changes or {}).items():
            if k not in ACTIVE_FIELDS:
                raise KeyError(f"Unknown active-request field {k!r}")
            if v is None:
                self.values.pop(k, None)
            else:
                self.values[k] = v

    def render(self) -> str:
        if not self.values:
            return "Active request: none"
        body = "; ".join(f"{k}={self.values[k]}" for k in ACTIVE_FIELDS if k in self.values)
        return f"Active request: {body}"

    def detail_terms(self) -> list[str]:
        """Strings whose presence in a message marks it as carrying active detail."""
        terms = []
        for k, v in self.values.items():
            if k in {"intent", "status"}:
                continue
            for item in (v if isinstance(v, (list, tuple)) else [v]):
                s = str(item).strip()
                if s:
                    terms.append(s)
        return terms


# ---------------------------------------------------------------------------
# Trimming policies
# ---------------------------------------------------------------------------

def trim_oldest_first(messages: list[Message], budget: int) -> tuple[list[Message], list[Message]]:
    kept = list(messages)
    dropped: list[Message] = []
    while kept and count_messages(kept) > budget:
        dropped.append(kept.pop(0))
    return kept, dropped


def _mentions(message: Message, terms: list[str]) -> bool:
    text = message["content"].lower()
    return any(re.search(rf"\b{re.escape(t.lower())}\b", text) for t in terms)


def trim_preserve_active(messages: list[Message], budget: int,
                         active: ActiveRequest) -> tuple[list[Message], list[Message]]:
    terms = active.detail_terms()
    kept = list(messages)
    dropped: list[Message] = []
    # The newest message is always kept (it is what we are answering).
    while kept and count_messages(kept) > budget:
        candidates = [i for i, m in enumerate(kept[:-1]) if not _mentions(m, terms)]
        idx = candidates[0] if candidates else 0
        dropped.append(kept.pop(idx))
    return kept, dropped


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------

@dataclass
class ContextResult:
    strategy: str
    text: str
    tokens: int
    kept_messages: int
    dropped_messages: list[Message]


class RecentWindow:
    """Last ``window`` messages; optional trimming to a token budget."""

    name = "recent_window"

    def __init__(self, window: int = 6, trim: str = "oldest_first"):
        self.window = window
        self.trim = trim

    def build(self, history: list[Message], active: ActiveRequest, budget: int) -> ContextResult:
        recent = history[-self.window:]
        out_of_window = history[:-self.window] if len(history) > self.window else []
        if self.trim == "preserve_active":
            kept, dropped = trim_preserve_active(recent, budget, active)
        else:
            kept, dropped = trim_oldest_first(recent, budget)
        text = render_messages(kept)
        return ContextResult(f"{self.name}({self.window},{self.trim})", text, count_tokens(text),
                             len(kept), out_of_window + dropped)


class StructuredPlusRecent:
    """Structured active-request block + last ``window`` messages."""

    name = "structured_plus_recent"

    def __init__(self, window: int = 4, trim: str = "preserve_active"):
        self.window = window
        self.trim = trim

    def build(self, history: list[Message], active: ActiveRequest, budget: int) -> ContextResult:
        state_text = active.render()
        remaining = max(0, budget - count_tokens(state_text))
        recent = history[-self.window:]
        out_of_window = history[:-self.window] if len(history) > self.window else []
        if self.trim == "preserve_active":
            kept, dropped = trim_preserve_active(recent, remaining, active)
        else:
            kept, dropped = trim_oldest_first(recent, remaining)
        text = state_text + "\n" + render_messages(kept)
        return ContextResult(f"{self.name}({self.window},{self.trim})", text, count_tokens(text),
                             len(kept), out_of_window + dropped)


def facts_present(context_text: str, facts: dict[str, list[str]]) -> dict[str, bool]:
    """For each named fact, is any of its surface forms present in the context?"""
    low = context_text.lower()
    return {name: any(form.lower() in low for form in forms) for name, forms in facts.items()}
