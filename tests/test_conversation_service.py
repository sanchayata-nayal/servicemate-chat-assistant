from datetime import date
from pathlib import Path
from uuid import uuid4

import pytest
from evaluation.clock import frozen_clock
from servicemate.agent.tool_runner import FaultPolicy
from servicemate.database.connection import connect
from servicemate.event_log import EventLogger, read_log
from servicemate.office_policy import next_booking_day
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


def test_streamlit_uses_integrated_service_and_cancel_opens_proposal(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    home = Path(__file__).resolve().parents[1]
    office = tmp_path / "app-office.db"
    monkeypatch.setenv("SERVICEMATE_DB", str(office))
    monkeypatch.setenv("SERVICEMATE_MEMORY_DB", str(tmp_path / "app-memory.db"))
    monkeypatch.setenv("SERVICEMATE_PROVIDER", "mock")
    monkeypatch.setenv("SERVICEMATE_SAMPLE_REPLIES", "false")
    monkeypatch.chdir(home)
    with frozen_clock(TODAY.isoformat()):
        ui = AppTest.from_file(str(home / "app.py"), default_timeout=30).run()
        assert not ui.exception
        ui.date_input[0].set_value(TODAY)
        ui.toggle(key="animate_replies").set_value(False)
        ui.button(key="new_chat").click().run()
        ui.chat_input[0].set_value(BOOKING).run()
        assert not ui.exception
        assert bookings(office) == 200
        next(item for item in ui.button if "Yes" in item.label).click().run()
        assert not ui.exception
        assert bookings(office) == 201
        with connect(office) as conn:
            booking_id = conn.execute("SELECT booking_id FROM bookings WHERE length(booking_id) > 10").fetchone()[0]
        ui.button(key=f"cancel_{booking_id}").click().run()
        assert not ui.exception
        assert ui.session_state["desk_tabs"] == "Assistant"
        with connect(office) as conn:
            assert conn.execute("SELECT status FROM bookings WHERE booking_id=?", (booking_id,)).fetchone()[0] == "CONFIRMED"
        next(item for item in ui.button if "Yes" in item.label).click().run()
        assert not ui.exception
        with connect(office) as conn:
            assert conn.execute("SELECT status FROM bookings WHERE booking_id=?", (booking_id,)).fetchone()[0] == "CANCELLED"


def test_streamlit_quick_requests_work_from_a_fresh_visit(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    home = Path(__file__).resolve().parents[1]
    office = tmp_path / "quick-office.db"
    monkeypatch.setenv("SERVICEMATE_DB", str(office))
    monkeypatch.setenv("SERVICEMATE_MEMORY_DB", str(tmp_path / "quick-memory.db"))
    monkeypatch.setenv("SERVICEMATE_PROVIDER", "mock")
    monkeypatch.setenv("SERVICEMATE_SAMPLE_REPLIES", "false")
    monkeypatch.chdir(home)

    free_date = next_booking_day(max(date.today(), date(2026, 12, 28)))
    ui = AppTest.from_file(str(home / "app.py"), default_timeout=30).run()
    assert not ui.exception
    assert ui.chat_input and not ui.chat_message
    ui.toggle(key="animate_replies").set_value(False).run()

    for kind in ("availability", "booking"):
        ui.button(key=f"quick_{kind}").click().run()
        next(widget for widget in ui.date_input if widget.label == "Date").set_value(free_date)
        next(button for button in ui.button if button.label == "Send request").click().run()
        assert not ui.exception
        assert bookings(office) == 200
        if kind == "availability":
            assert "Available for" in ui.chat_message[-1].markdown[0].value

    assert ui.button(key="confirm_action")
    ui.button(key="confirm_action").click().run()
    assert not ui.exception
    assert bookings(office) == 201
