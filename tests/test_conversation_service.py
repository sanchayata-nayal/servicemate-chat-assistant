from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from evaluation.clock import frozen_clock
from servicemate.agent.tool_runner import FaultPolicy
from servicemate.database.connection import connect
from servicemate.event_log import EventLogger, read_log
from servicemate.schemas.actions import BookingInput, SessionContext
from servicemate.service import ConversationService
from servicemate.tools.booking import book_room
from servicemate.tools.confirmation import record_confirmed_action

TODAY = date(2026, 12, 14)
BOOKING = "Find me a room for 8 people with VC on 15 Dec 3-5 pm and book the smallest one."


def bookings(db):
    with connect(db) as conn:
        return conn.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]


def test_booking_waits_resumes_and_writes_exactly_once(tmp_path):
    memory, office = tmp_path / "checkpoint.db", tmp_path / "office.db"
    svc = ConversationService(memory, office)
    with frozen_clock(TODAY.isoformat()):
        conversation, _ = svc.new_visit("EMP101", TODAY)
        first = svc.handle_turn("EMP101", conversation, BOOKING, TODAY)
        assert first.pending_proposal["room_name"] == "Kaveri", first.reply
        assert bookings(office) == 200
        svc.close()

        svc = ConversationService(memory, office)
        assert svc.pending_proposal("EMP101", conversation)["action_id"] == first.pending_proposal["action_id"]
        assert svc.pending_proposal("EMP102", conversation) is None
        done = svc.handle_turn("EMP101", conversation, "Yes.", TODAY)
        assert done.booking_id in done.reply
        assert done.tool_calls[0]["action_id"] == first.pending_proposal["action_id"]
        assert bookings(office) == 201
        with connect(office) as db:
            assert db.execute("SELECT attendees FROM bookings WHERE booking_id = ?", (done.booking_id,)).fetchone()[0] == 8
        duplicate = svc.handle_turn("EMP101", conversation, "Yes.", TODAY)
        assert duplicate.tool_calls == []
        assert bookings(office) == 201
        svc.close()


def test_revised_proposal_requires_a_new_yes_and_no_writes_nothing(tmp_path):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db")
    with frozen_clock(TODAY.isoformat()):
        conversation, _ = svc.new_visit("EMP101", TODAY)
        original = svc.handle_turn("EMP101", conversation, BOOKING, TODAY)
        revised = svc.handle_turn("EMP101", conversation, "Make it at 16:00.", TODAY)
        assert revised.pending_proposal["start_time"] == "16:00"
        assert revised.pending_proposal["action_id"] != original.pending_proposal["action_id"]
        assert bookings(svc.office_db) == 200
        decline = svc.handle_turn("EMP101", conversation, "No.", TODAY)
        assert decline.pending_proposal is None
        assert bookings(svc.office_db) == 200
        svc.close()


@pytest.mark.parametrize("mode,expects_another", [("fixed", False), ("react", True)])
def test_post_approval_conflict_only_adapts_with_new_confirmation(tmp_path, mode, expects_another):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db", mode=mode)
    with frozen_clock(TODAY.isoformat()):
        conversation, _ = svc.new_visit("EMP101", TODAY)
        first = svc.handle_turn(
            "EMP101", conversation,
            "Book Kaveri on 15 Dec at 15:00 for 1 hour for 6 people with VC. Another room is fine.", TODAY,
        )
        item = first.pending_proposal
        payload = {k: item[k] for k in BookingInput.model_fields if k != "action_id"}
        other = BookingInput(**payload, action_id=uuid4())
        session = SessionContext(employee_id="EMP102")
        record_confirmed_action(other, session, svc.office_db)
        assert book_room(other, session, svc.office_db).status.value == "SUCCESS"
        result = svc.handle_turn("EMP101", conversation, "yes", TODAY)
        assert (result.pending_proposal is not None) == expects_another, result.reply
        assert bookings(svc.office_db) == 201
        if expects_another:
            assert result.pending_proposal["action_id"] != item["action_id"]
            assert result.pending_proposal["room_name"] != "Kaveri"
            result = svc.handle_turn("EMP101", conversation, "yes", TODAY)
            assert result.booking_id
            assert bookings(svc.office_db) == 202
        svc.close()


def test_integrated_lost_reply_reconciles_and_stores_one_event(tmp_path):
    logger = EventLogger(Path(tmp_path / "events.jsonl"))
    policy = FaultPolicy(lose_booking_reply=True)
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db", logger=logger, fault_policy=policy)
    with frozen_clock(TODAY.isoformat()):
        conversation, _ = svc.new_visit("EMP101", TODAY)
        assert svc.handle_turn("EMP101", conversation, BOOKING, TODAY).pending_proposal
        result = svc.handle_turn("EMP101", conversation, "yes", TODAY)
        assert result.booking_id and bookings(svc.office_db) == 201
        assert len(svc.memory.get_events("EMP101")) == 1
        assert any(e["event"] == "write_recovery" and e["data"]["event"] == "RESPONSE_LOST_AFTER_COMMIT"
                   for e in read_log(logger.path))
        svc.close()
