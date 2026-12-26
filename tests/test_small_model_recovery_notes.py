"""Tests for user-facing recovery notes when small local models hit tool-call parse/turn limits."""

from __future__ import annotations

from typing import Any, AsyncIterator, Dict, List, Tuple

import pytest

from caelus.agent.orchestrator import (
    TOOL_CALL_REPAIR_FALLBACK_NOTE,
    TOOL_TURN_LIMIT_NOTE,
    AgentOrchestrator,
    StatusUpdate,
    TurnCompleted,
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


async def _run(orch: AgentOrchestrator) -> Tuple[List[StatusUpdate], TurnCompleted, List[ChatMessage]]:
    history = [ChatMessage(role=Role.USER, content="Inspect workspace")]
    statuses: List[StatusUpdate] = []
    done: List[TurnCompleted] = []
    async for evt in orch.run_turn(history):
        if isinstance(evt, StatusUpdate):
            statuses.append(evt)
        elif isinstance(evt, TurnCompleted):
            done.append(evt)
    assert len(done) == 1
    return statuses, done[0], history


def _assert_persisted_not_in_memory(note: str, done: TurnCompleted, history: List[ChatMessage]) -> None:
    # The note survives TurnCompleted so the UI can keep it after the live status clears...
    assert done.notices == [note]
    # ...but stays out of the reply text and the history sent back to the model.
    assert note not in done.final_text
    assert all(note not in (m.content or "") for m in history)


def test_has_unrepaired_tool_call() -> None:
    assert _has_unrepaired_tool_call("<tool_call>{name: </tool_call>")
    assert not _has_unrepaired_tool_call('<tool_call>{"name": "x",}</tool_call>')
    assert not _has_unrepaired_tool_call("plain text")


@pytest.mark.asyncio
async def test_repair_fallback_emits_recovery_note_once() -> None:
    orch = AgentOrchestrator(gateway=_MalformedToolCallModel(), firewall=_StubFirewall(), max_tool_turns=3)
    events, done, history = await _run(orch)
    statuses = [e.status for e in events]
    assert statuses.count(TOOL_CALL_REPAIR_FALLBACK_NOTE) == 1
    assert all(e.notice for e in events if e.status == TOOL_CALL_REPAIR_FALLBACK_NOTE)
    assert "larger/cloud model" in TOOL_CALL_REPAIR_FALLBACK_NOTE
    assert TOOL_TURN_LIMIT_NOTE not in statuses
    _assert_persisted_not_in_memory(TOOL_CALL_REPAIR_FALLBACK_NOTE, done, history)


@pytest.mark.asyncio
async def test_max_tool_turns_emits_recovery_note() -> None:
    orch = AgentOrchestrator(gateway=_InfiniteToolModel(), firewall=_StubFirewall(), max_tool_turns=2)
    events, done, history = await _run(orch)
    statuses = [e.status for e in events]
    assert statuses.count(TOOL_TURN_LIMIT_NOTE) == 1
    assert all(e.notice for e in events if e.status == TOOL_TURN_LIMIT_NOTE)
    assert not any(e.notice for e in events if e.status == "Finalizing response...")
    assert statuses.index("Finalizing response...") < statuses.index(TOOL_TURN_LIMIT_NOTE)
    assert "narrower prompt" in TOOL_TURN_LIMIT_NOTE
    assert TOOL_CALL_REPAIR_FALLBACK_NOTE not in statuses
    _assert_persisted_not_in_memory(TOOL_TURN_LIMIT_NOTE, done, history)


@pytest.mark.asyncio
async def test_clean_turn_has_no_notices() -> None:
    class _PlainModel:
        async def stream_chat(self, history, tools=None, **kwargs):
            yield ChatChunk(text_delta="All good.")
            yield ChatChunk(is_finished=True, finish_reason="stop")

    orch = AgentOrchestrator(gateway=_PlainModel(), firewall=_StubFirewall(), max_tool_turns=3)
    events, done, _ = await _run(orch)
    assert done.notices == []
    assert not any(e.notice for e in events)
