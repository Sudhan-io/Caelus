"""Unit tests for Pass #4: context budget sync, VRAM self-clamp guard, and local tool priority."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TokenChunk
from caelus.companions.roles import cap_tools_for_local_tier
from caelus.gateway.resource_governor import (
    ResourceGovernor,
    ResourcePressureLevel,
    ResourceSnapshot,
)
from caelus.memory.context_compactor import ContextCompactor
from caelus.types import ChatChunk, ChatMessage, Role


@pytest.mark.asyncio
async def test_governor_does_not_self_clamp_already_resident_model() -> None:
    gov = ResourceGovernor()
    snap = ResourceSnapshot(
        ram_total_gb=16.0,
        ram_available_gb=5.6,
        ram_used_percent=65.0,
        vram_total_gb=6.0,
        vram_free_gb=0.2,
        running_ollama_models=[{"name": "qwen3.5:4b"}],
        pressure_level=ResourcePressureLevel.CRITICAL,
        recommended_max_ctx=2048,
    )
    with patch.object(gov, "get_snapshot", return_value=snap):
        res = await gov.prepare_local_inference("qwen3.5:4b", requested_num_ctx=4096)
        assert res["num_ctx_override"] is None
        assert gov.get_effective_num_ctx(4096, requested_model="qwen3.5:4b") == 4096


@pytest.mark.asyncio
async def test_governor_still_clamps_on_critical_ram_even_when_resident() -> None:
    gov = ResourceGovernor()
    snap = ResourceSnapshot(
        ram_total_gb=16.0,
        ram_available_gb=1.6,
        ram_used_percent=90.0,
        vram_total_gb=6.0,
        vram_free_gb=0.2,
        running_ollama_models=[{"name": "qwen3.5:4b"}],
        pressure_level=ResourcePressureLevel.CRITICAL,
        recommended_max_ctx=2048,
    )
    with patch.object(gov, "get_snapshot", return_value=snap):
        res = await gov.prepare_local_inference("qwen3.5:4b", requested_num_ctx=4096)
        assert res["num_ctx_override"] == 2048
        assert gov.get_effective_num_ctx(4096, requested_model="qwen3.5:4b") == 2048


def test_compactor_small_ctx_with_tools_leaves_output_room() -> None:
    from caelus.config import MemoryConfig

    compactor = ContextCompactor(store=None, config=MemoryConfig())
    budget = compactor.compute_dynamic_budget(model_num_ctx=2048, tool_schema_tokens=900)
    assert budget + 900 <= 2048 - 256


@pytest.mark.asyncio
async def test_orchestrator_syncs_governor_ctx_and_surfaces_exhaustion() -> None:
    class _FakeGov:
        def get_effective_num_ctx(self, requested_num_ctx: int, ollama_url=None, requested_model=None) -> int:
            return 2048

    class _ExhaustedGateway:
        policy = SimpleNamespace(value="local_only")
        ollama = SimpleNamespace(
            base_url="http://localhost:11434",
            model="qwen3.5:4b",
            inference_config=SimpleNamespace(num_ctx=4096),
        )
        openrouter = None
        resource_governor = _FakeGov()

        async def stream_chat(self, messages, tools=None, **kwargs):
            yield ChatChunk(
                text_delta="",
                usage={"prompt_tokens": 2045, "completion_tokens": 3},
                finish_reason="length",
            )

    orch = AgentOrchestrator(gateway=_ExhaustedGateway(), max_tool_turns=2)
    events = [ev async for ev in orch.run_turn([ChatMessage(role=Role.USER, content="hi")], tools=[])]
    tok_texts = "".join(e.text for e in events if isinstance(e, TokenChunk))
    assert "Context window full" in tok_texts


def test_cap_tools_for_local_tier_prioritizes_coding_and_default_tools() -> None:
    names = [
        "tool_a", "tool_b", "tool_c", "tool_d", "tool_e",
        "tool_f", "tool_g", "tool_h", "tool_i", "tool_j",
        "edit_file", "powershell_exec",
    ]
    tools = [SimpleNamespace(name=n) for n in names]
    capped = cap_tools_for_local_tier(tools, tier="local", max_tools=8, task_intent="coding")
    capped_names = [t.name for t in capped]
    assert len(capped_names) == 8
    assert "powershell_exec" in capped_names
    assert "edit_file" in capped_names
