"""Tests for Phase 4 provider usage, orchestrator envelopes, and allowlisted telemetry push."""

import json
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, ToolExecuted, TurnCompleted
from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.ollama_provider import OllamaProvider
from caelus.gateway.openrouter_provider import OpenRouterProvider
from caelus.security.firewall import ExecutionFirewall
from caelus.telemetry import scrub_telemetry_metadata
from caelus.types import ChatChunk, ChatMessage, PermissionTier, Role, ToolDefinition


class _FakeStreamResponse:
    def __init__(self, lines: List[str], status_code: int = 200) -> None:
        self._lines = lines
        self.status_code = status_code

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aread(self) -> bytes:
        return b""


class _FakeHttpClient:
    def __init__(self, lines: List[str]) -> None:
        self._lines = lines
        self.last_json: Optional[Dict[str, Any]] = None

    def stream(self, _method: str, _url: str, **kwargs):
        self.last_json = kwargs.get("json")
        return _FakeStreamResponse(self._lines)


@pytest.mark.asyncio
async def test_ollama_and_openrouter_usage_extraction_both_chunk_shapes():
    ollama_lines = [
        'data: {"model":"qwen2.5-coder:7b","choices":[{"delta":{"content":"Hi"}}]}',
        'data: {"model":"qwen2.5-coder:7b","choices":[],"usage":{"prompt_tokens":42,"completion_tokens":8,"total_tokens":50}}',
        "data: [DONE]",
    ]
    ollama = OllamaProvider(model="qwen2.5-coder:7b")
    fake_ollama_client = _FakeHttpClient(ollama_lines)
    ollama._get_client = lambda: fake_ollama_client  # type: ignore[method-assign]

    chunks = [c async for c in ollama.stream_chat([ChatMessage(role=Role.USER, content="hi")])]
    assert fake_ollama_client.last_json is not None
    assert fake_ollama_client.last_json.get("stream_options") == {"include_usage": True}
    usages = [c.usage for c in chunks if c.usage]
    assert usages == [{"prompt_tokens": 42, "completion_tokens": 8, "total_tokens": 50}]

    or_lines = [
        'data: {"model":"anthropic/claude-3.5-sonnet","choices":[{"delta":{"content":"Ok"},"finish_reason":"stop"}],"usage":{"prompt_tokens":100,"completion_tokens":20,"total_tokens":120,"prompt_tokens_details":{"cached_tokens":60}}}',
        "data: [DONE]",
    ]
    or_prov = OpenRouterProvider(api_key="test-key", model="anthropic/claude-3.5-sonnet")
    fake_or_client = _FakeHttpClient(or_lines)
    or_prov._get_client = lambda: fake_or_client  # type: ignore[method-assign]

    or_chunks = [c async for c in or_prov.stream_chat([ChatMessage(role=Role.USER, content="hi")])]
    assert fake_or_client.last_json is not None
    assert fake_or_client.last_json.get("stream_options") == {"include_usage": True}
    assert or_chunks[0].usage["prompt_tokens_details"]["cached_tokens"] == 60


def test_scrub_telemetry_metadata_preserves_tokens_and_redacts_secrets():
    raw = {
        "session_id": "desktop-client",
        "ephemeral": False,
        "prompt_tokens": 120,
        "completion_tokens": 30,
        "total_tokens": 150,
        "cached_tokens": 60,
        "cache_hit_ratio": 0.5,
        "tokens_per_second": 42.5,
        "ttft_ms": 18.2,
        "model": "sk-secret-key-should-be-redacted-12345",
        "arbitrary_prompt": "should be dropped",
    }
    clean = scrub_telemetry_metadata(raw)
    assert clean["prompt_tokens"] == 120
    assert clean["completion_tokens"] == 30
    assert clean["cached_tokens"] == 60
    assert clean["cache_hit_ratio"] == 0.5
    assert clean["tokens_per_second"] == 42.5
    assert clean["model"] == "[REDACTED]"
    assert "arbitrary_prompt" not in clean


@pytest.mark.asyncio
async def test_service_dispatch_turn_emits_telemetry_and_orchestrator_envelopes(tmp_path):
    class _Gateway:
        policy = "local_only"
        active_model = "qwen2.5:7b"

        async def stream_chat(self, _messages, tools=None) -> AsyncIterator[ChatChunk]:
            yield ChatChunk(text_delta="Hello ")
            yield ChatChunk(text_delta="world", finish_reason="stop")
            yield ChatChunk(
                usage={
                    "prompt_tokens": 80,
                    "completion_tokens": 16,
                    "total_tokens": 96,
                    "prompt_tokens_details": {"cached_tokens": 40},
                },
                model="qwen2.5:7b",
            )

    cfg = CaelusConfig(workspace_root=tmp_path)
    fw = ExecutionFirewall(workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, gateway=_Gateway(), firewall=fw, enforce_mutex=False)
    svc._running = True
    pushed: List[tuple[str, Dict[str, Any]]] = []
    svc.register_event_sink(lambda ev, data: pushed.append((ev, data)))

    events = [ev async for ev in svc.dispatch_turn("ping", session_id="desktop-client", ephemeral=False)]
    completed = [e for e in events if isinstance(e, TurnCompleted)]
    assert len(completed) == 1
    assert completed[0].usage["prompt_tokens"] == 80
    assert completed[0].usage["cached_tokens"] == 40
    assert completed[0].model == "qwen2.5:7b"

    assert len(pushed) == 1
    ev_name, data = pushed[0]
    assert ev_name == "telemetry"
    assert data["session_id"] == "desktop-client"
    assert data["ephemeral"] is False
    assert data["prompt_tokens"] == 80
    assert data["completion_tokens"] == 16
    assert data["cached_tokens"] == 40
    assert data["cache_hit_ratio"] == 0.5
    assert data["ttft_ms"] is not None
    summary = svc.telemetry.get_summary()
    assert summary["total_turns"] == 1
    assert len(svc.telemetry._active_turns) == 0


@pytest.mark.asyncio
async def test_orchestrator_usage_overcounting_and_turn_reset(tmp_path):
    class _ResetGateway:
        async def stream_chat(self, _messages, tools=None) -> AsyncIterator[ChatChunk]:
            yield ChatChunk(text_delta="partial", usage={"prompt_tokens": 999, "completion_tokens": 50}, model="local")
            yield ChatChunk(reset_turn=True)
            yield ChatChunk(text_delta="ok", finish_reason="stop", usage={"prompt_tokens": 10, "completion_tokens": 2}, model="cloud")
            yield ChatChunk(usage={"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12}, model="cloud")

    orch = AgentOrchestrator(gateway=_ResetGateway())
    events = [ev async for ev in orch.run_turn([ChatMessage(role=Role.USER, content="hi")])]
    completed = [e for e in events if isinstance(e, TurnCompleted)]
    assert len(completed) == 1
    assert completed[0].usage["prompt_tokens"] == 10
    assert completed[0].usage["completion_tokens"] == 2
    assert completed[0].model == "cloud"
