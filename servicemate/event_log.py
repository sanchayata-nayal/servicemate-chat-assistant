"""Structured, append-only event log for every LLM call and tool call (N06).

One JSON object per line (JSONL) under logs/. Every number in the report
must be traceable to a line in this file, so each event carries:

    seq, ts, run_id, case_id, session_id, event, component, name,
    settings, latency_ms, input_tokens, output_tokens, outcome, error_code, data

Integrity: each line stores prev_hash = sha256(previous raw line). Editing,
deleting or reordering any line breaks the chain, and verify_log() reports
the first broken line. This is how we show the final log is unedited.

Privacy: API keys/tokens, e-mail addresses, phone numbers and memory /
preference values are redacted before anything is written.

Usage (shared by Mimi's agent, Vamsi's tools and the evaluator):

    log = EventLogger("logs/run.jsonl", run_id="R001")
    log.llm_call(name="gemini-...", settings={"temperature": 0}, latency_ms=812,
                 input_tokens=950, output_tokens=120, outcome="ok", case_id="TC01")
    log.tool_call(name="book_room", latency_ms=14, outcome="SUCCESS", case_id="TC01")
"""
import hashlib
import json
import os
import re
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

LOG_SCHEMA_VERSION = 1
GENESIS_HASH = "0" * 64

# Field names whose *values* are personal and must never reach the log.
PRIVATE_FIELDS = {
    "preference_value", "memory_value", "fact_value", "value_text",
    "full_name", "email", "phone", "address",
    "api_key", "gemini_api_key", "cloudflare_api_token", "authorization",
}
SECRET_ENV_HINTS = ("KEY", "TOKEN", "SECRET", "PASSWORD")

_PATTERNS = [
    (re.compile(r"AIza[0-9A-Za-z_\-]{20,}"), "[REDACTED_KEY]"),
    (re.compile(r"\bAQ\.[0-9A-Za-z_\-\.]{10,}"), "[REDACTED_KEY]"),
    (re.compile(r"(?i)bearer\s+[0-9A-Za-z_\-\.=]{10,}"), "Bearer [REDACTED_KEY]"),
    (re.compile(r"\bsk-[0-9A-Za-z_\-]{16,}"), "[REDACTED_KEY]"),
    (re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}"), "[REDACTED_EMAIL]"),
    (re.compile(r"(?<!\d)(?:\+91[\s\-]?)?[6-9]\d{9}(?!\d)"), "[REDACTED_PHONE]"),
]


def _secret_env_values():
    values = []
    for name, value in os.environ.items():
        if value and len(value) >= 8 and any(h in name.upper() for h in SECRET_ENV_HINTS):
            values.append(value)
    return values


def redact_text(text, extra_secrets=()):
    if not isinstance(text, str):
        return text
    for secret in list(extra_secrets) + _secret_env_values():
        if secret and secret in text:
            text = text.replace(secret, "[REDACTED_KEY]")
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact(obj, extra_secrets=()):
    """Return a copy of obj that is safe to write to the log."""
    if isinstance(obj, dict):
        clean = {}
        for k, v in obj.items():
            if str(k).lower() in PRIVATE_FIELDS:
                clean[k] = "[REDACTED]"
            else:
                clean[k] = redact(v, extra_secrets)
        return clean
    if isinstance(obj, (list, tuple)):
        return [redact(v, extra_secrets) for v in obj]
    if isinstance(obj, str):
        return redact_text(obj, extra_secrets)
    return obj


def _sha(line):
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


