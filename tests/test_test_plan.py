"""N05 - the frozen case suite covers every category the brief asks for."""
import json
from collections import Counter
from pathlib import Path

PLAN = Path(__file__).resolve().parents[1] / "evaluation" / "cases" / "test_plan_v1.json"


def load_plan():
    return json.loads(PLAN.read_text(encoding="utf-8"))

REQUIRED = {"missing_details", "multi_ask", "out_of_scope", "multi_step", "rule_refusal",
            "returning_user", "safe_write", "v04_recovery", "privacy"}


def test_at_least_30_unique_cases():
    cases = load_plan()["cases"]
    ids = [c["case_id"] for c in cases]
    assert len(ids) >= 30 and len(ids) == len(set(ids))


def test_all_categories_present():
    assert REQUIRED <= set(Counter(c["category"] for c in load_plan()["cases"]))


def test_write_cases_have_end_state():
    for c in load_plan()["cases"]:
        writes = [a for a in c["scripted_actions"] if a["tool"] != "check_availability"]
        if writes:
            assert c["expected_db"], f"{c['case_id']} changes data but has no expected end state"


def test_returning_user_spans_three_dates():
    seq = [c for c in load_plan()["cases"] if c.get("sequence", {}).get("id") == "RU1"
           and c["category"] == "returning_user"]
    assert len({c["session_date"] for c in seq}) >= 3
    expects = [t["expect"] for c in seq for t in c["turns"]]
    assert any("memory_updated" in e for e in expects)     # changed fact
    assert any("memory_forgotten" in e for e in expects)   # forget request


def test_plan_is_frozen():
    plan = load_plan()
    assert plan["frozen"] is True and plan["fixture"]["seed"] == 111
