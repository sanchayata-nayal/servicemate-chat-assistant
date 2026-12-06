"""Local configuration. The default path is offline."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
MODEL_IDS = {
    "gemini": "gemini-3.6-flash",
    "cloudflare": "@cf/openai/gpt-oss-20b",
}


@dataclass(frozen=True)
class ModelConfig:
    provider: str
    model_id: str
    api_key: str | None = None
    account_id: str | None = None
    timeout_seconds: float = 30


def model_config(provider=None, model_id=None):
    load_dotenv(ROOT / ".env")
    selected = provider or os.getenv("SERVICEMATE_PROVIDER", "mock")
    if provider is None and os.getenv("USE_MOCK_LLM", "").lower() in {"1", "true", "yes"}:
        selected = "mock"
    if selected == "mock":
        return ModelConfig("mock", model_id or "servicemate-mock")
    if selected == "gemini":
        return ModelConfig(
            selected, model_id or os.getenv("GEMINI_MODEL") or MODEL_IDS[selected],
            os.getenv("GEMINI_API_KEY"),
        )
    if selected == "cloudflare":
        return ModelConfig(
            selected, model_id or os.getenv("CLOUDFLARE_MODEL") or MODEL_IDS[selected],
            os.getenv("CLOUDFLARE_API_TOKEN"), os.getenv("CLOUDFLARE_ACCOUNT_ID"),
        )
    raise ValueError(f"Unknown ServiceMate provider: {selected}")