class EventLogger:
    """Append-only JSONL recorder. Safe to share between components in one process."""

    def __init__(self, path, run_id=None, extra_secrets=()):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id or datetime.now(timezone.utc).strftime("R%Y%m%dT%H%M%S") + "-" + uuid4().hex[:6]
        self.extra_secrets = tuple(s for s in extra_secrets if s)
        self._lock = threading.Lock()
        self._seq, self._prev = self._resume_chain()

    def _resume_chain(self):
        if not self.path.exists() or self.path.stat().st_size == 0:
            return 0, GENESIS_HASH
        last = None
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    last = line.rstrip("\n")
        if last is None:
            return 0, GENESIS_HASH
        return json.loads(last)["seq"], _sha(last)

    def write(self, event, **fields):
        record = {
            "v": LOG_SCHEMA_VERSION,
            "seq": None,
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "run_id": fields.pop("run_id", None) or self.run_id,
            "event": event,
        }
        record.update(redact(fields, self.extra_secrets))
        with self._lock:
            self._seq += 1
            record["seq"] = self._seq
            record["prev_hash"] = self._prev
            line = json.dumps(record, ensure_ascii=False, sort_keys=False, default=str)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
            self._prev = _sha(line)
        return record

    # ---- convenience wrappers -------------------------------------------
    def llm_call(self, *, name, settings=None, latency_ms=None, input_tokens=None,
                 output_tokens=None, outcome="ok", error_code=None, case_id=None,
                 session_id=None, component="agent", purpose=None, data=None):
        total = None
        if input_tokens is not None and output_tokens is not None:
            total = input_tokens + output_tokens
        return self.write("llm_call", case_id=case_id, session_id=session_id, component=component,
                          name=name, purpose=purpose, settings=settings or {}, latency_ms=latency_ms,
                          input_tokens=input_tokens, output_tokens=output_tokens, total_tokens=total,
                          outcome=outcome, error_code=error_code, data=data or {})

    def tool_call(self, *, name, latency_ms=None, outcome, error_code=None, case_id=None,
                  session_id=None, component="tools", attempt=None, injected=None,
                  action_id=None, data=None):
        return self.write("tool_call", case_id=case_id, session_id=session_id, component=component,
                          name=name, latency_ms=latency_ms, outcome=outcome, error_code=error_code,
                          attempt=attempt, injected=injected, action_id=action_id, data=data or {})

    @contextmanager
    def timed_llm_call(self, *, name, settings=None, case_id=None, session_id=None, purpose=None):
        """with log.timed_llm_call(name=model) as rec: rec.update(input_tokens=..., output_tokens=...)"""
        rec = {"outcome": "ok", "error_code": None, "input_tokens": None, "output_tokens": None}
        start = time.perf_counter()
        try:
            yield rec
        except Exception as exc:
            rec["outcome"], rec["error_code"] = "error", type(exc).__name__
            raise
        finally:
            self.llm_call(name=name, settings=settings, case_id=case_id, session_id=session_id,
                          purpose=purpose, latency_ms=round((time.perf_counter() - start) * 1000, 2),
                          input_tokens=rec["input_tokens"], output_tokens=rec["output_tokens"],
                          outcome=rec["outcome"], error_code=rec["error_code"])

    def reliability_trace(self, trace, *, case_id=None, session_id=None):
        """Copy Vamsi's ReliabilityController.state.trace into the shared log."""
        for t in trace:
            self.write("tool_attempt", case_id=case_id, session_id=session_id, component="reliability",
                       name=t.get("tool_name"), outcome=t.get("status"), attempt=t.get("attempt"),
                       injected=t.get("injected"), action_id=t.get("action_id"),
                       data={"reliability_event": t.get("event"),
                             "consecutive_failures": t.get("consecutive_failures"),
                             "delay_seconds": t.get("delay_seconds"),
                             "workflow_id": t.get("workflow_id")})


def read_log(path):
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def verify_log(path):
    """Return (ok, message). Detects edited, removed or reordered lines."""
    prev = GENESIS_HASH
    expected_seq = 1
    with open(path, encoding="utf-8") as fh:
        for n, raw in enumerate(fh, start=1):
            line = raw.rstrip("\n")
            if not line.strip():
                continue
            rec = json.loads(line)
            if rec.get("prev_hash") != prev or rec.get("seq") != expected_seq:
                return False, f"chain broken at line {n} (seq {rec.get('seq')})"
            prev = _sha(line)
            expected_seq += 1
    return True, f"OK - {expected_seq - 1} events, chain intact"


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "verify":
        print("usage: python -m servicemate.event_log verify logs/<file>.jsonl")
        sys.exit(2)
    ok, msg = verify_log(sys.argv[2])
    print(msg)
    sys.exit(0 if ok else 1)
