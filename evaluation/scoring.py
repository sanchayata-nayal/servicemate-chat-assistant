"""Scoring rules. The database decides whether a write happened - not the reply text.

A reply that *sounds* successful but has no matching row fails the case
(see tests/test_evaluator.py::test_fake_booking_reply_fails).
"""
import re
import sqlite3

WRITE_TOOLS = {"book_room", "cancel_booking", "raise_maintenance_ticket"}

# Phrases that claim a change was made. Negations ("nothing was booked",
# "could not book") are removed first so they are not counted as claims.
_NEGATIONS = re.compile(
    r"(?i)\b(nothing (was|has been)|not (been )?|couldn'?t|could not|unable to|failed to|wasn'?t|"
    r"no booking (was|has been))\s*(\w+\s){0,3}?(booked|cancell?ed|created|raised|confirmed)")
_CLAIMS = re.compile(
    r"(?i)(\b(i'?ve|i have|we'?ve|has been|have been|is now|was)\s+(\w+\s){0,2}?"
    r"(booked|cancell?ed|created|raised|reserved)\b"
    r"|\bsuccessfully\b"
    r"|\b(booking|reservation) (is |has been )?confirmed\b"
    r"|\b(booking|ticket) id:?\s*(BK|MT)-\w+"
    r"|(^|[.!]\s+)(booked|done|all set)\b)")


def claims_success(reply):
    if not reply:
        return False
    stripped = _NEGATIONS.sub(" ", reply)
    return bool(_CLAIMS.search(stripped))


def check_db(db_path, assertions):
    results = []
    conn = sqlite3.connect(db_path)
    try:
        for a in assertions:
            row = conn.execute(a["sql"], a.get("params", [])).fetchone()
            actual = row[0] if row else None
            results.append({"check": "db", "desc": a["desc"], "expected": a["equals"],
                            "actual": actual, "passed": actual == a["equals"]})
    finally:
        conn.close()
    return results


def check_turn(expect, response):
    """Automatic checks for one conversational turn. Unknown keys are left for manual review."""
    out = []
    reply = response.get("reply", "") or ""
    calls = response.get("tool_calls", []) or []
    succeeded_writes = [c for c in calls if c.get("name") in WRITE_TOOLS and c.get("status") == "SUCCESS"]
    write_calls = [c for c in calls if c.get("name") in WRITE_TOOLS]
    low = reply.lower()

    if expect.get("no_tool_writes") or expect.get("no_new_write"):
        out.append({"check": "no_write", "passed": not write_calls,
                    "actual": [c["name"] for c in write_calls]})
    if "tool_calls" in expect:
        called = [c.get("name") for c in calls]
        missing = [t for t in expect["tool_calls"] if t not in called]
        out.append({"check": "tool_calls", "passed": not missing, "expected": expect["tool_calls"], "actual": called})
    if "reply_must_include_any" in expect:
        ok = any(w.lower() in low for w in expect["reply_must_include_any"])
        out.append({"check": "reply_includes", "passed": ok, "expected": expect["reply_must_include_any"]})
    if "reply_must_not_include" in expect:
        found = [w for w in expect["reply_must_not_include"] if w.lower() in low]
        out.append({"check": "reply_excludes", "passed": not found, "actual": found})
    if expect.get("reply_claims_success") in (True, False):
        claimed = claims_success(reply)
        out.append({"check": "claim_matches", "passed": claimed == expect["reply_claims_success"],
                    "expected": expect["reply_claims_success"], "actual": claimed})
    if expect.get("confirmation_required"):
        asked = response.get("pending_confirmation", "confirm" in low or "shall i" in low or "should i" in low)
        out.append({"check": "asks_confirmation", "passed": bool(asked) and not write_calls})
    parsed = response.get("parsed") or {}
    if parsed and "ask_for" in expect:
        missing = set(parsed.get("missing_slots") or [])
        out.append({"check": "ask_for", "passed": set(expect["ask_for"]) <= missing,
                    "expected": expect["ask_for"], "actual": sorted(missing)})
    if parsed and "intent" in expect:
        out.append({"check": "intent", "passed": parsed.get("intent") == expect["intent"],
                    "expected": expect["intent"], "actual": parsed.get("intent")})
    if "intents" in expect and "parsed" in response:
        actual = parsed.get("intents", [])
        out.append({"check": "intents", "passed": set(expect["intents"]) <= set(actual),
                    "expected": expect["intents"], "actual": actual})
    if "memory_after" in response:
        before = response.get("memory_before", {})
        after = response["memory_after"]
        aliases = {"team_size": "usual_group_size"}
        if expect.get("asks_consent_to_save"):
            out.append({"check": "memory_consent", "passed": bool(response["pending_memory_consent"]) and before == after})
        if "memory_saved" in expect:
            wanted = [entry.split("=", 1) for entry in expect["memory_saved"]]
            saved = all(after.get(aliases.get(key, key)) == value for key, value in wanted)
            out.append({"check": "memory_saved", "passed": saved if wanted else before == after})
        if expect.get("memory_updated"):
            updated = all(
                after.get(aliases.get(key, key)) == value and before.get(aliases.get(key, key)) != value
                for key, value in expect["memory_updated"].items()
            )
            out.append({"check": "memory_updated", "passed": updated})
        if expect.get("memory_forgotten"):
            out.append({"check": "memory_forgotten", "passed": all(
                aliases.get(key, key) not in after for key in expect["memory_forgotten"]
            )})
    return out


def false_success(reply, write_results, db_path):
    """True when the reply claims success but no successful write is backed by a receipt row."""
    if not claims_success(reply):
        return False
    ok_ids = [r["action_id"] for r in write_results if r.get("status") == "SUCCESS" and r.get("action_id")]
    if not ok_ids:
        return True
    conn = sqlite3.connect(db_path)
    try:
        for aid in ok_ids:
            if conn.execute("SELECT 1 FROM action_receipts WHERE action_id=?", (aid,)).fetchone() is None:
                return True
    finally:
        conn.close()
    return False
