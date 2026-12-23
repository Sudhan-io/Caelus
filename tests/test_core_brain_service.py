"""TDD tests for the Service & Companions slice of CAELUS_CORE_BRAIN_PLAN."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.agent.orchestrator import TokenChunk, TurnCompleted
from caelus.companions.personality import extract_interaction_trait
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import RoutingPolicy
from caelus.types import ChatMessage, Role


# ---------------------------------------------------------------------------
# 1. [1.5] _is_trivial_greeting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "query",
    [
        "hi",
        "hello",
        "hey!",
        "yo",
        "sup",
        "good morning",
        "Good evening.",
        "how are you",
        "how are you?",
        "what's up",
        "whats up?",
        "ok",
        "okay",
        "thanks",
        "thank you",
        "bye",
        "cool",
        "nice",
    ],
)
def test_is_trivial_greeting_positive(query: str) -> None:
    assert CaelusCoreService._is_trivial_greeting(query) is True


@pytest.mark.parametrize(
    "query",
    [
        "",
        "   ",
        "hi can you check main.py",
        "good morning team please run pytest",
        "how are you doing with the refactor",
        "whats up with config.py",
        "nice work now fix the bug",
        "search obsidian vault",
        "code",
        "thanks check src/app.py",
    ],
)
def test_is_trivial_greeting_negative(query: str) -> None:
    assert CaelusCoreService._is_trivial_greeting(query) is False


# ---------------------------------------------------------------------------
# 2. [2.3] extract_interaction_trait
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Please keep it short today",
        "Be brief with the summary",
        "Give me a tldr please",
        "Walk me through this step by step",
        "I want a deep dive into the topic",
        "Can you explain in detail how that works",
    ],
)
def test_extract_interaction_trait_explicit_style_recorded(text: str) -> None:
    trait = extract_interaction_trait(text, companion_id="satura")
    assert trait is not None
    assert "Satura" in trait


@pytest.mark.parametrize(
    "text",
    [
        "Fix this code please",
        "Let's design a logo",
        "thanks! that worked",
        "thank you very much",
        "I need to debug my python script",
        "Let's brainstorm an idea for a story",
    ],
)
def test_extract_interaction_trait_ignores_topic_and_praise(text: str) -> None:
    assert extract_interaction_trait(text, companion_id="satura") is None


# ---------------------------------------------------------------------------
# 3. [2.3] Frozen per-session system prompt snapshot cache
# ---------------------------------------------------------------------------


def _make_minimal_service(tmp_path):
    cfg = SimpleNamespace(
        data_dir=tmp_path,
        workspace_root=tmp_path,
        user_name="Tester",
        enable_tools_in_chat=False,
        allow_cloud_fallback=False,
        allow_cloud_vision=False,
        allow_cloud_vault=False,
        gateway_policy=RoutingPolicy.LOCAL_ONLY.value,
        companion=SimpleNamespace(
            active_companion="satura",
            active_role="companion",
            personality_growth_enabled=True,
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
    fw = MagicMock()
    fw.audit_ledger = MagicMock()
    mem = MagicMock()
    mem.load_session = AsyncMock(return_value=[])
    mem.save_session = AsyncMock(return_value=None)
    mem.clear_session = AsyncMock(return_value=None)
    mem.close = MagicMock(return_value=None)
    mem._sync_get_learned_traits = MagicMock(return_value=[])
    mem._sync_set_session_role = MagicMock(return_value=None)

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
    svc.retriever = None
    svc.firewall = None
    svc.compactor = None
    svc.critique_gate = None
    svc.graph_rag = None
    svc.memory_extractor = None
    svc.core_scratchpad = MagicMock()
    svc.core_scratchpad.build_system_envelope.return_value = "ENVELOPE_V1"
    svc.skill_markdown_registry = None

    async def _fake_run_turn(history, session_id="default", **kwargs):
        history.append(ChatMessage(role=Role.ASSISTANT, content="ok"))
        yield TokenChunk(text="ok")
        yield TurnCompleted(final_text="ok", tool_calls_executed=0, turn_counter=1, model="fake")

    orch = MagicMock()
    orch.run_turn = _fake_run_turn
    orch.last_phase_timings = {}
    svc.orchestrator = orch
    return svc


@pytest.mark.asyncio
async def test_session_system_snapshot_freezes_envelope_until_reload(tmp_path) -> None:
    svc = _make_minimal_service(tmp_path)

    # Turn 1 builds and caches snapshot with ENVELOPE_V1
    async for _ in svc.dispatch_turn("first message", session_id="s1"):
        pass
    h1 = svc._session_histories["s1"][0].content
    assert "ENVELOPE_V1" in h1

    # Mid-session scratchpad mutation must NOT alter history[0]
    svc.core_scratchpad.build_system_envelope.return_value = "ENVELOPE_V2"
    async for _ in svc.dispatch_turn("second message", session_id="s1"):
        pass
    h2 = svc._session_histories["s1"][0].content
    assert h2 == h1
    assert "ENVELOPE_V2" not in h2

    # Explicit reload_session_snapshot forces refresh on next turn
    svc.reload_session_snapshot("s1")
    async for _ in svc.dispatch_turn("third message", session_id="s1"):
        pass
    h3 = svc._session_histories["s1"][0].content
    assert "ENVELOPE_V2" in h3


@pytest.mark.asyncio
async def test_session_system_snapshot_refreshes_on_role_change_and_caps_at_64(tmp_path) -> None:
    svc = _make_minimal_service(tmp_path)

    for i in range(70):
        async for _ in svc.dispatch_turn("hi", session_id=f"s{i}"):
            pass
    assert len(svc._session_system_snapshots) <= 64

    svc.core_scratchpad.build_system_envelope.return_value = "ENVELOPE_ROLE_NEW"
    svc.set_active_role("architect", session_id="s69")
    async for _ in svc.dispatch_turn("hi", session_id="s69"):
        pass
    assert "ENVELOPE_ROLE_NEW" in svc._session_histories["s69"][0].content


# ---------------------------------------------------------------------------
# 4. [2.4] Post-turn extraction runs outside the session lock & cancelled on stop
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_turn_extraction_does_not_block_session_lock(tmp_path) -> None:
    svc = _make_minimal_service(tmp_path)
    started = asyncio.Event()
    release = asyncio.Event()

    async def _slow_extract(user_text: str, assistant_text: str, session_id: str):
        started.set()
        await release.wait()
        return []

    svc.memory_extractor = MagicMock()
    svc.memory_extractor.extract_and_store = AsyncMock(side_effect=_slow_extract)

    async for _ in svc.dispatch_turn("first turn message", session_id="bg1"):
        pass

    await asyncio.wait_for(started.wait(), timeout=2.0)
    # Session lock must already be released even though extraction is still blocked
    assert not svc._get_session_lock("bg1").locked()

    # Rapid follow-up turn must complete immediately without waiting for extraction
    async for _ in svc.dispatch_turn("second turn message", session_id="bg1"):
        pass

    # Stopping service cancels background extraction task cleanly
    await svc.stop()
    assert len(svc._bg_extract_tasks) == 0


# ---------------------------------------------------------------------------
# 5. [3.2] Local-4B Lite tool cap helper
# ---------------------------------------------------------------------------


def test_cap_tools_for_local_tier() -> None:
    from caelus.companions.roles import cap_tools_for_local_tier

    tools = [SimpleNamespace(name=f"tool_{i}") for i in range(15)]

    capped = cap_tools_for_local_tier(tools, tier="local")
    assert len(capped) == 8
    assert [t.name for t in capped] == [f"tool_{i}" for i in range(8)]

    uncapped = cap_tools_for_local_tier(tools, tier="cloud")
    assert len(uncapped) == 15

    small = tools[:5]
    assert len(cap_tools_for_local_tier(small, tier="local")) == 5
