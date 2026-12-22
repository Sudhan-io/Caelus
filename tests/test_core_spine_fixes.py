"""Unit tests for Core Spine Stabilization Pass #1."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TokenChunk, TurnCompleted, TurnReset
from caelus.core.service import CaelusCoreService, _ScopedGatewayProxy
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.protocols import ProviderUnavailableError
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall


def _make_fake_config(local_model: str = "qwen2.5:7b-instruct-q4_K_M"):
    return SimpleNamespace(
        local_model=local_model,
        fallback_model="google/gemini-2.5-flash",
        cloud_provider="openrouter",
        cloud_models={},
        ollama_url="http://localhost:11434",
        timeout_seconds=30,
        inference=SimpleNamespace(num_ctx=4096, temperature=0.7, max_tokens=None, keep_alive="5m"),
        allow_cloud_vision=False,
        allow_cloud_vault=False,
        gateway_policy="local_only",
    )


def test_ollama_model_tag_mismatch_falls_back() -> None:
    cfg_mismatch = _make_fake_config("qwen2.5:7b-instruct-q4_K_M")
    with (
        patch("caelus.gateway.router.get_config", return_value=cfg_mismatch),
        patch("caelus.gateway.router.get_installed_ollama_models", return_value=["qwen2.5:3b"]),
        patch("caelus.gateway.router.build_cloud_provider_from_config", return_value=MagicMock()),
    ):
        gw = ModelGateway(policy=RoutingPolicy.LOCAL_ONLY)
    assert gw.ollama.model == "qwen2.5:3b"

    cfg_latest = _make_fake_config("llama3.2")
    with (
        patch("caelus.gateway.router.get_config", return_value=cfg_latest),
        patch("caelus.gateway.router.get_installed_ollama_models", return_value=["llama3.2:latest"]),
        patch("caelus.gateway.router.build_cloud_provider_from_config", return_value=MagicMock()),
    ):
        gw_latest = ModelGateway(policy=RoutingPolicy.LOCAL_ONLY)
    assert gw_latest.ollama.model == "llama3.2"


@pytest.mark.asyncio
async def test_router_emit_notice_bool_does_not_crash_on_cloud_fallback() -> None:
    class _FailingCloud:
        provider_id = "openrouter"
        model = "google/gemini-2.5-flash"
        api_key = "sk-test-key"
        requires_api_key = True

        async def stream_chat(self, *args, **kwargs):
            raise ProviderUnavailableError("Cloud down", provider="openrouter")
            yield  # pragma: no cover

    class _OkLocal:
        model = "qwen3.5:4b"

        async def stream_chat(self, *args, **kwargs):
            yield ChatChunk(text_delta="local fallback ok", model="qwen3.5:4b", finish_reason="stop")

    fallback_calls: list[tuple[str, Exception]] = []
    gw = ModelGateway(
        ollama_provider=_OkLocal(),
        openrouter_provider=_FailingCloud(),
        policy=RoutingPolicy.AUTO_FALLBACK,
        emit_notice=True,
        on_fallback=lambda msg, exc: fallback_calls.append((msg, exc)),
    )
    gw.cloud_retry_backoff_sec = 0.0

    chunks = [
        ch async for ch in gw._stream_chat_with_policy(
            RoutingPolicy.AUTO_FALLBACK,
            [ChatMessage(role=Role.USER, content="refactor module")],
            task_tier="cloud",
        )
    ]
    assert "".join(c.text_delta for c in chunks if c.text_delta) == "local fallback ok"
    assert len(fallback_calls) == 1


def test_scoped_gateway_proxy_forwards_task_tier() -> None:
    captured: dict = {}

    class _FakeModelGateway(ModelGateway):
        def __init__(self) -> None:
            self.ollama = None
            self.openrouter = None
            self.policy = RoutingPolicy.AUTO_FALLBACK

        def _stream_chat_with_policy(self, policy, *args, **kwargs):
            captured["policy"] = policy
            captured.update(kwargs)
            return iter(())

    fake_gw = _FakeModelGateway()
    proxy = _ScopedGatewayProxy(
        fake_gw,
        RoutingPolicy.AUTO_FALLBACK,
        task_tier="cloud",
    )
    proxy.stream_chat([ChatMessage(role=Role.USER, content="hi")])
    assert captured["task_tier"] == "cloud"
    assert captured["policy"] == RoutingPolicy.AUTO_FALLBACK


def test_health_check_does_not_spawn_git(tmp_path) -> None:
    cfg = SimpleNamespace(
        data_dir=tmp_path,
        workspace_root=tmp_path,
        user_name="Tester",
        onboarding_completed=True,
        local_model="qwen3.5:4b",
        fallback_model="google/gemini-2.5-flash",
        cloud_provider="openrouter",
        cloud_models={},
        gateway_policy="local_only",
        companion=SimpleNamespace(active_companion="satura", active_role="companion"),
    )
    gw = MagicMock()
    gw.policy = RoutingPolicy.LOCAL_ONLY
    gw.ollama = SimpleNamespace(model="qwen3.5:4b")
    gw.openrouter = None
    gw.last_cloud_fallback_reason = None
    fw = MagicMock()
    fw.audit_ledger = MagicMock(is_locked=False)

    with patch("caelus.core.service._resolve_repo_git_commit", return_value="abc1234"):
        svc = CaelusCoreService(
            cfg=cfg,
            gateway=gw,
            firewall=fw,
            audit_ledger=fw.audit_ledger,
            memory_store=None,
            enforce_mutex=False,
            safe_mode=True,
        )

    def _boom():
        raise AssertionError("must not call git")

    with patch("caelus.core.service._resolve_repo_git_commit", side_effect=_boom):
        hc = svc.health_check()

    assert hc["git_commit"] == "abc1234"
    assert hc["repo_head"] == "abc1234"


@pytest.mark.asyncio
async def test_request_tools_expands_active_tools_in_same_turn(tmp_path) -> None:
    fw = ExecutionFirewall(workspace_root=tmp_path)
    sid = "sess-expand-rbac"
    fw.set_session_role(sid, "scholar")
    initial_tools = fw.get_tool_definitions(session_id=sid, role_id="scholar", task_intent="chat")
    req_def = next(t for t in fw.registry.get_tool_definitions() if t.name == "request_tools")
    initial_tools.append(req_def)

    seen_tool_names_per_turn: list[set[str]] = []

    class _ScriptedGateway:
        policy = RoutingPolicy.LOCAL_ONLY

        def __init__(self) -> None:
            self.turn = 0

        async def stream_chat(self, messages, tools=None, **kwargs):
            self.turn += 1
            seen_tool_names_per_turn.append(
                {t.name if hasattr(t, "name") else t.get("name") for t in (tools or [])}
            )
            if self.turn == 1:
                yield ChatChunk(
                    tool_call_delta=ToolCall(
                        id="tc1",
                        name="request_tools",
                        arguments=json.dumps({"category": "coding"}),
                    ),
                    finish_reason="tool_calls",
                )
            else:
                yield ChatChunk(text_delta="Tools ready.", finish_reason="stop")

    orch = AgentOrchestrator(gateway=_ScriptedGateway(), firewall=fw, max_tool_turns=3)
    events = [
        ev async for ev in orch.run_turn(
            [ChatMessage(role=Role.USER, content="search the code")],
            session_id=sid,
            tools=initial_tools,
        )
    ]
    assert any(isinstance(e, TurnCompleted) for e in events)
    assert len(seen_tool_names_per_turn) == 2
    assert "grep_search" in seen_tool_names_per_turn[1]
    # Scholar role RBAC must still forbid edit_file / powershell_exec
    assert "edit_file" not in seen_tool_names_per_turn[1]
    assert "powershell_exec" not in seen_tool_names_per_turn[1]


@pytest.mark.asyncio
async def test_orchestrator_emits_turn_reset_before_retry() -> None:
    class _TwoPassGateway:
        policy = RoutingPolicy.LOCAL_ONLY

        def __init__(self) -> None:
            self.calls = 0

        async def stream_chat(self, messages, tools=None, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield ChatChunk(text_delta="bad draft", finish_reason="stop")
            else:
                yield ChatChunk(text_delta="good reply", finish_reason="stop")

    hook_calls = 0

    def _stop_hook(reply: str, tool_count: int):
        nonlocal hook_calls
        hook_calls += 1
        return "Revise your answer." if hook_calls == 1 else None

    orch = AgentOrchestrator(gateway=_TwoPassGateway(), stop_hook=_stop_hook, max_tool_turns=3)
    events = [ev async for ev in orch.run_turn([ChatMessage(role=Role.USER, content="hello")], tools=[])]

    first_tok_idx = next(i for i, e in enumerate(events) if isinstance(e, TokenChunk) and e.text == "bad draft")
    reset_idx = next(i for i, e in enumerate(events) if isinstance(e, TurnReset))
    retry_tok_idx = next(i for i, e in enumerate(events) if isinstance(e, TokenChunk) and e.text == "good reply")
    assert first_tok_idx < reset_idx < retry_tok_idx


@pytest.mark.asyncio
async def test_local_provider_error_does_not_claim_cloud_fallback() -> None:
    class _BrokenLocalGateway:
        policy = RoutingPolicy.LOCAL_ONLY

        async def stream_chat(self, messages, tools=None, **kwargs):
            raise ProviderUnavailableError("Ollama offline", provider="ollama")
            yield  # pragma: no cover

    orch = AgentOrchestrator(gateway=_BrokenLocalGateway(), max_tool_turns=2)
    events = [ev async for ev in orch.run_turn([ChatMessage(role=Role.USER, content="hi")], tools=[])]

    tok_texts = [e.text for e in events if isinstance(e, TokenChunk)]
    done = next(e for e in events if isinstance(e, TurnCompleted))
    combined = "".join(tok_texts)
    assert "cloud model unavailable, used the local model" not in combined
    assert "cloud model unavailable, used the local model" not in done.final_text
    assert "Ollama offline" in combined
    assert "Ollama offline" in done.final_text
