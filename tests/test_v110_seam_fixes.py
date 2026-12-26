"""Offline regression tests for v1.1.0 cross-PR seam fixes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, AsyncIterator, Dict, List

import pytest

from caelus.agent.orchestrator import (
    CONTEXT_WINDOW_EXCEEDED_MESSAGE,
    TOOL_CALL_REPAIR_FALLBACK_NOTE,
    AgentOrchestrator,
    TurnCompleted,
    _provider_error_message,
)
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.protocols import CaelusError, ContextWindowExceededError
from caelus.types import ChatChunk, ChatMessage, Role, ToolDefinition


class _StubFirewall:
    def get_tool_definitions(self, **kwargs: Any) -> List[ToolDefinition]:
        return [
            ToolDefinition(
                name="list_directory",
                description="list dir",
                parameters={"type": "object", "properties": {"path": {"type": "string"}}},
            )
        ]

    async def execute_tool(self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any) -> str:
        return "[]"


class _VisionOverflowOllama:
    model = "llava:7b"

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: List[ToolDefinition] | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatChunk]:
        raise ContextWindowExceededError("Ollama context/memory limit: input exceeds num_ctx")
        yield ChatChunk(is_finished=True)  # pragma: no cover

    async def complete_chat(
        self,
        messages: List[ChatMessage],
        tools: List[ToolDefinition] | None = None,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        **kwargs: Any,
    ) -> Any:
        raise ContextWindowExceededError("Ollama context/memory limit: input exceeds num_ctx")


class _FailCloudProvider:
    provider_id = "openrouter"
    model = "test/cloud"

    async def stream_chat(self, *args: Any, **kwargs: Any) -> AsyncIterator[ChatChunk]:
        raise AssertionError("Cloud stream_chat must not be called when allow_cloud_vision=False")
        yield ChatChunk(is_finished=True)  # pragma: no cover

    async def complete_chat(self, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("Cloud complete_chat must not be called when allow_cloud_vision=False")


class _RepairThenFailGateway:
    def __init__(self) -> None:
        self.calls = 0

    async def stream_chat(
        self,
        history: List[ChatMessage],
        tools: List[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatChunk]:
        self.calls += 1
        if self.calls == 1:
            yield ChatChunk(text_delta='<tool_call>{"name": "list_directory", "arguments": {"path": </tool_call>')
            yield ChatChunk(is_finished=True, finish_reason="stop")
            return
        raise RuntimeError("upstream stream failure")


def _image_messages() -> List[ChatMessage]:
    return [
        ChatMessage(
            role=Role.USER,
            content=[
                {"type": "text", "text": "What is on screen?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}},
            ],
        )
    ]


def test_provider_error_message_handles_direct_and_wrapped_context_overflow() -> None:
    direct = ContextWindowExceededError("boom")
    assert _provider_error_message(direct, "boom") == CONTEXT_WINDOW_EXCEEDED_MESSAGE

    wrapped = CaelusError("Local vision inference failed")
    wrapped.__cause__ = direct
    assert _provider_error_message(wrapped, "wrapped") == CONTEXT_WINDOW_EXCEEDED_MESSAGE


@pytest.mark.asyncio
async def test_gateway_preserves_context_window_error_for_vision_without_cloud_consent() -> None:
    cfg = SimpleNamespace(
        local_model="llava:7b",
        allow_cloud_vision=False,
        allow_cloud_vault=False,
        role_models={},
    )
    gateway = ModelGateway(
        ollama_provider=_VisionOverflowOllama(),
        openrouter_provider=_FailCloudProvider(),
        policy=RoutingPolicy.AUTO_FALLBACK,
        cfg=cfg,
    )

    with pytest.raises(ContextWindowExceededError):
        async for _ in gateway.stream_chat(_image_messages()):
            pass

    with pytest.raises(ContextWindowExceededError):
        await gateway.complete_chat(_image_messages())


@pytest.mark.asyncio
async def test_orchestrator_preserves_notices_on_error_early_return() -> None:
    retries = 0

    def _retry_once(reply_text: str, tool_calls_executed: int) -> str | None:
        nonlocal retries
        if retries == 0:
            retries += 1
            return "Please try again."
        return None

    orch = AgentOrchestrator(
        gateway=_RepairThenFailGateway(),
        firewall=_StubFirewall(),
        max_tool_turns=3,
        stop_hook=_retry_once,
    )
    done: List[TurnCompleted] = []
    async for evt in orch.run_turn([ChatMessage(role=Role.USER, content="Inspect workspace")]):
        if isinstance(evt, TurnCompleted):
            done.append(evt)

    assert len(done) == 1
    assert done[0].notices == [TOOL_CALL_REPAIR_FALLBACK_NOTE]
    assert "upstream stream failure" in done[0].final_text


def test_get_voice_settings_defaults_missing_stt_model_size_to_base(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: List[str] = []
    monkeypatch.setattr("caelus.speech.stt.is_whisper_model_cached", lambda size: seen.append(size) or False)
    monkeypatch.setattr("caelus.speech.stt.is_cuda_available", lambda: False)

    svc = CaelusCoreService.__new__(CaelusCoreService)
    svc.cfg = SimpleNamespace(speech=SimpleNamespace())

    res = svc.get_voice_settings()
    assert res["stt_model_size"] == "base"
    assert seen == ["base"]
