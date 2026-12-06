"""FIFO scripted model replies for repeatable tests."""
from collections import deque

from servicemate.llm.base import ModelCallError, ModelResponse


class MockModel:
    provider = "mock"
    model_id = "servicemate-mock"

    def __init__(self, replies):
        self.replies = deque(replies)

    def generate(self, request):
        if not self.replies:
            raise ModelCallError("mock_exhausted")
        reply = self.replies.popleft()
        if isinstance(reply, ModelCallError):
            raise reply
        return ModelResponse(reply)
