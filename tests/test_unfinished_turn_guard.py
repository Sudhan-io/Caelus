"""Unit tests for the unfinished-turn continuation guard in AgentOrchestrator."""

from __future__ import annotations

from typing import Any, AsyncIterator, Dict, List

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TurnCompleted
from caelus.types import ChatChunk, ChatMessage, Role


class _SeqGateway:
    """Fake gateway returning a fixed sequence of text replies."""

    def __init__(self, replies: List[str]) -> None:
        self._replies = list(replies)
        self.calls: List[List[Dict[str, str]]] = []

    async def stream_chat(self, history: List[ChatMessage], **kwargs: Any) -> AsyncIterator[ChatChunk]:
        self.calls.append([{"role": m.role.value, "content": str(m.content or "")} for m in history])
        idx = len(self.calls) - 1
        text = self._replies[idx] if idx < len(self._replies) else ""
        if text:
            yield ChatChunk(text_delta=text)
        yield ChatChunk(is_finished=True)


@pytest.mark.asyncio
async def test_s05_r2_announcing_reply_triggers_single_nudge() -> None:
    s05_r2 = "Found markdown files in `docs_sample/`. Let me search within these for Apollo-related content:"
    gw = _SeqGateway([s05_r2, "Apollo budget is $4.2M with lead Dr. Elena Vance."])
    orch = AgentOrchestrator(gateway=gw, firewall=None)
    history = [ChatMessage(role=Role.USER, content="Search my vault for Project Apollo.")]

    final_evt = None
    async for evt in orch.run_turn(history):
        if isinstance(evt, TurnCompleted):
            final_evt = evt

    assert final_evt is not None
    assert len(gw.calls) == 2
    assert gw.calls[1][-1]["role"] == "user"
    assert gw.calls[1][-1]["content"] == "Continue: call the tool or give the final answer."
    assert "4.2M" in final_evt.final_text


@pytest.mark.asyncio
async def test_empty_reply_nudges_once_and_never_loops_more_than_once() -> None:
    gw = _SeqGateway(["", ""])
    orch = AgentOrchestrator(gateway=gw, firewall=None)
    history = [ChatMessage(role=Role.USER, content="Do something")]

    final_evt = None
    async for evt in orch.run_turn(history):
        if isinstance(evt, TurnCompleted):
            final_evt = evt

    assert final_evt is not None
    assert len(gw.calls) == 2
    assert gw.calls[1][-1]["content"] == "Continue: call the tool or give the final answer."


@pytest.mark.asyncio
async def test_normal_reply_does_not_trigger_nudge() -> None:
    gw = _SeqGateway(["Everything is ready."])
    orch = AgentOrchestrator(gateway=gw, firewall=None)
    history = [ChatMessage(role=Role.USER, content="Status?")]

    final_evt = None
    async for evt in orch.run_turn(history):
        if isinstance(evt, TurnCompleted):
            final_evt = evt

    assert final_evt is not None
    assert len(gw.calls) == 1
    assert final_evt.final_text == "Everything is ready."
