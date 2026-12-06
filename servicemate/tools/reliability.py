
import random
import time

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable
from uuid import uuid4

from servicemate.schemas.actions import (
    ToolResult,
    ToolStatus
)


# ==========================================
# VA05 - FAILURE INJECTION
# ==========================================

class FailureInjector:

    def __init__(
        self,
        failure_probability=0.20,
        seed=None,
        scripted_failures=None
    ):

        if not 0 <= failure_probability <= 1:

            raise ValueError(
                "Failure probability must be between 0 and 1."
            )

        self.failure_probability = failure_probability

        self.random_generator = random.Random(seed)

        self.scripted_mode = (
            scripted_failures is not None
        )

        self.script = deque(
            scripted_failures or []
        )

        self.total_attempts = 0

        self.injected_failures = 0

    def should_fail(self):

        self.total_attempts += 1

        if self.scripted_mode:

            # After the script is exhausted,
            # allow the backend to execute.
            failure = (
                self.script.popleft()
                if self.script
                else False
            )

        else:

            failure = (
                self.random_generator.random()
                < self.failure_probability
            )

        if failure:

            self.injected_failures += 1

        return failure

    def statistics(self):

        observed_rate = (
            self.injected_failures
            / self.total_attempts
            if self.total_attempts
            else 0.0
        )

        return {
            "configured_probability":
                self.failure_probability,

            "mode":
                "scripted"
                if self.scripted_mode
                else "random",

            "total_attempts":
                self.total_attempts,

            "injected_failures":
                self.injected_failures,

            "observed_failure_rate":
                observed_rate
        }


# ==========================================
# VA05 - WORKFLOW STATE
# ==========================================

@dataclass
class WorkflowState:

    workflow_id: str = field(
        default_factory=lambda: str(uuid4())
    )

    failure_counts: dict = field(
        default_factory=dict
    )

    open_circuits: set = field(
        default_factory=set
    )

    attempt_counts: dict = field(
        default_factory=dict
    )

    trace: list = field(
        default_factory=list
    )

    def get_failure_count(self, tool_name):

        return self.failure_counts.get(
            tool_name, 0
        )

    def is_circuit_open(self, tool_name):

        return tool_name in self.open_circuits

    def next_attempt(self, tool_name):

        self.attempt_counts[tool_name] = (
            self.attempt_counts.get(
                tool_name, 0
            ) + 1
        )

        return self.attempt_counts[tool_name]

    def snapshot(self):

        return {
            "workflow_id": self.workflow_id,

            "failure_counts":
                dict(self.failure_counts),

            "open_circuits":
                sorted(self.open_circuits),

            "attempt_counts":
                dict(self.attempt_counts),

            "trace":
                [dict(event) for event in self.trace]
        }


# ==========================================
# VA05 - RELIABILITY CONTROLLER
# ==========================================

