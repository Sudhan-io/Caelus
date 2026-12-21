"""Regression tests for deterministic 'remember that X' saving across all roles/companions."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.agent.orchestrator import TokenChunk, TurnCompleted
from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy


def _make_cfg(tmp_path: Path) -> CaelusConfig:
    ws = tmp_path / "ws"
    dd = tmp_path / "data"
    ws.mkdir(exist_ok=True)
    dd.mkdir(exist_ok=True)
    return CaelusConfig(
        workspace_root=ws,
        data_dir=dd,
        local_model="qwen3.5:4b",
        gateway_policy="local_only",
        memory=MemoryConfig(db_path=str(dd / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("role_id", ["companion", "scholar", "architect", "advisor"])
@pytest.mark.parametrize("companion_id", ["satura", "thena", "luna", "orbita"])
async def test_remember_that_saves_without_llm_and_recalls_after_restart(
    tmp_path: Path,
    role_id: str,
    companion_id: str,
) -> None:
    cfg = _make_cfg(tmp_path)
    gw = MagicMock(spec=ModelGateway)
    gw.policy = RoutingPolicy.LOCAL_ONLY
    gw.ollama = MagicMock(model="qwen3.5:4b")
    gw.openrouter = MagicMock(model="gemini-2.5-flash")
    gw.stream_chat = AsyncMock(side_effect=AssertionError("LLM must NOT be called for explicit 'remember that'"))

    svc1 = CaelusCoreService(cfg=cfg, gateway=gw, enforce_mutex=False)
    await svc1.start()
    try:
        chunks = []
        completed = []
        async for evt in svc1.dispatch_turn(
            prompt="remember that my favourite colour is green",
            session_id=f"sess-save-{role_id}-{companion_id}",
            role_id=role_id,
            companion_id=companion_id,
        ):
            if isinstance(evt, TokenChunk):
                chunks.append(evt.text)
            elif isinstance(evt, TurnCompleted):
                completed.append(evt)

        reply = "".join(chunks).strip()
        assert "saved" in reply.lower() or "remember" in reply.lower(), f"Expected confirmation, got: {reply!r}"
        assert "green" in reply.lower()
        assert len(completed) == 1
        assert completed[0].tool_calls_executed == 0
        gw.stream_chat.assert_not_called()
    finally:
        await svc1.stop()

    # Restart a fresh service instance and recall in a brand-new session
    svc2 = CaelusCoreService(cfg=cfg, gateway=gw, enforce_mutex=False)
    await svc2.start()
    try:
        assert svc2.retriever is not None
        hits = await svc2.retriever.retrieve("favourite colour", limit=5, session_id="brand-new-session")
        assert any("my favourite colour is green" in h.content.lower() for h in hits), (
            f"Expected saved fact after restart, got: {[h.content for h in hits]}"
        )
    finally:
        await svc2.stop()


@pytest.mark.asyncio
async def test_remember_questions_are_not_short_circuited(tmp_path: Path) -> None:
    from caelus.core.service import _extract_explicit_remember_statement

    assert _extract_explicit_remember_statement("remember that my favourite colour is green") == "my favourite colour is green"
    assert _extract_explicit_remember_statement("Please remember that I drink black coffee.") == "I drink black coffee"
    assert _extract_explicit_remember_statement("don't forget that my meeting is at 4pm") == "my meeting is at 4pm"
    assert _extract_explicit_remember_statement("Do you remember my favourite colour?") is None
    assert _extract_explicit_remember_statement("remember when we talked yesterday?") is None
    assert _extract_explicit_remember_statement("what do you remember about me?") is None
