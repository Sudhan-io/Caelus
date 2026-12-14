"""Tests for privacy-aware routing (egress='private' and untrusted cloud proxy rules)."""

from __future__ import annotations

import logging
from typing import AsyncIterator

import pytest

from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.types import ChatChunk, ChatMessage, Role


class _SpyCloud:
    def __init__(self, provider_id: str = "openrouter", base_url: str = "https://openrouter.ai/api/v1") -> None:
        self.provider_id = provider_id
        self.base_url = base_url
        self.model = "test-cloud-model"
        self.api_key = "dummy-key"
        self.requires_api_key = True
        self.calls = 0

    async def stream_chat(self, *args, **kwargs) -> AsyncIterator[ChatChunk]:
        self.calls += 1
        yield ChatChunk(text_delta="CLOUD")
        yield ChatChunk(is_finished=True, finish_reason="stop")


class _LocalStub:
    provider_id = "ollama"
    model = "qwen3.5:4b"

    async def stream_chat(self, *args, **kwargs) -> AsyncIterator[ChatChunk]:
        yield ChatChunk(text_delta="LOCAL")
        yield ChatChunk(is_finished=True, finish_reason="stop")


@pytest.mark.asyncio
async def test_private_egress_in_message_or_tool_result_stays_local(caplog: pytest.LogCaptureFixture) -> None:
    cloud = _SpyCloud(provider_id="openrouter", base_url="https://openrouter.ai/api/v1")
    gw = ModelGateway(
        ollama_provider=_LocalStub(),
        openrouter_provider=cloud,
        policy=RoutingPolicy.AUTO_FALLBACK,
    )
    caplog.set_level(logging.INFO, logger="caelus.gateway.router")

    # 1) egress="private" in system/user message
    msgs1 = [
        ChatMessage(role=Role.USER, content='<retrieved_context egress="private">secret note</retrieved_context>\nrefactor this'),
    ]
    out1 = "".join([c.text_delta async for c in gw._stream_chat_with_policy(RoutingPolicy.AUTO_FALLBACK, msgs1, task_tier="cloud") if c.text_delta])
    assert out1 == "LOCAL"
    assert cloud.calls == 0
    assert "Private egress" in (gw.last_cloud_fallback_reason or "")
    assert "Privacy-aware routing kept turn local" in caplog.text

    # 2) egress="private" in tool result
    msgs2 = [
        ChatMessage(role=Role.USER, content="refactor this"),
        ChatMessage(role=Role.TOOL, name="search_obsidian_vault", content='<note egress="private">LAB-774</note>'),
    ]
    out2 = "".join([c.text_delta async for c in gw._stream_chat_with_policy(RoutingPolicy.AUTO_FALLBACK, msgs2, task_tier="cloud") if c.text_delta])
    assert out2 == "LOCAL"
    assert cloud.calls == 0


@pytest.mark.asyncio
async def test_freellmapi_and_proxy_blocked_with_user_data_allowed_without_user_data() -> None:
    proxy = _SpyCloud(provider_id="freellmapi", base_url="http://127.0.0.1:31415/v1")
    gw = ModelGateway(
        ollama_provider=_LocalStub(),
        openrouter_provider=proxy,
        policy=RoutingPolicy.AUTO_FALLBACK,
    )

    # With tool result -> stays local
    msgs_with_tool = [
        ChatMessage(role=Role.USER, content="debug this"),
        ChatMessage(role=Role.TOOL, name="read_file", content="file contents"),
    ]
    out_tool = "".join([c.text_delta async for c in gw._stream_chat_with_policy(RoutingPolicy.AUTO_FALLBACK, msgs_with_tool, task_tier="cloud") if c.text_delta])
    assert out_tool == "LOCAL"
    assert proxy.calls == 0
    assert "Untrusted cloud provider" in (gw.last_cloud_fallback_reason or "")

    # With retrieved context -> stays local
    msgs_with_ret = [
        ChatMessage(role=Role.USER, content="<retrieved_context>user note</retrieved_context>\ncompare this"),
    ]
    out_ret = "".join([c.text_delta async for c in gw._stream_chat_with_policy(RoutingPolicy.AUTO_FALLBACK, msgs_with_ret, task_tier="cloud") if c.text_delta])
    assert out_ret == "LOCAL"
    assert proxy.calls == 0

    # Clean turn with NO user data -> allowed to call cloud
    msgs_clean = [ChatMessage(role=Role.USER, content="compare TCP and UDP")]
    out_clean = "".join([c.text_delta async for c in gw._stream_chat_with_policy(RoutingPolicy.AUTO_FALLBACK, msgs_clean, task_tier="cloud") if c.text_delta])
    assert out_clean == "CLOUD"
    assert proxy.calls == 1
