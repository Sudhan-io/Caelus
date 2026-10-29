import json
import pytest
import httpx
from shamu.types import ChatMessage, Role, ToolDefinition
from shamu.protocols import ProviderUnavailableError, ContextWindowExceededError
from shamu.gateway.ollama_provider import OllamaProvider


@pytest.mark.asyncio
async def test_ollama_streaming_success(monkeypatch):
    lines = [
        b'data: {"choices":[{"delta":{"content":"Hello"},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{"content":" world"},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n',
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
            return MockStreamResponse()

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)

    provider = OllamaProvider(base_url="http://mock-ollama:11434")
    chunks = []
    async for chunk in provider.stream_chat([ChatMessage(role=Role.USER, content="Hi")]):
        chunks.append(chunk)

    text = "".join(c.text_delta for c in chunks)
    assert text == "Hello world"
    assert any(c.finish_reason == "stop" for c in chunks)


@pytest.mark.asyncio
async def test_ollama_connection_error(monkeypatch):
    class MockFailingClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass
        def stream(self, method, url, **kwargs):
            raise httpx.ConnectError("Failed to connect to localhost:11434")

    monkeypatch.setattr(httpx, "AsyncClient", MockFailingClient)

    provider = OllamaProvider()
    with pytest.raises(ProviderUnavailableError) as exc_info:
        async for _ in provider.stream_chat([ChatMessage(role=Role.USER, content="Hi")]):
            pass
    assert exc_info.value.provider == "ollama"
    assert "unreachable" in str(exc_info.value).lower()


@pytest.mark.asyncio
async def test_ollama_tool_call_delta(monkeypatch):
    lines = [
        b'data: {"choices":[{"delta":{"tool_calls":[{"id":"call_abc","function":{"name":"search","arguments":"{\\"q\\": "}}]},"finish_reason":null}]}\n\n',
        b'data: {"choices":[{"delta":{"tool_calls":[{"function":{"arguments":"\\"python\\"}"}}]},"finish_reason":null}]}\n\n',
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
            return MockStreamResponse()

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)

    provider = OllamaProvider()
    tool_chunks = []
    async for chunk in provider.stream_chat([ChatMessage(role=Role.USER, content="Search")]):
        if chunk.is_tool_call:
            tool_chunks.append(chunk)

    assert len(tool_chunks) == 2
    final_tc = tool_chunks[-1].tool_call_delta
    assert final_tc.name == "search"
    assert final_tc.arguments == '{"q": "python"}'

