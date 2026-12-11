"""Run office operations and keep V04 state serializable across checkpoints."""
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256
from time import perf_counter, sleep
from uuid import uuid4

from servicemate.schemas.actions import ToolStatus
from servicemate.tools.recovery import RecoveryController
from servicemate.tools.reliability import FailureInjector, ReliabilityController, WorkflowState


@dataclass(frozen=True)
class FaultPolicy:
    mode: str = "off"
    rate: float = 0.20
    seed: int | None = None
    script: tuple[bool, ...] = ()
    targets: frozenset[str] = frozenset()
    wait: bool = True
    lose_booking_reply: bool = False
    record_activity: bool = False
    on_event: Callable[[dict], None] | None = None


class ToolRunner:
    def __init__(self, policy, *, previous=None, logger=None, case_id=None, session_id=None):
        self.policy = policy
        previous = previous or {}
        self.workflow = WorkflowState(
            workflow_id=previous.get("workflow_id") or uuid4().hex,
            failure_counts=dict(previous.get("failure_counts", {})),
            open_circuits=set(previous.get("open_circuits", [])),
            attempt_counts=dict(previous.get("attempt_counts", {})),
        )
        self.cursor = previous.get("fault_cursor", 0) if previous.get("fault_mode") == policy.mode else 0
        self.calls = []
        self.logger, self.case_id, self.session_id = logger, case_id, session_id

    def snapshot(self):
        result = self.workflow.snapshot()
        del result["trace"]
        result["fault_cursor"] = self.cursor
        result["fault_mode"] = self.policy.mode
        result["calls"] = self.calls
        return result

    def activity(self):
        if not self.policy.record_activity or not any(
            event["event"] in {"RETRY_WAIT", "CIRCUIT_OPENED", "BLOCKED"} for event in self.workflow.trace
        ):
            return []
        fields = ("tool_name", "event", "attempt", "status", "injected", "delay_seconds", "consecutive_failures")
        return [{key: event[key] for key in fields} for event in self.workflow.trace]

    def call(self, name, operation, *, action_id=None, recovery=None):
        policy = self.policy
        eligible = not policy.targets or name in policy.targets
        if policy.mode == "random" and eligible:
            seed = policy.seed
            if seed is None:
                seed = int.from_bytes(sha256(self.workflow.workflow_id.encode()).digest()[:8], "big")
            injector = FailureInjector(policy.rate, seed=seed)
            for _ in range(self.cursor):
                injector.should_fail()
        else:
            scripts = {"scripted": policy.script, "once": (True, False), "down": (True, True, True)}
            remaining = scripts.get(policy.mode, ())[self.cursor:] if eligible else ()
            injector = FailureInjector(scripted_failures=remaining)
        start = perf_counter()
        before = injector.total_attempts
        trace_start = len(self.workflow.trace)
        controller = ReliabilityController(
            injector=injector, state=self.workflow, sleep_fn=sleep if policy.wait else lambda _: None,
            on_event=policy.on_event,
        )
        if recovery:
            request, session, payload_hash, db_path = recovery
            handler = RecoveryController(controller)
            result = handler.execute_booking(
                request, session, payload_hash, operation, db_path,
                lose_response_after_commit=policy.lose_booking_reply,
            )
            if self.logger:
                for event in handler.trace:
                    self.logger.write("write_recovery", case_id=self.case_id, session_id=self.session_id, data=event)
        else:
            result = controller.execute(name, operation, action_id=action_id)
        attempts = injector.total_attempts - before
        self.cursor += attempts if eligible else 0
        trace = self.workflow.trace[trace_start:]
        action_id = str(action_id) if action_id else None
        self.calls.append({"name": name, "status": result.status.value, "action_id": action_id, "attempts": attempts})
        if self.logger:
            self.logger.tool_call(
                name=name, outcome=result.status.value,
                error_code=None if result.status == ToolStatus.SUCCESS else result.status.value,
                case_id=self.case_id, session_id=self.session_id, action_id=action_id,
                latency_ms=round((perf_counter() - start) * 1000, 2), attempt=attempts,
                injected=sum(t.get("injected") is True for t in trace),
                data={key: result.data[key] for key in ("booking_id", "ticket_id") if key in result.data},
            )
            self.logger.reliability_trace(trace, case_id=self.case_id, session_id=self.session_id)
        return result
