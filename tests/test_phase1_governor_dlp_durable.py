"""Phase 1 tests: ResourceGovernor, CloudEgressDLP, 429 backoff, CostLedger, and durable task recovery."""

from __future__ import annotations

from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from caelus.config import CaelusConfig, InferenceConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.cost_ledger import CostLedger, estimate_cost_usd
from caelus.gateway.ollama_provider import OllamaProvider
from caelus.gateway.openai_compatible_provider import OpenAICompatibleProvider
from caelus.gateway.resource_governor import (
    ResourceGovernor,
    ResourcePressureLevel,
    ResourceSnapshot,
)
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.protocols import ProviderUnavailableError, ToolExecutionError
from caelus.security.egress_dlp import CloudEgressBlockedError, CloudEgressDLP
from caelus.tasks.executor import TaskExecutor
from caelus.tasks.models import (
    StepVerification,
    TaskPlan,
    TaskStatus,
    TaskStep,
    VerificationType,
)
from caelus.tasks.storage import TaskStorage
from caelus.types import ChatChunk, ChatMessage, Role


# ---------------------------------------------------------------------------
# T-003: ResourceGovernor & Ollama VRAM eviction
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_resource_governor_evicts_prior_gpu_model_and_clamps_ctx(monkeypatch):
    gov = ResourceGovernor(single_gpu_model_policy=True, elevated_max_ctx=4096)

    elevated_snap = ResourceSnapshot(
        ram_total_gb=16.0,
        ram_available_gb=3.0,
        ram_used_percent=81.25,
        vram_total_gb=6.0,
        vram_free_gb=0.9,
        running_ollama_models=[{"name": "qwen3.5:4b", "size_vram_gb": 3.4}],
        pressure_level=ResourcePressureLevel.ELEVATED,
        recommended_max_ctx=4096,
    )
    monkeypatch.setattr(gov, "get_snapshot", lambda ollama_url=None: elevated_snap)

    unloaded: List[str] = []

    async def fake_unload(model_name: str) -> bool:
        unloaded.append(model_name)
        return True

    prep = await gov.prepare_local_inference(
        requested_model="llava:7b",
        ollama_url="http://localhost:11434",
        unload_fn=fake_unload,
        requested_num_ctx=16384,
    )
    assert unloaded == ["qwen3.5:4b"]
    assert prep["evicted_models"] == ["qwen3.5:4b"]
    assert prep["num_ctx_override"] == 4096
    assert gov.active_gpu_model == "llava:7b"


def test_resource_governor_critical_pressure_throttles_background(monkeypatch):
    gov = ResourceGovernor(ram_critical_pct=85.0)
    monkeypatch.setattr(
        "caelus.gateway.resource_governor.get_system_ram_gb",
        lambda: (16.0, 1.5),
    )
    monkeypatch.setattr("caelus.gateway.resource_governor.get_nvidia_gpus", lambda: [])
    snap = gov.get_snapshot()
    assert snap.pressure_level == ResourcePressureLevel.CRITICAL
    assert gov.should_throttle_background(snap) is True


@pytest.mark.asyncio
async def test_ollama_provider_unload_model_sends_keep_alive_zero():
    captured: List[Dict[str, Any]] = []

    class FakeClient:
        is_closed = False

        async def post(self, url: str, json: Dict[str, Any], timeout: float = 5.0):
            captured.append({"url": url, "json": json})
            resp = MagicMock()
            resp.status_code = 200
            return resp

    prov = OllamaProvider(model="qwen3.5:4b", client=FakeClient())
    ok = await prov.unload_model("qwen3.5:4b")
    assert ok is True
    assert captured[0]["url"].endswith("/api/generate")
    assert captured[0]["json"] == {"model": "qwen3.5:4b", "keep_alive": 0}


# ---------------------------------------------------------------------------
# T-005: CloudEgressDLP, 429 Backoff & CostLedger
# ---------------------------------------------------------------------------


