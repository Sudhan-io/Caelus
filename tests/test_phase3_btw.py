"""Tests for Phase 3 ephemeral /btw isolation, ToolSearch unwrapping, and StopHook."""

from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TokenChunk, TurnCompleted
from caelus.config import CaelusConfig, MemoryConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatChunk, ChatMessage, Role


class _ScriptedGateway(ModelGateway):
    def __init__(self, replies: List[str]) -> None:
        self._replies = list(replies)
        self.seen_histories: List[List[ChatMessage]] = []
        self.policy = RoutingPolicy.LOCAL_ONLY
        self.ollama = None
        self.openrouter = None

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[ChatChunk]:
        self.seen_histories.append([m.model_copy(deep=True) for m in messages])
        txt = self._replies.pop(0) if self._replies else "ok"
        yield ChatChunk(text_delta=txt)
        yield ChatChunk(finish_reason="stop")


@pytest.mark.asyncio
async def test_ephemeral_btw_reads_session_without_polluting_sqlite_or_history(tmp_path: Path):
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "btw.db"), fts_enabled=True, embedding_enabled=False),
    )
    store = SQLiteMemoryStore(cfg.memory)
    gw = _ScriptedGateway(["Main reply", "Side /btw reply"])
    svc = CaelusCoreService(
        cfg=cfg,
        gateway=gw,
        memory_store=store,
        user_sid="S-1-5-21-test-btw-001",
        enforce_mutex=False,
    )
    await svc.start()
    try:
        async for _ in svc.dispatch_turn("Main question", session_id="s-main"):
            pass
        assert len(svc._session_histories["s-main"]) == 3  # system, user, assistant

        btw_events = []
        async for ev in svc.dispatch_turn("Quick side question", session_id="s-main", ephemeral=True, companion_id="luna"):
            btw_events.append(ev)

        assert any(isinstance(e, TurnCompleted) and e.final_text == "Side /btw reply" for e in btw_events)
        # Main session history and active companion remain untouched
        assert len(svc._session_histories["s-main"]) == 3
        assert svc.active_companion_id == "satura"
        reloaded = await store.load_session("s-main")
        assert len(reloaded) == 3
    finally:
        await svc.stop()
        store.close()


@pytest.mark.asyncio
async def test_deferred_tool_unwrap_enforces_inner_policy_and_blocks_nesting(tmp_path: Path):
    fw = ExecutionFirewall(workspace_root=tmp_path)
    calls = 0

    async def approve(req: ApprovalRequest) -> ApprovalResponse:
        nonlocal calls
        calls += 1
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    fw.approval_manager.register_handler(approve)

    # Nested call_deferred_tool -> call_deferred_tool must be blocked
    with pytest.raises(PermissionDeniedError):
        await fw.execute_tool(
            "call_deferred_tool",
            {"tool_name": "call_deferred_tool", "arguments": {"tool_name": "read_file", "arguments": {}}},
        )

    # Unwrapped write_file triggers Tier 2 approval and executes on inner path
    target = tmp_path / "deferred.txt"
    res = await fw.execute_tool(
        "call_deferred_tool",
        {"tool_name": "write_file", "arguments": {"path": str(target), "content": "ok-deferred"}},
    )
    assert calls == 1
    assert "ok-deferred" in target.read_text(encoding="utf-8")
    assert "deferred.txt" in res

    # tool_search discovers tools by keyword
    found = await fw.execute_tool("tool_search", {"query": "edit"})
    assert any(item["name"] == "edit_file" for item in found)


@pytest.mark.asyncio
async def test_orchestrator_stop_hook_respects_max_tool_turns():
    gw = _ScriptedGateway(["Draft 1", "Final verified"])
    hook_calls = 0

    def hook(reply: str, _tools_exec: int) -> Optional[str]:
        nonlocal hook_calls
        hook_calls += 1
        if hook_calls == 1:
            return "Please verify your answer."
        return None

    orch = AgentOrchestrator(gateway=gw, max_tool_turns=4, stop_hook=hook)
    events = [ev async for ev in orch.run_turn([ChatMessage(role=Role.USER, content="hi")])]
    completed = [e for e in events if isinstance(e, TurnCompleted)]
    assert len(completed) == 1
    assert completed[0].final_text == "Final verified"
    assert hook_calls == 2
