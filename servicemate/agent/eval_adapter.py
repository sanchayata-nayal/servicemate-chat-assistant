"""Run frozen cases through the same conversation service as the UI."""
from datetime import date
import os

from servicemate.agent.tool_runner import FaultPolicy
from servicemate.config import model_config
from servicemate.service import ConversationService


class AgentAdapter:
    kind = "agent"
    name = "servicemate-conversation"

    def __init__(self):
        self.settings = {
            "provider": os.getenv("SERVICEMATE_PROVIDER", "mock"),
            "mode": os.getenv("SERVICEMATE_MODE", "fixed"),
            "prompt_version": os.getenv("SERVICEMATE_PROMPT", "v1"),
            "direct_policy": os.getenv("SERVICEMATE_DIRECT_POLICY", "true").lower() in {"true", "1", "yes"},
            "reasoning": os.getenv("SERVICEMATE_REASONING") or None,
            "max_output_tokens": int(os.getenv("SERVICEMATE_MAX_OUTPUT_TOKENS", "1200")),
        }
        self.model = model_config(self.settings["provider"]).model_id
        self.fault_policy = FaultPolicy(wait=False)
        self.svc = None

    def configure_case(self, case, *, failure_mode, failure_rate, seed, real_sleep):
        targets = frozenset(action["tool"] for action in case["scripted_actions"]) if failure_mode == "scripted" else frozenset()
        self.fault_policy = FaultPolicy(
            mode=failure_mode, rate=failure_rate, seed=seed,
            script=tuple(case.get("failure_script", [])), targets=targets, wait=real_sleep,
        )

    def start_session(self, *, employee_id, session_date, db_path, logger, case_id, session_id):
        self.svc = ConversationService(
            db_path, db_path, model_id=self.model, logger=logger, case_id=case_id, session_id=session_id,
            fault_policy=self.fault_policy, **self.settings,
        )
        self.employee = employee_id
        self.today = date.fromisoformat(session_date)
        self.conversation, _ = self.svc.new_visit(self.employee, self.today)

    def send(self, text):
        before = self.svc.memory.get_preferences(self.employee)
        turn = self.svc.handle_turn(self.employee, self.conversation, text, self.today)
        after = self.svc.memory.get_preferences(self.employee)
        return {
            "reply": turn.reply, "parsed": turn.parsed, "tool_calls": turn.tool_calls,
            "pending_confirmation": turn.pending_proposal is not None,
            "pending_memory_consent": turn.pending_memory_consent,
            "memory_before": before, "memory_after": after,
        }

    def end_session(self):
        if self.svc is not None:
            self.svc.close()
            self.svc = None
