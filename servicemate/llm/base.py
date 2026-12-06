"""The provider boundary returns text and usage. Parsing belongs to the caller."""
from dataclasses import dataclass
from time import perf_counter
from typing import Protocol

from servicemate.event_log import EventLogger


@dataclass(frozen=True)
class ModelRequest:
    system: str
    user: str
    schema: dict | None = None
    prompt_version: str = "v1"
    max_output_tokens: int = 1200
    reasoning: str | None = None

    def settings(self):
        return {
            "prompt_version": self.prompt_version,
            "max_output_tokens": self.max_output_tokens,
            "reasoning": self.reasoning,
            "provider_json_schema": self.schema is not None,
        }


@dataclass(frozen=True)
class ModelResponse:
    text: str
    model_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None

    @property
    def billable_output_tokens(self):
        if self.output_tokens is None:
            return None
        return self.output_tokens + (self.reasoning_tokens or 0)


class ModelCallError(RuntimeError):
    def __init__(self, code, status=None):
        super().__init__(code)
        self.code = code
        self.status = status


class LanguageModel(Protocol):
    provider: str
    model_id: str

    def generate(self, request: ModelRequest) -> ModelResponse: ...


def call_model(model, request, *, logger: EventLogger | None = None,
               case_id=None, session_id=None, purpose="extract"):
    if hasattr(model, "wait_for_quota"):
        model.wait_for_quota()
    start = perf_counter()
    response = None
    error = None
    try:
        response = model.generate(request)
        return response
    except ModelCallError as exc:
        error = exc
        raise
    finally:
        if logger is not None:
            logger.llm_call(
                name=model.model_id,
                settings=request.settings(),
                latency_ms=round((perf_counter() - start) * 1000, 2),
                input_tokens=response.input_tokens if response else None,
                output_tokens=response.billable_output_tokens if response else None,
                outcome="ok" if response is not None else "error",
                error_code=error.code if error else None,
                case_id=case_id,
                session_id=session_id,
                purpose=purpose,
                data={
                    "provider": model.provider,
                    "reported_model": response.model_version if response else None,
                    "http_status": error.status if error else None,
                    "reasoning_tokens": response.reasoning_tokens if response else None,
                },
            )
