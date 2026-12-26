"""Tests for screen-capture context hints and ContextWindowExceededError user-facing guidance."""

from __future__ import annotations

from typing import Any, AsyncIterator, List

import pytest

from caelus.agent.orchestrator import (
    CONTEXT_WINDOW_EXCEEDED_MESSAGE,
    AgentOrchestrator,
    TurnCompleted,
    _provider_error_message,
)
from caelus.core.service import _estimate_screen_context_hint
from caelus.protocols import ContextWindowExceededError
from caelus.types import ChatChunk, ChatMessage, Role, ToolDefinition


class _ContextOverflowGateway:
    async def stream_chat(
        self,
        history: List[ChatMessage],
        tools: List[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatChunk]:
        raise ContextWindowExceededError("Ollama context/memory limit: input exceeds num_ctx")
        yield ChatChunk(is_finished=True)  # pragma: no cover


def test_screen_context_hint_flags_large_capture_on_4096_ctx() -> None:
    hint = _estimate_screen_context_hint(1024, 1024, 40, 30, 4096)
    assert hint["image_width"] == 1024
    assert hint["image_height"] == 1024
    assert hint["ocr_line_count"] == 40
    assert hint["num_ctx"] == 4096
    assert hint["approx_tokens"] == 37 * 37 + 12 * 70
    assert hint["token_warning"] is True


def test_screen_context_hint_no_warning_with_large_ctx_and_bad_input() -> None:
    hint = _estimate_screen_context_hint(1024, 576, 40, 30, 32768)
    assert hint["token_warning"] is False
    fallback = _estimate_screen_context_hint(0, 0, 0, 0, None)
    assert fallback["num_ctx"] == 4096
    assert fallback["approx_tokens"] == 0
    assert fallback["token_warning"] is False


def test_provider_error_message_maps_context_window_exceeded() -> None:
    msg = _provider_error_message(ContextWindowExceededError("boom"), "boom")
    assert msg == CONTEXT_WINDOW_EXCEEDED_MESSAGE
    for step in ("num_ctx", "Settings \u2192 Models", "fresh chat", "screen context", "cloud failover"):
        assert step in msg
    assert _provider_error_message(RuntimeError("x"), "x") == "Model provider error (RuntimeError): x"
    assert _provider_error_message(RuntimeError(""), "") == "Model provider unavailable; please try again."


@pytest.mark.asyncio
async def test_orchestrator_surfaces_context_window_guidance() -> None:
    orch = AgentOrchestrator(gateway=_ContextOverflowGateway())
    final_evt = None
    async for evt in orch.run_turn([ChatMessage(role=Role.USER, content="What is on my screen?")]):
        if isinstance(evt, TurnCompleted):
            final_evt = evt
    assert final_evt is not None
    assert final_evt.final_text == CONTEXT_WINDOW_EXCEEDED_MESSAGE
