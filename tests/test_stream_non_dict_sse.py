"""Regression test for non-dict JSON SSE payloads in OpenAICompatibleProvider.stream_chat."""

import pytest

from caelus.gateway.openai_compatible_provider import ChatMessage, OpenAICompatibleProvider


class _FakeStreamResponse:
    status_code = 200

    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aiter_lines(self):
        for line in self._lines:
            yield line


class _FakeClient:
    def __init__(self, lines: list[str]) -> None:
        self._lines = lines

    def stream(self, method: str, url: str, headers=None, json=None):
        return _FakeStreamResponse(self._lines)


@pytest.mark.asyncio
async def test_stream_chat_skips_non_dict_json_sse_payloads() -> None:
    lines = [
        'data: ["ping"]',
        'data: "error"',
        "data: 123",
        "data: null",
        'data: {"choices": [{"delta": {"content": "hello"}}]}',
        "data: [DONE]",
    ]
    provider = OpenAICompatibleProvider(
        provider_id="gemini",
        api_key="test-key",
        client=_FakeClient(lines),
    )

    chunks = [chunk async for chunk in provider.stream_chat(messages=[ChatMessage(role="user", content="hi")])]
    assert [c.text_delta for c in chunks if c.text_delta] == ["hello"]
    assert chunks[-1].finish_reason == "stop"
