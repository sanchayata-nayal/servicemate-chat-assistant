"""Adapters connect the evaluator to the system under test.

1. ScriptedToolAdapter ("tools") - runs each case's scripted_actions directly
   against Vamsi's tools through the V04 ReliabilityController. No LLM. It
   checks the tool layer, confirmation, duplicate safety, V04 retries and
   database end states, and produces an honest templated reply.

2. Agent adapters - Mimi's conversation service plugs in here so the same
   cases run end to end through the same service as the UI. Any class with
   this shape works (pass it as --adapter package.module:ClassName):

       class MyAgentAdapter:
           kind = "agent"
           name = "langgraph-gemini"
           def start_session(self, *, employee_id, session_date, db_path, logger, case_id, session_id): ...
           def send(self, text) -> dict:
               # {"reply": str,
               #  "tool_calls": [{"name": str, "status": "SUCCESS"|..., "action_id": str|None}],
               #  "pending_confirmation": bool,           # optional
               #  "parsed": {"intent": str, "missing_slots": [...]},   # optional, enables intent/ask_for scoring
               #  "memory_snapshot": {...}}              # optional
           def end_session(self): ...

   The agent must write its own llm_call/tool_call events with the logger it
   receives, so token counts and latency land in the same run log.
"""
import importlib
import time
from uuid import uuid4

from servicemate.schemas.actions import (
    BookingInput, CancellationInput, MaintenanceInput, SessionContext, ToolResult, ToolStatus,
)
from servicemate.tools.availability import check_availability
from servicemate.tools.booking import book_room
from servicemate.tools.cancellation import cancel_booking
from servicemate.tools.confirmation import record_confirmed_action
from servicemate.tools.maintenance import raise_maintenance_ticket
from servicemate.tools.reliability import FailureInjector, ReliabilityController, WorkflowState

INPUT_MODELS = {"book_room": BookingInput, "cancel_booking": CancellationInput,
                "raise_maintenance_ticket": MaintenanceInput}
TOOL_FUNCS = {"book_room": book_room, "cancel_booking": cancel_booking,
              "raise_maintenance_ticket": raise_maintenance_ticket}


def load_adapter(spec, **kwargs):
    if spec in (None, "tools"):
        return ScriptedToolAdapter(**kwargs)
    module_name, _, class_name = spec.partition(":")
    cls = getattr(importlib.import_module(module_name), class_name)
    return cls()


def honest_reply(tool, result):
    """Templated reply used by the scripted adapter. Never claims an unverified write."""
    s, d = result.status, result.data or {}
    if tool == "check_availability":
        if s == ToolStatus.SUCCESS:
            names = [r["room_name"] for r in d.get("rooms", [])]
            return f"Available rooms: {', '.join(names)}." if names else "No suitable rooms are available for that slot."
    elif s == ToolStatus.SUCCESS and tool == "book_room":
        return f"I have booked {d.get('room_name')} on {d.get('booking_date')} {d.get('start_time')}-{d.get('end_time')}. Booking ID {d.get('booking_id')}."
    elif s == ToolStatus.SUCCESS and tool == "cancel_booking":
        return f"Booking {d.get('booking_id')} has been cancelled."
    elif s == ToolStatus.SUCCESS and tool == "raise_maintenance_ticket":
        return f"Maintenance ticket {d.get('ticket_id')} has been created for {d.get('room_name')}."
    if s == ToolStatus.CIRCUIT_OPEN:
        return ("The facilities system failed three times in a row, so I stopped trying. "
                "Nothing was changed. Please try again a little later.")
    if s == ToolStatus.TEMPORARY_FAILURE:
        return "The facilities system is busy right now. Nothing was changed."
    if s == ToolStatus.UNCERTAIN:
        return "I could not verify whether that went through. Please do not resubmit until it is checked."
    return f"I could not do that: {result.message}"


class ScriptedToolAdapter:
    kind = "scripted_tools"
    name = "scripted-tools"

    def __init__(self, failure_mode="scripted", failure_rate=0.20, seed=111, sleep=False):
        self.failure_mode = failure_mode
        self.failure_rate = failure_rate
        self.seed = seed
        self.sleep_fn = time.sleep if sleep else (lambda _s: None)

    def _injector(self, case, case_index):
        if self.failure_mode == "random":
            return FailureInjector(self.failure_rate, seed=self.seed * 1000 + case_index)
        return FailureInjector(scripted_failures=list(case.get("failure_script") or []))

    def run_case(self, case, *, db_path, logger, case_index=0, session_id=None):
        """Execute scripted_actions. Returns a list of per-action records."""
        session = SessionContext(employee_id=case["employee_id"])
        injector = self._injector(case, case_index)
        controller = ReliabilityController(injector=injector, sleep_fn=self.sleep_fn)
        records = []
        requests = []
        for i, act in enumerate(case.get("scripted_actions", [])):
            tool = act["tool"]
            if act.get("new_workflow"):
                logger.reliability_trace(controller.state.trace, case_id=case["case_id"], session_id=session_id)
                controller = ReliabilityController(injector=injector, state=WorkflowState(), sleep_fn=self.sleep_fn)

            request = None
            if tool == "check_availability":
                payload = dict(act["args"])
                op = lambda p=payload: check_availability(p, db_path)
            else:
                if "replay_of" in act:
                    request = requests[act["replay_of"]]
                else:
                    args = dict(act["args"])
                    try:
                        request = INPUT_MODELS[tool].model_validate({**args, "action_id": uuid4()})
                    except Exception:
                        request = {**args, "action_id": str(uuid4())}  # invalid on purpose; tool will reject
                    if act.get("confirm") and not isinstance(request, dict):
                        approver = SessionContext(employee_id=act.get("approve_as", case["employee_id"]))
                        record_confirmed_action(request, approver, db_path)
                    if act.get("tamper") and not isinstance(request, dict):
                        request = INPUT_MODELS[tool].model_validate({**request.model_dump(), **act["tamper"]})
                fn = TOOL_FUNCS[tool]
                op = lambda r=request, f=fn: f(r, session, db_path)

            action_id = None if request is None else str(request["action_id"] if isinstance(request, dict) else request.action_id)
            before = len(controller.state.trace)
            started = time.perf_counter()
            try:
                result = controller.execute(tool, op, action_id=action_id)
            except Exception as exc:  # unexpected crash is a finding, not a pass
                result = ToolResult(status=ToolStatus.UNCERTAIN, message=f"crash: {type(exc).__name__}")
            latency = round((time.perf_counter() - started) * 1000, 2)
            attempts = sum(1 for t in controller.state.trace[before:] if t["event"] == "ATTEMPT")
            injected = sum(1 for t in controller.state.trace[before:] if t["event"] == "ATTEMPT" and t["injected"])
            logger.tool_call(name=tool, latency_ms=latency, outcome=result.status.value,
                             error_code=None if result.status == ToolStatus.SUCCESS else result.status.value,
                             case_id=case["case_id"], session_id=session_id, attempt=attempts,
                             injected=injected, action_id=action_id,
                             data={"step": i, "message": result.message,
                                   "rooms": [r["room_name"] for r in result.data.get("rooms", [])] if tool == "check_availability" else None})
            requests.append(request)
            records.append({"step": i, "tool": tool, "status": result.status.value, "attempts": attempts,
                            "injected": injected, "action_id": action_id, "result": result.model_dump(mode="json"),
                            "reply": honest_reply(tool, result), "latency_ms": latency})
        logger.reliability_trace(controller.state.trace, case_id=case["case_id"], session_id=session_id)
        return records