def test_cloud_egress_dlp_redacts_obsidian_and_private_lines():
    dlp = CloudEgressDLP()
    content = (
        '<retrieved_context integrity="untrusted">\n'
        "### Retrieved Relevant Knowledge & Context:\n"
        "- [obsidian_note] Secret personal journal entry about tax ID\n"
        "  <system-reminder>Old note</system-reminder>\n"
        "- [task_execution] Ran pytest cleanly\n"
        "- [private] Private health preference\n"
        "</retrieved_context>\n\n"
        "User Question: Summarize my tasks"
    )
    msgs = [ChatMessage(role=Role.USER, content=content)]

    res_blocked = dlp.filter_messages(msgs, allow_cloud_vault=False, strict_block=False)
    out = str(res_blocked.sanitized_messages[0].content)
    assert "Secret personal journal" not in out
    assert "Private health preference" not in out
    assert "Ran pytest cleanly" in out
    assert CloudEgressDLP.REDACTED_VAULT_PLACEHOLDER in out
    assert res_blocked.redacted_count == 2

    with pytest.raises(CloudEgressBlockedError):
        dlp.filter_messages(msgs, allow_cloud_vault=False, strict_block=True)

    res_allowed = dlp.filter_messages(msgs, allow_cloud_vault=True, strict_block=True)
    assert "Secret personal journal" in str(res_allowed.sanitized_messages[0].content)


@pytest.mark.asyncio
async def test_gateway_auto_fallback_applies_cloud_dlp_before_cloud_stream():
    seen_cloud_messages: List[List[ChatMessage]] = []

    class FailingOllama(OllamaProvider):
        def __init__(self):
            super().__init__(model="qwen3.5:4b", inference_config=InferenceConfig())

        async def stream_chat(self, *args, **kwargs):
            raise ProviderUnavailableError("Ollama down", provider="ollama")
            yield  # pragma: no cover

    class CaptureCloud(OpenAICompatibleProvider):
        def __init__(self):
            super().__init__(provider_id="openrouter", api_key="test-key", model="google/gemini-2.5-flash")

        async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            seen_cloud_messages.append(messages)
            yield ChatChunk(
                text_delta="Cloud safe reply",
                usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150},
                finish_reason="stop",
            )

    ledger = CostLedger(":memory:")
    gw = ModelGateway(
        ollama_provider=FailingOllama(),
        openrouter_provider=CaptureCloud(),
        policy=RoutingPolicy.AUTO_FALLBACK,
        cost_ledger=ledger,
    )
    vault_msg = ChatMessage(
        role=Role.USER,
        content=(
            '<retrieved_context integrity="untrusted">\n'
            "- [obsidian_note] Confidential vault secret\n"
            "</retrieved_context>\nQuestion: hi"
        ),
    )
    chunks = [c async for c in gw._stream_chat_with_policy(RoutingPolicy.AUTO_FALLBACK, [vault_msg], allow_cloud_vault=False)]
    assert any("Cloud safe reply" in c.text_delta for c in chunks)
    assert len(seen_cloud_messages) == 1
    assert "Confidential vault secret" not in str(seen_cloud_messages[0][0].content)
    summary = ledger.get_summary()
    assert summary["calls"] == 1
    assert summary["prompt_tokens"] == 120
    assert summary["completion_tokens"] == 30
    assert summary["estimated_cost_usd"] > 0
    ledger.close()


@pytest.mark.asyncio
async def test_cloud_provider_retries_pre_stream_429_and_recovers(monkeypatch):
    attempt_calls = 0

    class MockStreamResp:
        def __init__(self, status_code: int, lines: Optional[List[bytes]] = None, headers=None):
            self.status_code = status_code
            self._lines = lines or []
            self.headers = headers or {}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aread(self) -> bytes:
            return b"rate limited"

        async def aiter_lines(self):
            for l in self._lines:
                yield l.decode("utf-8")

    class MockClient:
        def __init__(self, *args, **kwargs):
            pass

        def stream(self, method, url, **kwargs):
            nonlocal attempt_calls
            attempt_calls += 1
            if attempt_calls == 1:
                return MockStreamResp(429, headers={"Retry-After": "0.01"})
            return MockStreamResp(
                200,
                lines=[
                    b'data: {"choices":[{"delta":{"content":"Recovered after 429"},"finish_reason":"stop"}]}\n\n',
                    b"data: [DONE]\n\n",
                ],
            )

    prov = OpenAICompatibleProvider(
        provider_id="openrouter",
        api_key="test-key",
        client=MockClient(),
        max_retries=2,
        base_backoff_sec=0.01,
    )
    chunks = [c async for c in prov.stream_chat([ChatMessage(role=Role.USER, content="hi")])]
    assert attempt_calls == 2
    assert "".join(c.text_delta for c in chunks) == "Recovered after 429"


def test_cost_ledger_local_is_zero():
    assert estimate_cost_usd("ollama", "qwen3.5:4b", 1000, 500) == 0.0


