from contextlib import closing
from datetime import date, time
from pathlib import Path
from uuid import uuid4

import pytest
from evaluation.clock import frozen_clock
from servicemate.agent.tool_runner import FaultPolicy
from servicemate.database.connection import connect
from servicemate.desk_access import employee_for_identity
from servicemate.desk_records import own_bookings
from servicemate.event_log import EventLogger, read_log
from servicemate.memory.checkpoints import checkpoint_text_dump, list_conversations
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


def test_action_specific_approval_cannot_authorize_a_different_change(tmp_path):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db", provider="mock")
    try:
        with frozen_clock(TODAY.isoformat()):
            thread, _ = svc.new_visit("EMP101", TODAY)
            proposal = svc.handle_turn("EMP101", thread, BOOKING, TODAY).pending_proposal
            for answer in ("Yes, cancel it.", "Yes, remember that."):
                turn = svc.handle_turn("EMP101", thread, answer, TODAY)
                assert turn.pending_proposal == proposal
                assert not turn.tool_calls
                assert bookings(svc.office_db) == 200
            assert svc.handle_turn("EMP101", thread, "Yes.", TODAY).booking_id
            assert bookings(svc.office_db) == 201
    finally:
        svc.close()


@pytest.mark.parametrize(("wording", "expected_date", "expected_start", "expected_end"), [
    ("Book the smallest room for eight with VC on 15 December 2026 from 15:00 to 17:00 IST.",
     "2026-12-15", "15:00", "17:00"),
    ("Book Kaveri for 8 people on 15 December 2027 at 15:00 for 2 hours.",
     "2027-12-15", "15:00", "17:00"),
    ("Book Kaveri for 8 people on 2027-12-15 from 15:00-17:00 IST.",
     "2027-12-15", "15:00", "17:00"),
    (BOOKING, "2026-12-15", "15:00", "17:00"),
])
def test_offline_booking_commits_the_requested_slot(tmp_path, wording, expected_date, expected_start, expected_end):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db", provider="mock")
    try:
        with frozen_clock(TODAY.isoformat()):
            thread, _ = svc.new_visit("EMP101", TODAY)
            proposal = svc.handle_turn("EMP101", thread, wording, TODAY).pending_proposal
            assert proposal is not None
            done = svc.handle_turn("EMP101", thread, "Yes.", TODAY)
            assert done.booking_id
        with closing(connect(svc.office_db)) as conn:
            slot = conn.execute("SELECT booking_date, start_time, end_time FROM bookings WHERE booking_id=?",
                                (done.booking_id,)).fetchone()
        assert tuple(slot) == (expected_date, expected_start, expected_end)
    finally:
        svc.close()


def test_repeated_maintenance_report_reuses_only_the_employees_unresolved_ticket(tmp_path):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db", provider="mock")
    issue = "The VC camera is broken in Kaveri. Please raise a maintenance ticket."

    def report(employee, text):
        thread, _ = svc.new_visit(employee, TODAY)
        proposal = svc.handle_turn(employee, thread, text, TODAY).pending_proposal
        assert proposal is not None
        return svc.handle_turn(employee, thread, "Yes.", TODAY), proposal["action_id"]

    try:
        with frozen_clock(TODAY.isoformat()), closing(connect(svc.office_db)) as conn:
            first, first_action = report("EMP101", issue)
            duplicate, duplicate_action = report("EMP101", issue.upper().replace(" ", "  "))
            assert first_action != duplicate_action
            assert "already have" in duplicate.reply
            ticket = first.reply.split("Ticket ID: ")[1].rstrip(".")
            assert ticket in duplicate.reply
            assert conn.execute("SELECT COUNT(*) FROM maintenance_tickets").fetchone()[0] == 4
            other, _ = report("EMP102", issue)
            assert ticket not in other.reply
            with conn:
                conn.execute("UPDATE maintenance_tickets SET status='RESOLVED' WHERE ticket_id=?", (ticket,))
            reopened, _ = report("EMP101", issue)
            assert ticket not in reopened.reply
            assert conn.execute("SELECT COUNT(*) FROM maintenance_tickets").fetchone()[0] == 6
    finally:
        svc.close()


