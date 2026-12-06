"""Gemini Developer API adapter using the Google Gen AI SDK."""
import os
from threading import Lock
from time import monotonic, sleep

from google import genai
from google.genai import errors, types

from servicemate.llm.base import ModelCallError, ModelResponse


class GeminiModel:
    provider = "gemini"
    quota_lock = Lock()
    previous_start = 0.0

    def __init__(self, config, *, client=None):
        self.model_id = config.model_id
        if client is None and not config.api_key:
            raise ValueError("Set GEMINI_API_KEY to use Gemini.")
        self.client = client if client is not None else genai.Client(
            api_key=config.api_key,
            http_options=types.HttpOptions(
                timeout=round(config.timeout_seconds * 1000),
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def generate(self, request):
        config = types.GenerateContentConfig(
            system_instruction=request.system,
            max_output_tokens=request.max_output_tokens,
            response_mime_type="application/json" if request.schema else None,
            response_json_schema=request.schema,
            thinking_config=types.ThinkingConfig(thinking_level=request.reasoning)
            if request.reasoning else None,
        )
        try:
            reply = self.client.models.generate_content(
                model=self.model_id, contents=request.user, config=config,
            )
        except errors.APIError as exc:
            code = "rate_limit" if exc.code == 429 else "provider_http_error"
            raise ModelCallError(code, exc.code) from None
        except Exception as exc:
            # SDK transports may raise different timeout and connection classes.
            code = "timeout" if "timeout" in type(exc).__name__.lower() else "provider_transport_error"
            raise ModelCallError(code) from None

        usage = reply.usage_metadata
        return ModelResponse(
            text=reply.text or "",
            model_version=reply.model_version,
            input_tokens=usage.prompt_token_count if usage else None,
            output_tokens=usage.candidates_token_count if usage else None,
            reasoning_tokens=usage.thoughts_token_count if usage else None,
        )

    def wait_for_quota(self):
        interval = float(os.getenv("SERVICEMATE_GEMINI_INTERVAL_SECONDS", "0"))
        if interval <= 0:
            return
        with self.quota_lock:
            sleep(max(0.0, self.previous_start + interval - monotonic()))
            type(self).previous_start = monotonic()
