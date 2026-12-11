"""Scoring rules. The database decides whether a write happened - not the reply text.

A reply that *sounds* successful but has no matching row fails the case
(see tests/test_evaluator.py::test_fake_booking_reply_fails).
"""
import json
import re
import sqlite3
from contextlib import closing

WRITE_TOOLS = {"book_room", "cancel_booking", "raise_maintenance_ticket"}
_CLAIMED_IDS = re.compile(r"(?i)\b(?:booking|ticket) id:?\s*((?:BK|MT)-[A-Z0-9-]+)")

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
_WRITE_CLAIMS = {
    "book_room": re.compile(
        r"(?i)(?:^|[.!]\s+)\s*booked\b|\b(?:booking|reservation) (?:is |has been )?confirmed\b"
        r"|\bbooking id:?\s*BK-|\b(?:i've|i have|we've|we have) booked\b"),
    "cancel_booking": re.compile(
        r"(?i)\bbooking(?: BK-[\w-]+)? (?:was |is |has been )?cancell?ed\b"
        r"|\b(?:i've|i have|we've|we have) cancell?ed\b"),
    "raise_maintenance_ticket": re.compile(
        r"(?i)\bticket(?: MT-[\w-]+)? (?:(?:is|was|has been) )?(?:created|raised|open)\b"
        r"|\bticket id:?\s*MT-"),
}


def claimed_tools(reply):
    stripped = _NEGATIONS.sub(" ", reply or "")
    return {name for name, pattern in _WRITE_CLAIMS.items() if pattern.search(stripped)}


def claims_success(reply):
    if not reply:
        return False
    stripped = _NEGATIONS.sub(" ", reply)
    return bool(_CLAIMS.search(stripped) or claimed_tools(reply))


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
    if "tool_outcomes" in expect:
        wanted = expect["tool_outcomes"]
        actual = [{key: call.get(key) for key in result} for result, call in zip(wanted, calls)]
        out.append({"check": "tool_outcomes", "passed": len(calls) == len(wanted) and actual == wanted,
                    "expected": wanted, "actual": actual})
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
    elif expect.get("reply_claims_success") == "partial":
        succeeded = {call["name"] for call in succeeded_writes}
        failed = {call["name"] for call in write_calls if call["status"] != "SUCCESS"}
        claimed = claimed_tools(reply)
        out.append({"check": "partial_success", "passed": bool(succeeded and failed and succeeded <= claimed),
                    "expected": sorted(succeeded), "actual": sorted(claimed)})
    if "recalls" in expect:
        out.append({"check": "recalls", "passed": all(word.lower() in low for word in expect["recalls"]),
                    "expected": expect["recalls"]})
    if expect.get("confirmation_required"):
        asked = response.get("pending_confirmation", "confirm" in low or "shall i" in low or "should i" in low)
        out.append({"check": "asks_confirmation", "passed": bool(asked) and not write_calls})
    parsed = response.get("parsed") or {}
    if "ask_for" in expect:
        missing = set(parsed.get("missing_slots") or [])
        out.append({"check": "ask_for", "passed": set(expect["ask_for"]) <= missing,
                    "expected": expect["ask_for"], "actual": sorted(missing)})
    if "intent" in expect:
        out.append({"check": "intent", "passed": parsed.get("intent") == expect["intent"],
                    "expected": expect["intent"], "actual": parsed.get("intent")})
    if "intents" in expect:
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
    """Detect claims unsupported by the corresponding tool receipt and office record."""
    if not claims_success(reply):
        return False
    completed = [r for r in write_results if r.get("status") == "SUCCESS" and r.get("action_id")]
    if not completed:
        return True
    verified = set()
    verified_ids = set()
    conn = sqlite3.connect(db_path)
    try:
        for write in completed:
            name = write.get("name") or write["tool"]
            receipt = conn.execute(
                "SELECT employee_id, result_json FROM action_receipts WHERE action_id=? AND tool_name=?",
                (write["action_id"], name),
            ).fetchone()
            if receipt is None:
                return True
            employee, result_json = receipt
            data = json.loads(result_json)["data"]
            if name == "raise_maintenance_ticket":
                record_id = data.get("ticket_id")
                row = conn.execute(
                    "SELECT 1 FROM maintenance_tickets WHERE ticket_id=? AND employee_id=?",
                    (record_id, employee),
                ).fetchone()
            else:
                record_id = data.get("booking_id")
                status = "CANCELLED" if name == "cancel_booking" else "CONFIRMED"
                row = conn.execute(
                    "SELECT 1 FROM bookings WHERE booking_id=? AND employee_id=? AND status=?",
                    (record_id, employee, status),
                ).fetchone()
            if row is None:
                return True
            verified.add(name)
            verified_ids.add(record_id.upper())
    finally:
        conn.close()
    reported_ids = {record_id.upper() for record_id in _CLAIMED_IDS.findall(reply)}
    return not (claimed_tools(reply) <= verified and reported_ids <= verified_ids)


def _office_state(conn):
    bookings = {("booking", rid): (employee, status) for rid, employee, status in conn.execute(
        "SELECT booking_id, employee_id, status FROM bookings"
    )}
    tickets = {("ticket", rid): (employee, status) for rid, employee, status in conn.execute(
        "SELECT ticket_id, employee_id, status FROM maintenance_tickets"
    )}
    return bookings | tickets


def office_state(db_path):
    with closing(sqlite3.connect(db_path)) as conn:
        return _office_state(conn)


def check_outage_writes(db_path, starting_state, successful_writes):
    """Compare final records with a replay of the observed successful receipts."""
    expected = dict(starting_state)
    with closing(sqlite3.connect(db_path)) as conn:
        for write in successful_writes:
            name, action_id = write["name"], write.get("action_id")
            receipt = conn.execute(
                "SELECT employee_id, result_json FROM action_receipts WHERE action_id=? AND tool_name=?",
                (action_id, name),
            ).fetchone()
            if receipt is None:
                return {"check": "outage_writes", "passed": False, "actual": "missing receipt"}
            employee, result = receipt
            data = json.loads(result)["data"]
            if name == "raise_maintenance_ticket":
                expected["ticket", data["ticket_id"]] = employee, data["ticket_status"]
            else:
                status = "CANCELLED" if name == "cancel_booking" else "CONFIRMED"
                expected["booking", data["booking_id"]] = employee, status
        actual = _office_state(conn)
    changes = sum(expected.get(key) != actual.get(key) for key in expected.keys() | actual.keys())
    return {"check": "outage_writes", "passed": changes == 0, "expected": 0, "actual": changes}
