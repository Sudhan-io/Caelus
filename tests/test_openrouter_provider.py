import pytest
import httpx
from shamu.types import ChatMessage, Role
from shamu.protocols import ProviderAuthError, ProviderUnavailableError
from shamu.gateway.openrouter_provider import OpenRouterProvider


@pytest.mark.asyncio
async def test_openrouter_missing_key():
    provider = OpenRouterProvider(api_key=None)
    with pytest.raises(ProviderAuthError) as exc_info:
        async for _ in provider.stream_chat([ChatMessage(role=Role.USER, content="Hi")]):
            pass
    assert exc_info.value.provider == "openrouter"


@pytest.mark.asyncio
async def test_openrouter_streaming_success(monkeypatch):
    lines = [
        b'data: {"choices":[{"delta":{"content":"Cloud"},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{"content":" response"},"finish_reason":"stop"}]}\n\n',
        b'data: [DONE]\n\n',
    ]

    class MockStreamResponse:
        status_code = 200
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass
        async def aiter_lines(self):
            for l in lines:
                yield l.decode("utf-8")

    class MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass
        def stream(self, method, url, **kwargs):
            headers = kwargs.get("headers", {})
            assert "Authorization" in headers
            assert headers["Authorization"] == "Bearer mock-token"
            return MockStreamResponse()

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)

    provider = OpenRouterProvider(api_key="mock-token")
    chunks = []
    async for chunk in provider.stream_chat([ChatMessage(role=Role.USER, content="Hello")]):
        chunks.append(chunk)

    text = "".join(c.text_delta for c in chunks)
    assert text == "Cloud response"

