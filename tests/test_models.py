import json

import httpx
import pytest

from servicemate.config import ModelConfig
from servicemate.event_log import EventLogger, read_log
from servicemate.llm.base import ModelCallError, ModelRequest, call_model
from servicemate.llm.cloudflare import CloudflareModel
from servicemate.llm.mock import MockModel


def test_mock_logs_receipt_and_timeout_separately(tmp_path):
    log = EventLogger(tmp_path / "model.jsonl", run_id="test")
    mock = MockModel(["{", ModelCallError("timeout")])
    request = ModelRequest("Return JSON", "synthetic request")
    assert call_model(mock, request, logger=log).text == "{"
    with pytest.raises(ModelCallError, match="timeout"):
        call_model(mock, request, logger=log)
    receipt, failure = list(read_log(log.path))
    assert receipt["outcome"] == "ok"
    assert failure["error_code"] == "timeout"
    assert failure["input_tokens"] is None
    assert "synthetic request" not in log.path.read_text()


def test_cloudflare_maps_raw_text_and_usage():
    def reply(request):
        assert json.loads(request.content)["model"] == "test-model"
        assert request.url.path.endswith("/ai/v1/chat/completions")
        return httpx.Response(200, json={
            "model": "reported-model", "choices": [{"message": {"content": " { } "}}],
            "usage": {"prompt_tokens": 15, "completion_tokens": 6},
        })

    model = CloudflareModel(
        ModelConfig("cloudflare", "test-model", "test-key", "test-account"),
        transport=httpx.MockTransport(reply),
    )
    result = model.generate(ModelRequest("Return JSON", "synthetic request"))
    assert (result.text, result.model_version, result.input_tokens, result.output_tokens) == (
        " { } ", "reported-model", 15, 6,
    )
