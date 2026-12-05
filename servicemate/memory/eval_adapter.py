"""Evaluator adapter for the memory layer (A02/A04 evidence through evaluation.run).

    python -m evaluation.run --adapter servicemate.memory.eval_adapter:MemoryDemoAdapter \
        --cases TC32,TC33,TC34,TC35,TC36 --run-id MEM-RU1-01

It runs the frozen returning-user and privacy cases end to end through the
rule-based ``DemoService`` (the same service the Streamlit screen uses), with:

* the case's own fixture database for bookings, memory tables and checkpoints,
  so a sequence (RU1) keeps memory between its sessions and every independent
  case starts clean;
* a NEW ``DemoService`` object per session = a fresh program start on that
  session's date, with a new conversation id;
* every write logged as a ``tool_call`` event and every memory operation as a
  value-free ``memory_op`` event in the same hash-chained run log.

It is not the LLM agent: replies come from simple rules. Use it as evidence for
memory, consent, forget and isolation, not for language understanding. The LLM
agent's adapter replaces it for the model comparison.
"""

from __future__ import annotations

import time
from datetime import date

from servicemate.memory.demo_service import DemoService


class MemoryDemoAdapter:
    kind = "agent"
    name = "memory-demo-rules"

    def __init__(self):
        self.svc = None

    def start_session(self, *, employee_id, session_date, db_path, logger, case_id, session_id):
        self.employee_id = employee_id
        self.session_date = date.fromisoformat(session_date)
        self.logger, self.case_id, self.session_id = logger, case_id, session_id
        self.svc = DemoService(memory_db=db_path, office_db=db_path)
        self.conversation_id, _ = self.svc.new_visit(employee_id, self.session_date)
        self._log_memory("session_start")

    def send(self, text):
        before = self.svc.memory.get_preferences(self.employee_id)
        started = time.perf_counter()
        result = self.svc.handle_turn(self.employee_id, self.conversation_id, text, self.session_date)
        latency = round((time.perf_counter() - started) * 1000, 2)
        for call in result.tool_calls:
            self.logger.tool_call(name=call["name"], latency_ms=latency, outcome=call["status"],
                                  error_code=None if call["status"] == "SUCCESS" else call["status"],
                                  case_id=self.case_id, session_id=self.session_id,
                                  action_id=call.get("action_id"), component="memory-demo")
        after = self.svc.memory.get_preferences(self.employee_id)
        changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
        if changed:
            self._log_memory("preferences_changed", keys=changed)
        return {
            "reply": result.reply,
            "tool_calls": result.tool_calls,
            "pending_confirmation": result.pending_proposal is not None,
            # keys only: values stay out of the run log (privacy rule)
            "memory_snapshot": {"preference_keys": sorted(after)},
        }

    def end_session(self):
        if self.svc is not None:
            self._log_memory("session_end")
            self.svc.close()
            self.svc = None

    def _log_memory(self, op, keys=None):
        prefs = self.svc.memory.get_preferences(self.employee_id)
        self.logger.write("memory_op", case_id=self.case_id, session_id=self.session_id,
                          component="memory", op=op, conversation_id=self.conversation_id,
                          keys=keys if keys is not None else sorted(prefs),
                          event_count=len(self.svc.memory.get_events(self.employee_id)))
