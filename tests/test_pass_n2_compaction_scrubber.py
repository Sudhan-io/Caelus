"""Offline tests for Pass N2: atomic turns, Gemini turn order, mid-turn persist=False, cloud ctx, and log scrubber."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, CancellationToken
from caelus.config import MemoryConfig
from caelus.gateway.router import RoutingPolicy
from caelus.memory.context_compactor import ContextCompactor, group_messages_into_turns
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.log_scrubber import scrub_secrets_from_string, scrub_secrets_recursive
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall


# ==============================================================================
# 1. Atomic Turn Grouping & Gemini Turn-Order Safety
# ==============================================================================


def test_group_messages_into_turns_keeps_user_and_tool_exchange_atomic() -> None:
    tc1 = ToolCall(id="tc-1", name="read_file", arguments='{"path": "a.py"}')
    tc2 = ToolCall(id="tc-2", name="write_file", arguments='{"path": "b.py"}')
    msgs = [
        ChatMessage(role=Role.USER, content="Turn 1"),
        ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc1]),
        ChatMessage(role=Role.TOOL, content="contents of a.py", tool_call_id="tc-1"),
        ChatMessage(role=Role.ASSISTANT, content="Done turn 1"),
        ChatMessage(role=Role.USER, content="Turn 2"),
        ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc2]),
        ChatMessage(role=Role.TOOL, content="wrote b.py", tool_call_id="tc-2"),
    ]
    turns = group_messages_into_turns(msgs)
    assert len(turns) == 2
    assert [m.role for m in turns[0]] == [Role.USER, Role.ASSISTANT, Role.TOOL, Role.ASSISTANT]
    assert [m.role for m in turns[1]] == [Role.USER, Role.ASSISTANT, Role.TOOL]

    # Leading non-USER messages remain grouped as an initial group rather than dropped
    leading = [
        ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc1]),
        ChatMessage(role=Role.TOOL, content="orphan", tool_call_id="tc-1"),
        ChatMessage(role=Role.USER, content="Actual start"),
        ChatMessage(role=Role.ASSISTANT, content="Reply"),
    ]
    leading_turns = group_messages_into_turns(leading)
    assert len(leading_turns) == 2
    assert [m.role for m in leading_turns[0]] == [Role.ASSISTANT, Role.TOOL]
    assert [m.role for m in leading_turns[1]] == [Role.USER, Role.ASSISTANT]


@pytest.mark.asyncio
async def test_compactor_never_emits_orphaned_tool_prefix_after_system(tmp_path: Path) -> None:
    cfg = MemoryConfig(db_path=str(tmp_path / "gemini_order.db"), context_token_budget=120)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store, cfg)
    try:
        tc1 = ToolCall(id="tc-1", name="read_file", arguments='{"path": "alpha.py"}')
        tc2 = ToolCall(id="tc-2", name="read_file", arguments='{"path": "beta.py"}')
        multi_turn = [
            ChatMessage(role=Role.SYSTEM, content="System prompt"),
            ChatMessage(role=Role.USER, content="First long request " * 10),
            ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc1]),
            ChatMessage(role=Role.TOOL, content="alpha output " * 12, tool_call_id="tc-1"),
            ChatMessage(role=Role.ASSISTANT, content="First reply " * 10),
            ChatMessage(role=Role.USER, content="Second request"),
            ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc2]),
            ChatMessage(role=Role.TOOL, content="beta ok", tool_call_id="tc-2"),
        ]
        # Tiny budget so summary_msg cannot fit either
        compacted, pruned = await compactor.compact(multi_turn, budget_override=40, session_id="s-order")
        assert pruned > 0
        non_sys = [m for m in compacted if m.role != Role.SYSTEM]
        assert non_sys, "Expected latest user turn to remain"
        assert non_sys[0].role == Role.USER
        assert not (non_sys[0].role == Role.ASSISTANT and non_sys[0].tool_calls)
        assert non_sys[0].role != Role.TOOL

        # Synthetic input starting with orphaned assistant(tool_calls)/tool prefix (both tight and roomy budgets)
        synthetic = [
            ChatMessage(role=Role.SYSTEM, content="Sys"),
            ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc1]),
            ChatMessage(role=Role.TOOL, content="stale output", tool_call_id="tc-1"),
            ChatMessage(role=Role.USER, content="Fresh user turn"),
            ChatMessage(role=Role.ASSISTANT, content="Fresh reply"),
        ]
        for budget in (30, 500):
            proj, _ = await compactor.compact(synthetic, budget_override=budget, session_id="s-synth")
            proj_non_sys = [m for m in proj if m.role != Role.SYSTEM]
            assert proj_non_sys[0].role == Role.USER
            assert proj_non_sys[0].content == "Fresh user turn"
            assert all(m.role != Role.TOOL for m in proj_non_sys)

        # Synthetic input with ONLY orphaned tool exchange and no user turn strips to [SYSTEM]
        only_orphan = [
            ChatMessage(role=Role.SYSTEM, content="Sys"),
            ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc1]),
            ChatMessage(role=Role.TOOL, content="stale output", tool_call_id="tc-1"),
        ]
        proj_orphan, _ = await compactor.compact(only_orphan, budget_override=200)
        assert [m.role for m in proj_orphan] == [Role.SYSTEM]
    finally:
        store.close()


# ==============================================================================
# 2. persist=False Mid-Turn Compaction & Zero Archive Leak on Cancel
# ==============================================================================


@pytest.mark.asyncio
async def test_compactor_persist_false_skips_all_sqlite_writes(tmp_path: Path) -> None:
    cfg = MemoryConfig(db_path=str(tmp_path / "no_persist.db"), context_token_budget=120)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store, cfg)
    spy_store = SimpleNamespace(
        load_session_summary=AsyncMock(return_value=None),
        save_session_summary=AsyncMock(),
        store_batch=AsyncMock(),
        store=AsyncMock(),
    )
    spy_compactor = ContextCompactor(spy_store, cfg)
    try:
        msgs = [
            ChatMessage(role=Role.SYSTEM, content="System"),
            ChatMessage(role=Role.USER, content="Older alpha question " * 12),
            ChatMessage(role=Role.ASSISTANT, content="Older alpha answer " * 12),
            ChatMessage(role=Role.USER, content="Current user question"),
        ]
        proj_spy, pruned_spy = await spy_compactor.compact(
            msgs, budget_override=60, session_id="s-mem", persist=False
        )
        assert pruned_spy > 0
        assert proj_spy[0].role == Role.SYSTEM
        assert proj_spy[-1].content == "Current user question"
        spy_store.save_session_summary.assert_not_awaited()
        spy_store.store_batch.assert_not_awaited()
        spy_store.store.assert_not_awaited()

        _, pruned_real = await compactor.compact(
            msgs, budget_override=60, session_id="s-real-mem", persist=False
        )
        assert pruned_real > 0
        assert await store.get_all() == []
        assert await store.load_session_summary("s-real-mem") is None
    finally:
        store.close()


@pytest.mark.asyncio
async def test_orchestrator_mid_loop_compaction_passes_persist_false_and_cancel_writes_nothing(
    tmp_path: Path,
) -> None:
    cfg = MemoryConfig(db_path=str(tmp_path / "mid_loop_cancel.db"), context_token_budget=220)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store, cfg)
    recorded_kwargs: List[Dict[str, Any]] = []
    pruned_counts: List[int] = []
    orig_compact = compactor.compact

    async def spy_compact(messages: List[ChatMessage], **kwargs: Any):
        recorded_kwargs.append(dict(kwargs))
        res, pruned = await orig_compact(messages, **kwargs)
        pruned_counts.append(pruned)
        return res, pruned

    compactor.compact = spy_compact  # type: ignore[method-assign]
    cancel_token = CancellationToken()

    class ModerateFirewall:
        def get_tool_definitions(self, **_kwargs: Any) -> List[Dict[str, Any]]:
            return [{"name": "inspect_big", "description": "big", "parameters": {"type": "object", "properties": {}}}]

        async def execute_tool(self, **_kwargs: Any) -> str:
            # <= 512 chars so _truncate_newest_tool_output returns False and escalates to compactor.compact().
            return "Y" * 400

    class TwoCallCancelGateway:
        def __init__(self) -> None:
            self.calls = 0

        async def stream_chat(self, _msgs: List[ChatMessage], tools: Any = None, **_kw: Any):
            self.calls += 1
            if self.calls == 1:
                yield ChatChunk(tool_call_delta=ToolCall(id="tc-a", name="inspect_big", arguments='{"n": 1}'))
                yield ChatChunk(tool_call_delta=ToolCall(id="tc-b", name="inspect_big", arguments='{"n": 2}'))
            else:
                cancel_token.cancel("Ctrl+Alt+Esc")
                yield ChatChunk(text_delta="never")

    try:
        orch = AgentOrchestrator(
            gateway=TwoCallCancelGateway(),
            firewall=ModerateFirewall(),
            compactor=compactor,
        )
        # Turn-start history fits under dynamic_budget (~180 after tool schema tokens);
        # two tool results push working_history over budget mid-loop, pruning the earlier turn in memory.
        history = [
            ChatMessage(role=Role.SYSTEM, content="Sys"),
            ChatMessage(role=Role.USER, content="Earlier turn question about setup"),
            ChatMessage(role=Role.ASSISTANT, content="Earlier turn answer about setup"),
            ChatMessage(role=Role.USER, content="Do two calls"),
        ]
        events = [
            e async for e in orch.run_turn(history, session_id="s-cancel-mid", cancellation_token=cancel_token)
        ]
        assert any(type(e).__name__ == "TurnCancelled" for e in events)
        assert len(recorded_kwargs) >= 2, f"Expected mid-loop compact() call, got {recorded_kwargs}"
        assert all(kw.get("persist") is False for kw in recorded_kwargs[1:])
        assert any(p > 0 for p in pruned_counts[1:]), f"Expected mid-loop pruning, got {pruned_counts}"
        assert await store.get_all() == []
        assert await store.load_session_summary("s-cancel-mid") is None
    finally:
        store.close()


@pytest.mark.asyncio
async def test_orchestrator_handles_legacy_compactor_without_persist_param() -> None:
    seen: List[int] = []

    class LegacyCompactor:
        def compute_dynamic_budget(self, model_num_ctx: Optional[int] = None, tool_schema_tokens: int = 0) -> int:
            return 100

        def micro_compact(self, messages: List[ChatMessage]) -> List[ChatMessage]:
            return messages

        async def compact(self, messages: List[ChatMessage]):
            seen.append(len(messages))
            return messages, 0

    class OneShotGateway:
        async def stream_chat(self, _msgs: List[ChatMessage], tools: Any = None, **_kw: Any):
            yield ChatChunk(text_delta="ok")

    orch = AgentOrchestrator(gateway=OneShotGateway(), firewall=None, compactor=LegacyCompactor())
    events = [e async for e in orch.run_turn([ChatMessage(role=Role.USER, content="hi")], session_id="legacy")]
    assert seen == [1]
    assert any(type(e).__name__ == "TurnCompleted" for e in events)


# ==============================================================================
# 3. Cloud Context Budget Selection in auto_fallback
# ==============================================================================


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("policy", "task_tier", "requires_key", "api_key", "expected_ctx"),
    [
        (RoutingPolicy.AUTO_FALLBACK, "cloud", True, "sk-test-cloud-key", 128_000),
        (RoutingPolicy.AUTO_FALLBACK, "cloud", False, "", 128_000),
        (RoutingPolicy.AUTO_FALLBACK, "cloud", True, "", 2048),
        (RoutingPolicy.AUTO_FALLBACK, "local", True, "sk-test-cloud-key", 2048),
        (RoutingPolicy.LOCAL_ONLY, "cloud", True, "sk-test-cloud-key", 2048),
        (RoutingPolicy.CLOUD_ONLY, "local", True, "", 128_000),
    ],
)
async def test_orchestrator_selects_cloud_context_window_when_routing_cloud(
    policy: RoutingPolicy,
    task_tier: str,
    requires_key: bool,
    api_key: str,
    expected_ctx: int,
) -> None:
    captured_ctx: List[Optional[int]] = []

    class RecordingCompactor:
        def compute_dynamic_budget(self, model_num_ctx: Optional[int] = None, tool_schema_tokens: int = 0) -> int:
            captured_ctx.append(model_num_ctx)
            return max(256, (model_num_ctx or 4096) - 1024 - tool_schema_tokens)

        async def compact(
            self,
            messages: List[ChatMessage],
            session_id: Optional[str] = None,
            model_num_ctx: Optional[int] = None,
            tool_schema_tokens: int = 0,
            persist: bool = True,
        ):
            captured_ctx.append(model_num_ctx)
            return messages, 0

    class FakeGovernor:
        def get_effective_num_ctx(self, **_kw: Any) -> int:
            # Clamp local turns to 2048; cloud turns must never be clamped by local governor
            return 2048

    class FakeGateway:
        def __init__(self) -> None:
            self.policy = policy
            self.task_tier = task_tier
            self.ollama = SimpleNamespace(
                base_url="http://localhost:11434",
                model="qwen3:4b",
                inference_config=SimpleNamespace(num_ctx=4096),
            )
            self.openrouter = SimpleNamespace(
                context_window=128_000,
                requires_api_key=requires_key,
                api_key=api_key,
            )
            self.resource_governor = FakeGovernor()

        async def stream_chat(self, _msgs: List[ChatMessage], tools: Any = None, **_kw: Any):
            yield ChatChunk(text_delta="ok")

    orch = AgentOrchestrator(gateway=FakeGateway(), firewall=None, compactor=RecordingCompactor())
    _ = [e async for e in orch.run_turn([ChatMessage(role=Role.USER, content="refactor")], session_id="s-ctx")]
    assert captured_ctx == [expected_ctx, expected_ctx]


# ==============================================================================
# 4. Log Scrubber Precision
# ==============================================================================


def test_log_scrubber_preserves_numeric_codes_and_redacts_credential_codes() -> None:
    http_err = '{"error": {"code": 400, "message": "bad"}}'
    assert scrub_secrets_from_string(http_err) == http_err

    for benign in (
        "code=429",
        "status_code=500",
        "exit_code=1",
        "error_code: 0",
        "error_code=-1",
        "http_code=200",
    ):
        assert scrub_secrets_from_string(benign) == benign

    secrets = [
        ("auth_code=secret123456", "secret123456"),
        ("auth_code=1234", "1234"),
        ("otp_code=123456", "123456"),
        ("passcode=4321", "4321"),
        ("verification_code=999999", "999999"),
        ("access_code=7777", "7777"),
        ("backup_code=11111", "11111"),
        ("recovery_code=22222", "22222"),
        ("totp_code=654321", "654321"),
        ("invite_code=12345", "12345"),
        ("reset_code=98765", "98765"),
        ("secret_code=1234", "1234"),
        ("https://example.com/cb?code=oauth_secret_xyz&state=1", "oauth_secret_xyz"),
        ('{"code": "my_secret_code"}', "my_secret_code"),
        ('{"code": "400"}', '"400"'),
        ("code=123456", "123456"),
        ("api_key=" + "AIzaSy" + "123456789012345678901234567890123", "AIzaSy" + "123456789012345678901234567890123"),
    ]
    for raw, leaked in secrets:
        scrubbed = scrub_secrets_from_string(raw)
        assert leaked not in scrubbed, f"{leaked!r} leaked in {scrubbed!r}"
        assert "REDACTED" in scrubbed


def test_log_scrubber_recursive_preserves_numeric_token_metrics_only() -> None:
    payload = {
        "prompt_tokens": 1758,
        "completion_tokens": 25,
        "total_tokens": 1783,
        "cached_tokens": 100.0,
        "tokens": True,
        "api_token": "secret",
        "prompt_tokens_leak": "x",
        "nested": {"prompt_tokens": "sk-secret1234567890abcd"},
    }
    scrubbed = scrub_secrets_recursive(payload)
    assert scrubbed["prompt_tokens"] == 1758
    assert scrubbed["completion_tokens"] == 25
    assert scrubbed["total_tokens"] == 1783
    assert scrubbed["cached_tokens"] == 100.0
    assert scrubbed["tokens"] == "[REDACTED_SECRET]"
    assert scrubbed["api_token"] == "[REDACTED_SECRET]"
    assert scrubbed["prompt_tokens_leak"] == "[REDACTED_SECRET]"
    assert scrubbed["nested"]["prompt_tokens"] == "[REDACTED_SECRET]"
