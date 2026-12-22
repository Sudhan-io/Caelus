"""Fail-first tests for Step 1 (companion chat style rule) and Step 3 (strict small-talk gating)."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.agent.orchestrator import TokenChunk, TurnCompleted
from caelus.companions.personality import get_companion
from caelus.companions.roles import (
    ADVISOR_ROLE,
    ARCHITECT_ROLE,
    COMPANION_ROLE,
    SCHOLAR_ROLE,
    compose_system_prompt,
)
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import RoutingPolicy
from caelus.security.firewall import ExecutionFirewall, classify_tool_intent
from caelus.types import ChatMessage, Role


# ---------------------------------------------------------------------------
# Step 1: Companion chat-style rule in roles.py
# ---------------------------------------------------------------------------


def test_companion_role_includes_chat_style_rule() -> None:
    prompt = compose_system_prompt(get_companion("satura"), COMPANION_ROLE)
    low = prompt.lower()
    assert "2-4" in low or "2–4" in low
    assert "sentences" in low
    assert "markdown" in low
    assert "list" in low
    assert "remembered" in low
    assert "max permission tier:" not in low
    assert "delegation allowed:" not in low


@pytest.mark.parametrize("role", [SCHOLAR_ROLE, ARCHITECT_ROLE, ADVISOR_ROLE])
def test_non_companion_roles_keep_policy_footer_and_no_chat_cap(role) -> None:
    prompt = compose_system_prompt(get_companion("satura"), role)
    assert "Max permission tier:" in prompt
    assert "Delegation allowed:" in prompt
    assert "2-4 natural sentences" not in prompt.lower()
    assert "2–4 natural sentences" not in prompt.lower()


# ---------------------------------------------------------------------------
# Step 3: Strict whole-message small-talk rule
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "hi",
        "hi there",
        "hello",
        "hey!",
        "good morning",
        "thanks",
        "thank you",
        "ok",
        "bye",
        "how are you?",
        "what's up",
        "what is 17 plus 26?",
        "17 + 26",
        "what's 100 divided by 4",
        "what's your name?",
        "who are you?",
        "your name",
    ],
)
def test_strict_small_talk_positive(query: str) -> None:
    from caelus.security.firewall import is_strict_small_talk

    assert is_strict_small_talk(query) is True
    assert CaelusCoreService._is_trivial_greeting(query) is True
    assert classify_tool_intent(query, role_id="companion") == "chat"


@pytest.mark.parametrize(
    "query",
    [
        "",
        "   ",
        "hey, open Notepad",
        "hey, create a file called a.txt with hi",
        "hi write a note about my day",
        "hello search my vault for taxes",
        "thanks run the tests now",
        "ok find my config file",
        "hi send an email to Bob",
        "hey save this link",
        "hi delete temp.txt",
        "hello read notes.md",
        "hey launch Chrome",
        "hi browse wikipedia",
        "what is 17 plus 26 and save it to a file",
        "who are you and search my notes",
        "remember that my favourite colour is green",
        "how are you doing with the refactor",
        "check foo.py",
    ],
)
def test_strict_small_talk_negative_keeps_retrieval_and_tools(query: str) -> None:
    from caelus.security.firewall import is_strict_small_talk

    assert is_strict_small_talk(query) is False
    assert CaelusCoreService._is_trivial_greeting(query) is False
    if query.strip():
        assert classify_tool_intent(query, role_id="companion") != "chat"


def test_action_messages_keep_tools_while_small_talk_drops_them() -> None:
    fw = ExecutionFirewall()

    for action_msg in ("hey, open Notepad", "hey, create a file called a.txt with hi"):
        intent = classify_tool_intent(action_msg, role_id="companion")
        tools = fw.get_tool_definitions(session_id="s1", role_id="companion", task_intent=intent)
        assert intent != "chat", f"Expected non-chat intent for {action_msg!r}"
        assert len(tools) > 0, f"Expected tools kept for {action_msg!r}"

    for chat_msg in ("hi there", "what is 17 plus 26?", "what's your name?"):
        intent = classify_tool_intent(chat_msg, role_id="companion")
        tools = fw.get_tool_definitions(session_id="s1", role_id="companion", task_intent=intent)
        assert intent == "chat", f"Expected chat intent for {chat_msg!r}"
        assert tools == [], f"Expected zero tools for {chat_msg!r}"


# ---------------------------------------------------------------------------
# Integration: dispatch_turn skips retrieval/skills on strict small talk,
# still saves "remember that my favourite colour is green"
# ---------------------------------------------------------------------------


def _make_service(tmp_path):
    cfg = SimpleNamespace(
        data_dir=tmp_path,
        workspace_root=tmp_path,
        user_name="",
        enable_tools_in_chat=True,
        allow_cloud_fallback=False,
        allow_cloud_vision=False,
        allow_cloud_vault=False,
        gateway_policy=RoutingPolicy.LOCAL_ONLY.value,
        companion=SimpleNamespace(
            active_companion="satura",
            active_role="companion",
            personality_growth_enabled=False,
        ),
        inference=SimpleNamespace(temperature=0.2, max_tokens=256),
        routing=SimpleNamespace(default_policy=RoutingPolicy.LOCAL_ONLY.value),
    )
    gw = MagicMock()
    gw.policy = RoutingPolicy.LOCAL_ONLY
    gw.ollama = None
    gw.openrouter = None
    gw.last_phase_timings = {}
    gw.cost_ledger = MagicMock()
    gw.resource_governor = MagicMock()
    gw.classify_task_tier = MagicMock(return_value="local")
    fw = ExecutionFirewall()
    mem = MagicMock()
    mem.load_session = AsyncMock(return_value=[])
    mem.save_session = AsyncMock(return_value=None)
    mem.clear_session = AsyncMock(return_value=None)
    mem.close = MagicMock(return_value=None)
    mem.get_session_role = AsyncMock(return_value=None)
    mem.async_list_recent_memories = AsyncMock(return_value=[])

    svc = CaelusCoreService(
        cfg=cfg,
        gateway=gw,
        firewall=fw,
        audit_ledger=fw.audit_ledger,
        memory_store=mem,
        enforce_mutex=False,
        safe_mode=True,
    )
    svc._running = True
    svc.retriever = MagicMock()
    svc.retriever.retrieve = AsyncMock(return_value=[])
    svc.compactor = None
    svc.critique_gate = None
    svc.graph_rag = None
    svc.memory_extractor = MagicMock()
    svc.memory_extractor.extract_and_store = AsyncMock(return_value=[])
    svc.core_scratchpad = None
    svc.skill_markdown_registry = MagicMock()
    svc.skill_markdown_registry.build_index_prompt.return_value = "SKILL_INDEX_BLOCK"
    svc.skill_markdown_registry.build_matched_prompt.return_value = "MATCHED_SKILL_BLOCK"

    captured = {}

    async def _fake_run_turn(history, session_id="default", **kwargs):
        captured["history"] = list(history)
        captured["tools"] = list(kwargs.get("tools") or [])
        history.append(ChatMessage(role=Role.ASSISTANT, content="ok"))
        yield TokenChunk(text="ok")
        yield TurnCompleted(final_text="ok", tool_calls_executed=0, turn_counter=1, model="fake")

    orch = MagicMock()
    orch.run_turn = _fake_run_turn
    orch.last_phase_timings = {}
    svc.orchestrator = orch
    return svc, captured


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["hi there", "what is 17 plus 26?", "what's your name?"])
async def test_dispatch_turn_small_talk_skips_retrieval_tools_and_skill_blocks(tmp_path, msg: str) -> None:
    svc, captured = _make_service(tmp_path)
    async for _ in svc.dispatch_turn(msg, session_id="st1"):
        pass
    svc.retriever.retrieve.assert_not_awaited()
    assert captured["tools"] == []
    sys_msg = captured["history"][0].content
    assert "SKILL_INDEX_BLOCK" not in sys_msg
    assert "clarifying question before using any tool" not in sys_msg.lower()
    user_msg = captured["history"][-2].content
    assert "MATCHED_SKILL_BLOCK" not in str(user_msg)


@pytest.mark.asyncio
async def test_dispatch_turn_remember_that_still_saves(tmp_path) -> None:
    svc, _ = _make_service(tmp_path)
    chunks = []
    async for ev in svc.dispatch_turn("remember that my favourite colour is green", session_id="rem1"):
        if isinstance(ev, TokenChunk):
            chunks.append(ev.text)
    svc.memory_extractor.extract_and_store.assert_awaited_once()
    reply = "".join(chunks).lower()
    assert "saved" in reply
    assert "favourite colour is green" in reply
