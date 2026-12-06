from datetime import date

from evaluation.clock import frozen_clock
from servicemate.database.connection import connect
from servicemate.service import ConversationService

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
