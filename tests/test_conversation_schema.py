from datetime import date

import pytest
from pydantic import ValidationError

from servicemate.agent.extract import extract_turn, parse_reply
from servicemate.event_log import EventLogger, read_log
from servicemate.llm.local_model import LocalModel
from servicemate.llm.mock import MockModel


def test_preserves_compound_intent_and_missing_fields():
    turn, error = extract_turn(
        LocalModel(), "Book a room for 8 people, and also the projector in Kaveri is broken.",
        date(2026, 12, 14),
    )
    assert error is None
    assert [item.intent for item in turn.requests] == ["book_room", "raise_maintenance_ticket"]
    assert turn.requests[0].missing_slots() == ["booking_date", "start_time"]
    assert turn.requests[1].room_name == "Kaveri"


@pytest.mark.parametrize("fields", [
    '"capacity":"8"', '"booking_date":"2026-02-31"', '"start_time":"15:92"', '"approved":true',
])
def test_rejects_invalid_values_and_authority(fields):
    with pytest.raises(ValidationError):
        parse_reply('{"requests":[{"intent":"book_room",' + fields + "}]}")


def test_repair_stops_after_one_attempt(tmp_path):
    log = EventLogger(tmp_path / "parse.jsonl")
    model = MockModel(["{", '{"requests":[]}', '{"requests":[{"intent":"policy"}]}'])
    turn, error = extract_turn(model, "Book a room.", date(2026, 12, 14), logger=log)
    assert (turn, error) == (None, "invalid_schema")
    assert len(model.replies) == 1
    events = list(read_log(log.path))
    assert [e["outcome"] for e in events if e["event"] == "model_validation"] == [
        "invalid_json", "invalid_schema",
    ]


def test_context_budget_rejects_long_input_before_calling_provider():
    mock = MockModel(['{"requests":[{"intent":"policy"}]}'])
    turn, error = extract_turn(mock, "room " * 2400, date(2026, 12, 14), prompt_version="v2")
    assert (turn, error) == (None, "context_budget")
    assert len(mock.replies) == 1