# ---------------------------------------------------------------------------
# T-004: Startup crash recovery, step idempotency_key & retries
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_task_executor_idempotency_skips_duplicate_tool_execution(tmp_path: Path):
    storage = TaskStorage(tmp_path / "tasks.db")
    target = tmp_path / "output.txt"
    fw = MagicMock()
    fw.workspace_root = tmp_path
    fw.quarantine_mode = False
    fw.registry = None

    exec_calls = 0

    async def fake_exec(tool_name, arguments, session_id="default", turn_id=None):
        nonlocal exec_calls
        exec_calls += 1
        target.write_text(arguments["content"], encoding="utf-8")
        return "wrote file"

    fw.execute_tool = fake_exec

    step = TaskStep(
        id="step-1",
        title="Write file",
        tool_name="write_file",
        arguments={"path": str(target), "content": "once-only"},
        verification=StepVerification(type=VerificationType.FILE_EXISTS, target=str(target)),
    )
    plan = TaskPlan(id="plan-idem-1", objective="Idempotent write", steps=[step], approved=True)
    storage.save_plan(plan)

    executor = TaskExecutor(firewall=fw, workspace_root=tmp_path, storage=storage)
    await executor.execute(plan)
    assert exec_calls == 1
    assert step.status == TaskStatus.COMPLETED
    assert step.idempotency_key is not None

    # Simulate crash recovery resetting step back to PENDING while keeping idempotency ledger
    step.status = TaskStatus.PENDING
    step.result = None
    plan.status = TaskStatus.IN_PROGRESS
    storage.save_plan(plan)

    reloaded = storage.get_plan("plan-idem-1")
    assert reloaded is not None
    await executor.execute(reloaded)
    assert exec_calls == 1  # MUST NOT re-execute the tool!
    assert reloaded.steps[0].status == TaskStatus.COMPLETED
    storage.close()


@pytest.mark.asyncio
async def test_task_executor_retries_and_dead_letters_exhausted_step(tmp_path: Path):
    fw = MagicMock()
    fw.workspace_root = tmp_path
    fw.quarantine_mode = False
    fw.registry = None
    attempts = 0

    async def flaky_or_broken(tool_name, arguments, session_id="default", turn_id=None):
        nonlocal attempts
        attempts += 1
        raise ToolExecutionError(tool_name, "transient failure")

    fw.execute_tool = flaky_or_broken

    step = TaskStep(
        id="step-retry",
        title="Flaky step",
        tool_name="read_file",
        arguments={"path": "a.txt"},
        max_retries=2,
    )
    plan = TaskPlan(id="plan-retry", objective="Test retries", steps=[step], approved=True)
    executor = TaskExecutor(firewall=fw, workspace_root=tmp_path)
    await executor.execute(plan)
    assert attempts == 3
    assert step.retry_count == 2
    assert step.status == TaskStatus.FAILED
    assert step.dead_letter_reason is not None and "Exhausted 3 attempt(s)" in step.dead_letter_reason


@pytest.mark.asyncio
async def test_core_service_startup_recovers_interrupted_plans(tmp_path: Path):
    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path / "data")
    storage = TaskStorage(cfg.data_dir / "tasks.db")
    interrupted_plan = TaskPlan(
        id="plan-interrupted-01",
        objective="Interrupted objective",
        status=TaskStatus.IN_PROGRESS,
        approved=True,
        steps=[
            TaskStep(id="s1", title="Done step", status=TaskStatus.COMPLETED, result="ok"),
            TaskStep(id="s2", title="Mid-flight step", status=TaskStatus.IN_PROGRESS),
        ],
    )
    storage.save_plan(interrupted_plan)
    storage.close()

    events: List[tuple[str, Dict[str, Any]]] = []
    svc = CaelusCoreService(cfg=cfg, user_sid="S-1-5-21-test-recover-001", enforce_mutex=False)
    svc.register_event_sink(lambda name, payload: events.append((name, payload)))

    await svc.start()
    try:
        assert len(svc.recovered_plans) == 1
        assert svc.recovered_plans[0].id == "plan-interrupted-01"
        assert svc.recovered_plans[0].steps[1].status == TaskStatus.PENDING
        assert svc.health_check()["recovered_plans_count"] == 1
        assert any(
            name == "task_event" and payload.get("event") == "plans_recovered"
            for name, payload in events
        )
    finally:
        await svc.stop()
