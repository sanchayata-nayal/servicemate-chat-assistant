"""Explicit provider selection. Import hosted SDKs only when selected."""
from servicemate.llm.mock import MockModel


def build_model(config):
    if config.provider == "gemini":
        from servicemate.llm.gemini import GeminiModel

        return GeminiModel(config)
    if config.provider == "cloudflare":
        from servicemate.llm.cloudflare import CloudflareModel

        return CloudflareModel(config)
    raise ValueError("Offline runs supply their own mock model.")
