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


@pytest.mark.asyncio
async def test_ollama_provider_injects_inference_options(monkeypatch):
    from shamu.config import InferenceConfig

    captured_payloads = []

    class MockStreamResponse:
        status_code = 200
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass
        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
            yield 'data: [DONE]\n\n'

    class MockAsyncClient:
        def __init__(self, *args, **kwargs):
            pass
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass
        def stream(self, method, url, **kwargs):
            captured_payloads.append(kwargs.get("json"))
            return MockStreamResponse()

    monkeypatch.setattr(httpx, "AsyncClient", MockAsyncClient)

    inf_cfg = InferenceConfig(
        num_ctx=2048,
        keep_alive="10m",
        flash_attention=True,
        cache_type_k="q8_0",
        cache_type_v="q8_0",
    )
    provider = OllamaProvider(inference_config=inf_cfg)
    async for _ in provider.stream_chat([ChatMessage(role=Role.USER, content="Hello")]):
        pass

    assert len(captured_payloads) == 1
    sent_opts = captured_payloads[0]["options"]
    assert sent_opts["num_ctx"] == 2048
    assert sent_opts["keep_alive"] == "10m"
    assert sent_opts["flash_attention"] is True
    assert sent_opts["cache_type_k"] == "q8_0"
    assert sent_opts["cache_type_v"] == "q8_0"


