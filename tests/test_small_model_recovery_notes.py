"""Tests for user-facing recovery notes when small local models hit tool-call parse/turn limits."""

from __future__ import annotations

from typing import Any, AsyncIterator, Dict, List

import pytest

from caelus.agent.orchestrator import (
    TOOL_CALL_REPAIR_FALLBACK_NOTE,
    TOOL_TURN_LIMIT_NOTE,
    AgentOrchestrator,
    StatusUpdate,
    _has_unrepaired_tool_call,
)
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall, ToolDefinition


class _StubFirewall:
    def get_tool_definitions(self, **kwargs):
        return [
            ToolDefinition(
                name="list_directory",
                description="list dir",
                parameters={"type": "object", "properties": {"path": {"type": "string"}}},
            )
        ]

    async def execute_tool(self, tool_name: str, arguments: Dict[str, Any], **kwargs: Any) -> str:
        return "['a.txt']"


class _MalformedToolCallModel:
    async def stream_chat(
        self,
        history: List[ChatMessage],
        tools: List[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatChunk]:
        yield ChatChunk(text_delta='<tool_call>{"name": "list_directory", "arguments": {"path": </tool_call>')
        yield ChatChunk(is_finished=True, finish_reason="stop")


class _InfiniteToolModel:
    async def stream_chat(
        self,
        history: List[ChatMessage],
        tools: List[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatChunk]:
        if tools:
            yield ChatChunk(tool_call_delta=ToolCall(id=f"c{len(history)}", name="list_directory", arguments='{"path": "."}'))
            yield ChatChunk(is_finished=True, finish_reason="tool_calls")
            return
        yield ChatChunk(text_delta="Found a.txt.")
        yield ChatChunk(is_finished=True, finish_reason="stop")


async def _statuses(orch: AgentOrchestrator) -> List[str]:
    out: List[str] = []
    async for evt in orch.run_turn([ChatMessage(role=Role.USER, content="Inspect workspace")]):
        if isinstance(evt, StatusUpdate):
            out.append(evt.status)
    return out


def test_has_unrepaired_tool_call() -> None:
    assert _has_unrepaired_tool_call("<tool_call>{name: </tool_call>")
    assert not _has_unrepaired_tool_call('<tool_call>{"name": "x",}</tool_call>')
    assert not _has_unrepaired_tool_call("plain text")


@pytest.mark.asyncio
async def test_repair_fallback_emits_recovery_note_once() -> None:
    orch = AgentOrchestrator(gateway=_MalformedToolCallModel(), firewall=_StubFirewall(), max_tool_turns=3)
    statuses = await _statuses(orch)
    assert statuses.count(TOOL_CALL_REPAIR_FALLBACK_NOTE) == 1
    assert "larger/cloud model" in TOOL_CALL_REPAIR_FALLBACK_NOTE
    assert TOOL_TURN_LIMIT_NOTE not in statuses


@pytest.mark.asyncio
async def test_max_tool_turns_emits_recovery_note() -> None:
    orch = AgentOrchestrator(gateway=_InfiniteToolModel(), firewall=_StubFirewall(), max_tool_turns=2)
    statuses = await _statuses(orch)
    assert statuses.count(TOOL_TURN_LIMIT_NOTE) == 1
    assert statuses.index("Finalizing response...") < statuses.index(TOOL_TURN_LIMIT_NOTE)
    assert "narrower prompt" in TOOL_TURN_LIMIT_NOTE
    assert TOOL_CALL_REPAIR_FALLBACK_NOTE not in statuses
