"""Workers AI OpenAI-compatible Chat Completions adapter."""
import json

import httpx

from servicemate.llm.base import ModelCallError, ModelResponse


class CloudflareModel:
    provider = "cloudflare"

    def __init__(self, config, *, transport=None):
        if not config.api_key or not config.account_id:
            raise ValueError("Set CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID.")
        self.model_id = config.model_id
        self.url = f"https://api.cloudflare.com/client/v4/accounts/{config.account_id}/ai/v1/chat/completions"
        self.headers = {"Authorization": f"Bearer {config.api_key}"}
        self.timeout = config.timeout_seconds
        self.transport = transport

    def generate(self, request):
        system = request.system
        if request.schema is not None:
            system += "\nReturn JSON matching this schema:\n" + json.dumps(request.schema)
        body = {
            "model": self.model_id,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": request.user}],
            "max_tokens": request.max_output_tokens,
        }
        if request.reasoning:
            body["reasoning_effort"] = request.reasoning.lower()
        try:
            with httpx.Client(transport=self.transport, timeout=self.timeout) as client:
                response = client.post(self.url, json=body, headers=self.headers)
                response.raise_for_status()
                reply = response.json()
        except httpx.TimeoutException:
            raise ModelCallError("timeout") from None
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            raise ModelCallError("rate_limit" if status == 429 else "provider_http_error", status) from None
        except httpx.RequestError:
            raise ModelCallError("provider_transport_error") from None
        except ValueError:
            raise ModelCallError("provider_response_error") from None

        try:
            text = reply["choices"][0]["message"].get("content") or ""
            usage = reply.get("usage") or {}
            return ModelResponse(text, reply.get("model"), usage.get("prompt_tokens"), usage.get("completion_tokens"))
        except (AttributeError, TypeError, KeyError, IndexError):
            raise ModelCallError("provider_response_error") from None
