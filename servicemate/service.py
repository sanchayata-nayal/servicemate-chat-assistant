"""One conversation entry point for CLI, Streamlit and evaluation."""
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from threading import RLock
from uuid import uuid4

from langgraph.types import Command

from servicemate.agent.graph import build_graph
from servicemate.agent.memory_flow import greeting
from servicemate.agent.tool_runner import FaultPolicy
from servicemate.config import model_config
from servicemate.database.connection import DEFAULT_DB_PATH
from servicemate.database.loader import load_csv_dir
from servicemate.llm import build_model
from servicemate.llm.local_model import LocalModel
from servicemate.memory.checkpoints import (
    list_conversations, open_checkpointer, pending_interrupt, scrub_employee_checkpoints,
    thread_config, thread_id_for,
)
from servicemate.memory.long_term import LongTermMemory


@dataclass
class TurnResult:
    reply: str
    pending_proposal: dict | None = None
    booking_id: str | None = None
    tool_calls: list[dict] = field(default_factory=list)
    parsed: dict = field(default_factory=dict)
    pending_memory_consent: bool = False
    tool_activity: list[dict] = field(default_factory=list)


class ConversationService:
    def __init__(self, memory_db="servicemate_memory.db", office_db=None, *, model=None,
                 provider=None, model_id=None, logger=None, case_id=None, session_id=None,
                 direct_policy=True, prompt_version="v1", max_output_tokens=1200,
                 reasoning=None, fault_policy=None, mode="fixed"):
        if mode not in {"fixed", "react"}:
            raise ValueError("Mode must be fixed or react.")
        if model is None:
            config = model_config(provider, model_id)
            model = LocalModel() if config.provider == "mock" else build_model(config)
        self.office_db = Path(office_db or DEFAULT_DB_PATH)
        self.memory_db = Path(memory_db)
        self.memory_db.parent.mkdir(parents=True, exist_ok=True)
        if not self.office_db.exists():
            load_csv_dir(db_path=self.office_db)
        self.memory = LongTermMemory(self.memory_db)
        self.saver = open_checkpointer(self.memory_db)
        self.model = model
        self.logger, self.case_id, self.session_id = logger, case_id, session_id
        self.direct_policy, self.prompt_version = direct_policy, prompt_version
        self.max_output_tokens, self.reasoning = max_output_tokens, reasoning
        self.mode = mode
        self.fault_policy = fault_policy or FaultPolicy()
        self.lock = RLock()
        self.graph = build_graph(self)

    def handle_turn(self, employee_id: str, conversation_id: str, text: str,
                    session_date: date, *, fault_policy=None, guided_action=None) -> TurnResult:
        cfg = thread_config(employee_id, conversation_id)
        with self.lock:
            original = self.fault_policy
            before_prefs = self.memory.get_preferences(employee_id)
            if fault_policy is not None:
                self.fault_policy = fault_policy
            try:
                if pending_interrupt(self.graph, employee_id, conversation_id) is not None:
                    if guided_action:
                        return TurnResult("Please review the pending change first.",
                                          self.pending_proposal(employee_id, conversation_id))
                    inputs = Command(resume={"text": text, "today": session_date.isoformat()})
                else:
                    inputs = {"employee": employee_id, "today": session_date.isoformat(), "text": text,
                              "guided_action": guided_action}
                self.graph.invoke(inputs, cfg)
                state = self.graph.get_state(cfg).values
                reply = state["messages"][-1]
                result = TurnResult(
                    reply["content"], self.pending_proposal(employee_id, conversation_id),
                    state.get("last_booking_id"), state.get("workflow", {}).get("calls", []),
                    state.get("parsed", {}),
                    bool(state.get("pending_memory")),
                    tool_activity=reply.get("tool_activity", []),
                )
                if state.get("erase_checkpoints"):
                    for active in list_conversations(self.memory_db, employee_id):
                        self.saver.delete_thread(thread_id_for(employee_id, active))
                else:
                    for key, value in before_prefs.items():
                        if self.memory.get_preference(employee_id, key) != value:
                            scrub_employee_checkpoints(self.memory_db, employee_id, key, value)
                return result
            finally:
                self.fault_policy = original

    def pending_proposal(self, employee_id, conversation_id):
        pending = pending_interrupt(self.graph, employee_id, conversation_id)
        if not pending:
            return None
        items = pending["proposals"]
        if len(items) == 1:
            return items[0]
        return {"kind": "batch", "action_id": items[0]["action_id"], "proposals": items}

    def transcript(self, employee_id, conversation_id):
        state = self.graph.get_state(thread_config(employee_id, conversation_id)).values
        return state.get("messages", [])

    def room_search(self, employee_id, conversation_id):
        state = self.graph.get_state(thread_config(employee_id, conversation_id)).values
        return state.get("room_search")

    def new_visit(self, employee_id, session_date):
        conversation_id = uuid4().hex
        welcome = greeting(self.memory, employee_id, session_date)
        self.graph.update_state(
            thread_config(employee_id, conversation_id),
            {"employee": employee_id, "today": session_date.isoformat(),
             "messages": [{"role": "assistant", "content": welcome}], "next_node": "end"},
            as_node="execute",
        )
        return conversation_id, welcome

    def close(self):
        self.saver.conn.close()
        self.memory.close()


def handle_turn(service: ConversationService, employee_id, conversation_id, text, session_date):
    """Functional entry point for callers that already own their service instance."""
    return service.handle_turn(employee_id, conversation_id, text, session_date)
