"""Tests for typed cloud provider errors, retry-once backoff, and local fallback."""

from __future__ import annotations

from typing import Any, AsyncIterator, List

import httpx
import pytest

from caelus.config import CaelusConfig
from caelus.gateway.openai_compatible_provider import OpenAICompatibleProvider
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.protocols import (
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from caelus.types import ChatChunk, ChatMessage, Role


class _MockHTTPResponse:
    def __init__(self, status_code: int, text: str = "") -> None:
        self.status_code = status_code
        self.text = text
        self.headers: dict[str, str] = {}

    async def aread(self) -> bytes:
        return self.text.encode("utf-8")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False


class _StubHTTPClient:
    def __init__(self, status_code: int = 200, text: str = "", exc: Exception | None = None) -> None:
        self._status = status_code
        self._text = text
        self._exc = exc

    def stream(self, *args, **kwargs):
        if self._exc is not None:
            raise self._exc
        return _MockHTTPResponse(self._status, self._text)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "body", "exc", "expected_type", "expected_kind"),
    [
        (429, "rate limit", None, ProviderRateLimitError, "rate_limit"),
        (400, "Direct IP access is not allowed", None, ProviderBadRequestError, "bad_request"),
        (401, "invalid key", None, ProviderAuthError, "auth"),
        (503, "down", None, ProviderUnavailableError, "unavailable"),
        (200, "", httpx.ReadTimeout("timed out"), ProviderTimeoutError, "timeout"),
    ],
)
async def test_openai_compatible_raises_typed_errors(
    status_code: int,
    body: str,
    exc: Exception | None,
    expected_type: type,
    expected_kind: str,
) -> None:
    prov = OpenAICompatibleProvider(
        provider_id="freellmapi",
        api_key="test-key",
        max_retries=0,
        client=_StubHTTPClient(status_code=status_code, text=body, exc=exc),
    )
    with pytest.raises(expected_type) as ei:
        async for _ in prov.stream_chat([ChatMessage(role=Role.USER, content="hello")]):
            pass
    assert ei.value.error_kind == expected_kind


class _FailingCloudProvider:
    provider_id = "gemini"
    model = "gemini-2.5-flash"
    api_key = "dummy-key"
    requires_api_key = True

    def __init__(self, exc_factory) -> None:
        self._exc_factory = exc_factory
        self.calls = 0

    async def stream_chat(self, *args, **kwargs) -> AsyncIterator[ChatChunk]:
        self.calls += 1
        raise self._exc_factory()
        yield  # pragma: no cover


class _LocalOkProvider:
    provider_id = "ollama"
    model = "qwen3.5:4b"

    async def stream_chat(self, *args, **kwargs) -> AsyncIterator[ChatChunk]:
        yield ChatChunk(text_delta="Normal local reply.")
        yield ChatChunk(is_finished=True, finish_reason="stop", usage={"prompt_tokens": 10, "completion_tokens": 5})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc_factory", "expected_cloud_calls"),
    [
        (lambda: ProviderRateLimitError("HTTP 429", provider="gemini"), 2),
        (lambda: ProviderTimeoutError("timed out", provider="gemini"), 2),
        (lambda: ProviderBadRequestError("HTTP 400 Direct IP access", provider="freellmapi"), 1),
    ],
)
async def test_router_retries_429_timeout_once_and_falls_back_to_local(
    exc_factory,
    expected_cloud_calls: int,
) -> None:
    notices: List[str] = []
    cloud = _FailingCloudProvider(exc_factory)
    gw = ModelGateway(
        ollama_provider=_LocalOkProvider(),
        openrouter_provider=cloud,
        policy=RoutingPolicy.AUTO_FALLBACK,
        emit_notice=notices.append,
    )
    gw.cloud_retry_backoff_sec = 0.0

    chunks = []
    async for ch in gw._stream_chat_with_policy(
        RoutingPolicy.AUTO_FALLBACK,
        [ChatMessage(role=Role.USER, content="refactor this")],
        task_tier="cloud",
    ):
        if ch.text_delta:
            chunks.append(ch.text_delta)

    assert "".join(chunks) == "Normal local reply."
    assert cloud.calls == expected_cloud_calls
    assert gw.last_cloud_fallback_reason is not None
    assert "cloud model unavailable, used the local model" in gw.last_cloud_fallback_reason
    assert "cloud model unavailable, used the local model" in notices