@pytest.mark.parametrize(("statement", "value"), [("My team is 47.", "47"), ("My team is six.", "6")])
def test_forgetting_team_size_scrubs_original_statement_after_restart(tmp_path, statement, value):
    memory, office = tmp_path / "memory.db", tmp_path / "office.db"
    svc = ConversationService(memory, office, provider="mock")
    try:
        thread, _ = svc.new_visit("EMP101", TODAY)
        assert svc.handle_turn("EMP101", thread, statement, TODAY).pending_memory_consent
        svc.handle_turn("EMP101", thread, "Yes, remember that.", TODAY)
        assert svc.memory.get_preference("EMP101", "usual_group_size") == value
        assert statement in checkpoint_text_dump(memory, "EMP101")
        svc.handle_turn("EMP101", thread, "Forget my team size.", TODAY)
    finally:
        svc.close()

    restarted = ConversationService(memory, office, provider="mock")
    try:
        assert restarted.memory.get_preference("EMP101", "usual_group_size") is None
        assert statement not in checkpoint_text_dump(memory, "EMP101")
        assert all(statement not in message["content"] for message in restarted.transcript("EMP101", thread))
        assert f"Usual group size: {value}" not in checkpoint_text_dump(memory, "EMP101")
    finally:
        restarted.close()


def test_forgetting_preferred_room_preserves_pending_booking_for_that_room(tmp_path):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db", provider="mock")
    try:
        with frozen_clock(TODAY.isoformat()):
            preferences, _ = svc.new_visit("EMP101", TODAY)
            booking, _ = svc.new_visit("EMP101", TODAY)
            svc.handle_turn("EMP101", preferences, "I prefer Kaveri.", TODAY)
            svc.handle_turn("EMP101", preferences, "Yes.", TODAY)
            original = svc.handle_turn("EMP101", booking, BOOKING, TODAY).pending_proposal
            assert original["room_name"] == "Kaveri"
            svc.handle_turn("EMP101", preferences, "Forget my preferred room.", TODAY)
            assert "I prefer Kaveri" not in checkpoint_text_dump(svc.memory_db, "EMP101")
            assert not svc.memory.get_preferences("EMP101")
            assert svc.pending_proposal("EMP101", booking) == original
            assert svc.handle_turn("EMP101", booking, "Yes.", TODAY).booking_id
    finally:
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


def test_saved_booking_recall_ranks_employee_notes_after_restart(tmp_path):
    memory, office = tmp_path / "memory.db", tmp_path / "office.db"
    svc = ConversationService(memory, office, provider="mock")
    try:
        svc.memory.add_event("EMP101", TODAY, "booking", "Design review in Kaveri")
        svc.memory.add_event("EMP101", date(2026, 12, 21), "booking", "Vendor meeting in Hampi")
        svc.memory.add_event("EMP101", date(2026, 12, 27), "maintenance", "Design review projector in Kabini")
        svc.memory.add_event("EMP101", date(2026, 12, 30), "booking", "Design review in Krishna")
        svc.memory.add_event("EMP102", date(2026, 12, 21), "booking", "Design review in Narmada")
    finally:
        svc.close()

    logger = EventLogger(tmp_path / "recall.jsonl")
    svc = ConversationService(memory, office, provider="mock", logger=logger)
    try:
        later = date(2026, 12, 28)
        question = "What room did I use for my design review?"
        thread, _ = svc.new_visit("EMP101", later)
        answer = svc.handle_turn("EMP101", thread, question, later)
        assert answer.reply == "From your saved booking history: Design review in Kaveri"
        assert not answer.pending_proposal and not answer.tool_calls
        unmatched = svc.handle_turn("EMP101", thread, "What room did I use for my budget review?", later)
        assert "don’t have a saved booking that matches" in unmatched.reply

        other_thread, _ = svc.new_visit("EMP102", later)
        other = svc.handle_turn("EMP102", other_thread, question, later)
        assert other.reply == "From your saved booking history: Design review in Narmada"
        assert bookings(office) == 200
        assert not any(event["event"] == "llm_call" for event in read_log(logger.path))
    finally:
        svc.close()