class ReliabilityController:

    MAX_CONSECUTIVE_FAILURES = 3

    def __init__(
        self,
        injector=None,
        state=None,
        base_delay=0.15,
        sleep_fn=time.sleep,
        on_event=None,
    ):

        if base_delay < 0:

            raise ValueError(
                "Retry delay cannot be negative."
            )

        self.injector = (
            injector
            if injector is not None
            else FailureInjector()
        )

        self.state = (
            state
            if state is not None
            else WorkflowState()
        )

        self.base_delay = base_delay

        self.sleep_fn = sleep_fn
        self.on_event = on_event

    def log_event(
        self,
        tool_name,
        event,
        attempt=None,
        status=None,
        injected=False,
        delay_seconds=0,
        action_id=None
    ):

        record = {
            "timestamp": datetime.now(
                timezone.utc
            ).isoformat(),

            "workflow_id":
                self.state.workflow_id,

            "tool_name":
                tool_name,

            "action_id":
                action_id,

            "event":
                event,

            "attempt":
                attempt,

            "status":
                status.value
                if status is not None
                else None,

            "injected":
                injected,

            "consecutive_failures":
                self.state.get_failure_count(
                    tool_name
                ),

            "delay_seconds":
                delay_seconds
        }

        self.state.trace.append(record)
        if self.on_event is not None:
            self.on_event(record.copy())

    def execute(
        self,
        tool_name: str,
        operation: Callable[[], ToolResult],
        *,
        action_id=None
    ):

        action_id = (
            str(action_id)
            if action_id is not None
            else None
        )

        attempts_this_call = 0

        # Do not execute a tool whose circuit
        # is already open in this workflow.
        if self.state.is_circuit_open(tool_name):

            self.log_event(
                tool_name,
                event="BLOCKED",
                status=ToolStatus.CIRCUIT_OPEN,
                action_id=action_id
            )

            return ToolResult(
                status=ToolStatus.CIRCUIT_OPEN,
                message=(
                    "Tool unavailable for this workflow."
                ),
                data={
                    "tool_name": tool_name,
                    "attempts": 0,
                    "consecutive_failures":
                        self.state.get_failure_count(
                            tool_name
                        )
                }
            )

        while True:

            attempts_this_call += 1

            attempt = self.state.next_attempt(
                tool_name
            )

            # Inject failures BEFORE calling
            # the real backend operation.
            injected = self.injector.should_fail()

            if injected:

                result = ToolResult(
                    status=ToolStatus.TEMPORARY_FAILURE,
                    message=(
                        "Simulated temporary backend failure."
                    )
                )

            else:

                result = operation()

            if not isinstance(result, ToolResult):

                raise TypeError(
                    "Backend must return ToolResult."
                )

            # Successful execution resets
            # this tool's failure counter.
            if result.status == ToolStatus.SUCCESS:

                self.state.failure_counts[
                    tool_name
                ] = 0

                self.log_event(
                    tool_name,
                    event="ATTEMPT",
                    attempt=attempt,
                    status=result.status,
                    injected=injected,
                    action_id=action_id
                )

                return result

            # Do not retry business errors
            # or uncertain write outcomes.
            if (
                result.status
                != ToolStatus.TEMPORARY_FAILURE
            ):

                # A definitive business response
                # breaks the transient failure streak.
                if result.status in (
                    ToolStatus.CONFLICT,
                    ToolStatus.INVALID_INPUT,
                    ToolStatus.PERMISSION_DENIED
                ):

                    self.state.failure_counts[
                        tool_name
                    ] = 0

                self.log_event(
                    tool_name,
                    event="ATTEMPT",
                    attempt=attempt,
                    status=result.status,
                    injected=injected,
                    action_id=action_id
                )

                return result

            # Temporary failure: increment counter.
            failures = (
                self.state.get_failure_count(
                    tool_name
                ) + 1
            )

            self.state.failure_counts[
                tool_name
            ] = failures

            self.log_event(
                tool_name,
                event="ATTEMPT",
                attempt=attempt,
                status=result.status,
                injected=injected,
                action_id=action_id
            )

            # Stop after three consecutive failures.
            if (
                failures
                >= self.MAX_CONSECUTIVE_FAILURES
            ):

                self.state.open_circuits.add(
                    tool_name
                )

                self.log_event(
                    tool_name,
                    event="CIRCUIT_OPENED",
                    attempt=attempt,
                    status=ToolStatus.CIRCUIT_OPEN,
                    action_id=action_id
                )

                return ToolResult(
                    status=ToolStatus.CIRCUIT_OPEN,
                    message=(
                        "Backend failed three consecutive "
                        "times. Further attempts stopped."
                    ),
                    data={
                        "tool_name": tool_name,

                        "attempts":
                            attempts_this_call,

                        "consecutive_failures":
                            failures
                    }
                )

            # Exponential backoff:
            # 0.15 seconds, then 0.30 seconds.
            delay = self.base_delay * (
                2 ** (failures - 1)
            )

            self.log_event(
                tool_name,
                event="RETRY_WAIT",
                attempt=attempt,
                status=result.status,
                delay_seconds=delay,
                action_id=action_id
            )

            self.sleep_fn(delay)
