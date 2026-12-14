"""Tests for clean max_tool_turns exit with final no-tools prompt and empty fallback summary."""

from __future__ import annotations

from typing import Any, AsyncIterator, Dict, List

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TurnCompleted
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall, ToolDefinition


class _InfiniteToolModel:
    def __init__(self, final_answer: str = "Here is what I found and what remains.") -> None:
        self.final_answer = final_answer
        self.calls: List[Dict[str, Any]] = []

    async def stream_chat(
        self,
        history: List[ChatMessage],
        tools: List[ToolDefinition] | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatChunk]:
        self.calls.append({"tools": tools, "last_user": history[-1].content if history else ""})
        if tools:
            n = len(self.calls)
            yield ChatChunk(
                tool_call_delta=ToolCall(id=f"c{n}", name="list_directory", arguments='{"path": "."}')
            )
            yield ChatChunk(is_finished=True, finish_reason="tool_calls")
            return
        if self.final_answer:
            yield ChatChunk(text_delta=self.final_answer)
        yield ChatChunk(is_finished=True, finish_reason="stop")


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
        return "['a.txt', 'b.txt']"


@pytest.mark.asyncio
async def test_max_tool_turns_prompts_no_tools_final_answer() -> None:
    gw = _InfiniteToolModel(final_answer="Found a.txt and b.txt; could not finish reading.")
    orch = AgentOrchestrator(gateway=gw, firewall=_StubFirewall(), max_tool_turns=2)
    history = [ChatMessage(role=Role.USER, content="Inspect workspace")]

    final_evt = None
    async for evt in orch.run_turn(history):
        if isinstance(evt, TurnCompleted):
            final_evt = evt

    assert final_evt is not None
    assert len(gw.calls) == 3
    assert gw.calls[-1]["tools"] is None
    assert gw.calls[-1]["last_user"] == "Answer now using the tool results above and say what you could not complete."
    assert "Found a.txt and b.txt" in final_evt.final_text


@pytest.mark.asyncio
async def test_max_tool_turns_empty_final_returns_tool_summary() -> None:
    gw = _InfiniteToolModel(final_answer="")
    orch = AgentOrchestrator(gateway=gw, firewall=_StubFirewall(), max_tool_turns=2)
    history = [ChatMessage(role=Role.USER, content="Inspect workspace")]

    final_evt = None
    async for evt in orch.run_turn(history):
        if isinstance(evt, TurnCompleted):
            final_evt = evt

    assert final_evt is not None
    assert len(gw.calls) == 3
    assert gw.calls[-1]["tools"] is None
    assert "Reached max tool turns. Tool call summary:" in final_evt.final_text
    assert "list_directory -> ok:" in final_evt.final_text