def test_recall_of_confirmed_booking_leaves_new_approval_open(tmp_path):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db", provider="mock")
    try:
        with frozen_clock(TODAY.isoformat()):
            thread, _ = svc.new_visit("EMP101", TODAY)
            assert svc.handle_turn("EMP101", thread, BOOKING, TODAY).pending_proposal
            assert svc.handle_turn("EMP101", thread, "Yes.", TODAY).booking_id
            pending = svc.handle_turn(
                "EMP101", thread, "Book Hampi on 18 Dec at 10:00 for an hour for 8 people.", TODAY,
            ).pending_proposal
            assert pending
            recalled = svc.handle_turn("EMP101", thread, "When did I book Kaveri?", TODAY)
            assert "Booked Kaveri on 2026-12-15" in recalled.reply
            assert recalled.pending_proposal["action_id"] == pending["action_id"]
            assert not recalled.tool_calls and bookings(svc.office_db) == 201
            assert svc.handle_turn("EMP101", thread, "Yes.", TODAY).booking_id
            assert bookings(svc.office_db) == 202
    finally:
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
        assert not ui.chat_input
        ui.button(key="demo_sso").click().run()
        ui.button(key="sign_in_EMP101").click().run()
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
        ui.session_state["desk_tabs"] = "Bookings & tickets"
        ui.run()
        ui.button(key=f"cancel_{booking_id}").click().run()
        assert not ui.exception
        assert ui.session_state["desk_tabs"] == "Assistant"
        with connect(office) as conn:
            assert conn.execute("SELECT status FROM bookings WHERE booking_id=?", (booking_id,)).fetchone()[0] == "CONFIRMED"
        next(item for item in ui.button if "Yes" in item.label).click().run()
        assert not ui.exception
        with connect(office) as conn:
            assert conn.execute("SELECT status FROM bookings WHERE booking_id=?", (booking_id,)).fetchone()[0] == "CANCELLED"
        cancelled = own_bookings(office, "EMP101", "Cancelled", TODAY, time(), "")
        assert booking_id in {row["booking_id"] for row in cancelled}
        assert booking_id not in {row["booking_id"] for row in own_bookings(
            office, "EMP102", "Cancelled", TODAY, time(), "",
        )}


def test_streamlit_guided_booking_waits_for_room_selection_and_approval(tmp_path, monkeypatch):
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
    ui.button(key="demo_sso").click().run()
    ui.button(key="sign_in_EMP101").click().run()
    assert ui.chat_input and not ui.chat_message
    ui.toggle(key="animate_replies").set_value(False).run()

    ui.button(key="quick_booking").click().run()
    next(widget for widget in ui.date_input if widget.label == "What day do you need the room?").set_value(free_date)
    for _ in range(4):
        next(button for button in ui.button if button.label == "Continue").click().run()
        assert not ui.exception
        assert bookings(office) == 200
        assert not ui.chat_message

    next(button for button in ui.button if button.label == "Find rooms").click().run()
    assert not ui.exception and bookings(office) == 200
    options = [button for button in ui.button if (button.key or "").startswith("choose_room_")]
    assert len(options) > 1
    options[0].click().run()
    assert bookings(office) == 200

    assert ui.button(key="confirm_action")
    assert not any((button.key or "").startswith("choose_room_") for button in ui.button)
    ui.button(key="confirm_action").click().run()
    assert not ui.exception
    assert bookings(office) == 201
    assert "BK-" not in ui.chat_message[-1].markdown[0].value


def test_guided_booking_rejects_an_old_room_search_and_brings_one_match_to_review(tmp_path):
    svc = ConversationService(tmp_path / "memory.db", tmp_path / "office.db")
    with frozen_clock(TODAY.isoformat()):
        conversation, _ = svc.new_visit("EMP101", TODAY)
        slot = {"booking_date": "2026-12-29", "start_time": "10:00", "duration_hours": 1, "capacity": 4}
        svc.handle_turn("EMP101", conversation, "Find rooms", TODAY, guided_action={"kind": "find_rooms", "slot": slot})
        search = svc.room_search("EMP101", conversation)
        assert len(search["rooms"]) > 1
        assert svc.room_search("EMP102", conversation) is None
        outdated = {"kind": "select_room", "room_name": search["rooms"][0]["room_name"], "search_id": "old"}
        assert svc.handle_turn("EMP101", conversation, "Choose room", TODAY, guided_action=outdated).pending_proposal is None
        slot["capacity"] = 20
        result = svc.handle_turn("EMP101", conversation, "Find rooms for 20", TODAY,
                                 guided_action={"kind": "find_rooms", "slot": slot})
        assert result.pending_proposal["room_name"] == "Hampi"
        assert bookings(svc.office_db) == 200
    svc.close()


def test_streamlit_tool_activity_shows_recovery_and_cutoff_only_in_demo(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    home = Path(__file__).resolve().parents[1]
    office = tmp_path / "demo-office.db"
    monkeypatch.setenv("SERVICEMATE_DB", str(office))
    monkeypatch.setenv("SERVICEMATE_MEMORY_DB", str(tmp_path / "demo-memory.db"))
    monkeypatch.setenv("SERVICEMATE_PROVIDER", "mock")
    monkeypatch.setenv("SERVICEMATE_SAMPLE_REPLIES", "false")
    monkeypatch.chdir(home)

    def activity_text():
        return "\n".join(element.value for element in ui.markdown)

    def set_mode(mode):
        ui.radio(key="office_failure_mode").set_value(mode).run()

    with frozen_clock(TODAY.isoformat()):
        ui = AppTest.from_file(str(home / "app.py"), default_timeout=30).run()
        ui.button(key="demo_sso").click().run()
        ui.button(key="sign_in_EMP101").click().run()
        ui.date_input[0].set_value(TODAY)
        ui.toggle(key="animate_replies").set_value(False)
        assert ui.radio(key="office_failure_mode").value == "Fails once, then recovers"
        ui.chat_input[0].set_value(BOOKING).run()
        assert not ui.exception
        assert "Simulated failure" in activity_text()
        assert "Attempt 1 · Temporary failure" in activity_text()
        assert "Retrying after 150 ms" in activity_text()
        assert "Attempt 2 · Succeeded" in activity_text()
        assert bookings(office) == 200
        ui.button(key="confirm_action").click().run()
        assert bookings(office) == 201
        assert "Attempt 2 · Succeeded" in activity_text()
        assert activity_text().count("Simulated failure") == 1
        assert not any("V04 demo" in item.value for item in ui.info)

        set_mode("Normal")
        assert "Simulated failure" not in activity_text()
        set_mode("Down (3 failures)")
        ui.button(key="new_chat").click().run()
        ui.chat_input[0].set_value(BOOKING).run()
        assert not ui.exception
        for attempt in range(1, 4):
            assert f"Attempt {attempt} · Temporary failure" in activity_text()
        assert "Retrying after 300 ms" in activity_text()
        assert "Retries stopped after 3 failures · Circuit opened" in activity_text()
        assert "Succeeded" not in activity_text()
        assert not any(button.key == "confirm_action" for button in ui.button)
        assert bookings(office) == 201


def test_streamlit_history_and_new_chat_are_scoped_to_the_signed_in_profile(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    home = Path(__file__).resolve().parents[1]
    memory = tmp_path / "history-memory.db"
    monkeypatch.setenv("SERVICEMATE_DB", str(tmp_path / "history-office.db"))
    monkeypatch.setenv("SERVICEMATE_MEMORY_DB", str(memory))
    monkeypatch.setenv("SERVICEMATE_PROVIDER", "mock")
    monkeypatch.setenv("SERVICEMATE_SAMPLE_REPLIES", "false")
    monkeypatch.chdir(home)

    ui = AppTest.from_file(str(home / "app.py"), default_timeout=30).run()
    ui.button(key="demo_sso").click().run()
    ui.button(key="sign_in_EMP101").click().run()
    ui.toggle(key="animate_replies").set_value(False)
    ui.chat_input[0].set_value("When does the facilities desk close?").run()
    conversation = ui.session_state["conversation_id"]
    assert ui.chat_message
    ui.button(key="new_chat").click().run()
    assert not ui.chat_message
    assert "conversation_id" not in ui.session_state

    ui.text_input(key="history_query").set_value("facilities desk").run()
    ui.button(key=f"resume_{conversation}").click().run()
    assert ui.session_state["conversation_id"] == conversation
    assert ui.chat_message

    ui.button(key="sign_out").click().run()
    assert not ui.chat_input
    ui.button(key="demo_sso").click().run()
    ui.button(key="sign_in_EMP102").click().run()
    ui.text_input(key="history_query").set_value("facilities desk").run()
    assert not any(button.key == f"resume_{conversation}" for button in ui.button)
    assert not any(button.key == f"history_delete_{conversation}" for button in ui.button)
    assert any("No conversations match" in message.value for message in ui.caption)

    ui.button(key="sign_out").click().run()
    ui.button(key="demo_sso").click().run()
    ui.button(key="sign_in_EMP101").click().run()
    ui.button(key=f"resume_{conversation}").click().run()
    ui.button(key=f"history_delete_{conversation}").click().run()
    ui.button(key="keep_history_chat").click().run()
    assert ui.session_state["conversation_id"] == conversation
    assert conversation in list_conversations(memory, "EMP101")

    ui.button(key=f"history_delete_{conversation}").click().run()
    ui.button(key="confirm_delete_chat").click().run()
    assert "conversation_id" not in ui.session_state
    assert conversation not in list_conversations(memory, "EMP101")
    assert not ui.chat_message
    assert not ui.exception


def test_sso_requires_an_active_profile_for_the_exact_unexpired_identity():
    employees = {"EMP101": {"status": "ACTIVE"}, "EMP102": {"status": "INACTIVE"}}
    accounts = {"https://issuer.example|user-1": "EMP101", "https://issuer.example|user-2": "EMP102"}
    trusted = {"iss": "https://issuer.example", "sub": "user-1", "exp": 200}
    assert employee_for_identity(trusted, accounts, employees, now=100) == "EMP101"
    assert employee_for_identity(trusted, accounts, employees, now=200) is None
    assert employee_for_identity({**trusted, "iss": "https://other.example"}, accounts, employees, now=100) is None
    assert employee_for_identity({**trusted, "sub": "user-2"}, accounts, employees, now=100) is None


def test_configured_sso_replaces_the_demo_entry_points(tmp_path):
    from streamlit.testing.v1 import AppTest

    home = Path(__file__).resolve().parents[1]
    ui = AppTest.from_file(str(home / "app.py"), default_timeout=30)
    ui.secrets["auth"] = {
        "redirect_uri": "http://localhost:8501/oauth2callback",
        "cookie_secret": "placeholder", "client_id": "placeholder", "client_secret": "placeholder",
        "server_metadata_url": "https://issuer.example/.well-known/openid-configuration",
    }
    ui.run()
    assert not ui.exception and not ui.chat_input
    assert [button.label for button in ui.button] == ["Continue with company SSO"]
