"""Fail-first TDD tests for CAELUS Core Brain gateway & config slice."""

from unittest.mock import AsyncMock

import pytest

from caelus.config import InferenceConfig, MemoryConfig
from caelus.gateway.ollama_provider import OllamaProvider
from caelus.gateway.resource_governor import (
    ResourceGovernor,
    ResourcePressureLevel,
    ResourceSnapshot,
)
from caelus.types import ChatMessage, Role


def test_memory_min_relevance_score_default():
    cfg = MemoryConfig()
    assert cfg.min_relevance_score == 0.30


def test_inference_num_ctx_default():
    cfg = InferenceConfig()
    assert cfg.num_ctx == 4096


def test_ollama_payload_strips_openai_fields_and_dead_options():
    inf_cfg = InferenceConfig(
        num_ctx=4096,
        keep_alive="never",
        flash_attention=True,
        cache_type_k="q8_0",
        cache_type_v="q4_0",
    )
    provider = OllamaProvider(model="qwen3:4b", inference_config=inf_cfg)
    payload = provider._build_payload(
        messages=[ChatMessage(role=Role.USER, content="hi")],
        tools=None,
        temperature=0.35,
        max_tokens=256,
        stream=True,
    )

    assert payload["keep_alive"] == -1
    assert payload["think"] is False
    for forbidden in ("temperature", "max_tokens", "stream_options", "reasoning_effort"):
        assert forbidden not in payload

    opts = payload["options"]
    assert opts["num_ctx"] == 4096
    assert opts["temperature"] == 0.35
    assert opts["num_predict"] == 256
    for dead_opt in ("keep_alive", "flash_attention", "cache_type_k", "cache_type_v"):
        assert dead_opt not in opts


def test_ollama_options_non_default_keep_alive_only_top_level():
    inf_cfg = InferenceConfig(num_ctx=2048, keep_alive="10m")
    provider = OllamaProvider(model="llama3.2:3b", inference_config=inf_cfg)
    payload = provider._build_payload(
        messages=[ChatMessage(role=Role.USER, content="hi")],
        tools=None,
        temperature=0.7,
        max_tokens=None,
        stream=False,
    )

    assert payload["keep_alive"] == "10m"
    assert "think" not in payload
    assert "keep_alive" not in payload["options"]
    assert payload["options"]["num_ctx"] == 2048
    assert payload["options"]["temperature"] == 0.7
    assert "num_predict" not in payload["options"]


@pytest.mark.asyncio
async def test_ollama_warmup_payload_is_native():
    captured = []

    class FakeResp:
        status_code = 200

    class FakeClient:
        is_closed = False

        async def post(self, url, **kwargs):
            captured.append(kwargs.get("json"))
            return FakeResp()

    inf_cfg = InferenceConfig(
        num_ctx=4096,
        keep_alive="15m",
        flash_attention=True,
        cache_type_k="q8_0",
        cache_type_v="q8_0",
    )
    provider = OllamaProvider(model="qwen3:4b", inference_config=inf_cfg, client=FakeClient())
    ok = await provider.warmup_model()
    assert ok is True
    assert len(captured) == 1
    payload = captured[0]
    assert payload["keep_alive"] == "15m"
    assert payload["think"] is False
    assert "reasoning_effort" not in payload
    opts = payload["options"]
    for dead_opt in ("keep_alive", "flash_attention", "cache_type_k", "cache_type_v"):
        assert dead_opt not in opts


def test_resource_governor_normal_ctx_by_vram():
    gov = ResourceGovernor()
    level_6, ctx_6 = gov._classify_pressure(ram_used_pct=50.0, vram_total_gb=6.0, vram_free_gb=4.0)
    assert level_6 == ResourcePressureLevel.NORMAL
    assert ctx_6 == 4096

    level_65, ctx_65 = gov._classify_pressure(ram_used_pct=50.0, vram_total_gb=6.5, vram_free_gb=4.0)
    assert level_65 == ResourcePressureLevel.NORMAL
    assert ctx_65 == 4096

    level_8, ctx_8 = gov._classify_pressure(ram_used_pct=50.0, vram_total_gb=8.0, vram_free_gb=6.0)
    assert level_8 == ResourcePressureLevel.NORMAL
    assert ctx_8 == 8192


@pytest.mark.asyncio
async def test_prepare_local_inference_keeps_embedding_when_vram_free(monkeypatch):
    gov = ResourceGovernor(vram_elevated_free_gb=1.2)
    snap = ResourceSnapshot(
        ram_total_gb=16.0,
        ram_available_gb=8.0,
        ram_used_percent=50.0,
        vram_total_gb=6.0,
        vram_free_gb=2.5,
        running_ollama_models=[
            {"name": "nomic-embed-text:latest"},
            {"name": "llama3.2:3b"},
        ],
        pressure_level=ResourcePressureLevel.NORMAL,
        recommended_max_ctx=4096,
    )
    monkeypatch.setattr(gov, "aget_snapshot", AsyncMock(return_value=snap))

    unloaded = []

    async def fake_unload(name: str) -> bool:
        unloaded.append(name)
        return True

    res = await gov.prepare_local_inference(
        requested_model="qwen3:4b",
        ollama_url="http://localhost:11434",
        unload_fn=fake_unload,
    )

    assert "llama3.2:3b" in unloaded
    assert "nomic-embed-text:latest" not in unloaded
    assert res["evicted_models"] == ["llama3.2:3b"]


@pytest.mark.asyncio
async def test_prepare_local_inference_evicts_embedding_when_vram_low(monkeypatch):
    gov = ResourceGovernor(vram_elevated_free_gb=1.2)
    snap = ResourceSnapshot(
        ram_total_gb=16.0,
        ram_available_gb=8.0,
        ram_used_percent=50.0,
        vram_total_gb=6.0,
        vram_free_gb=0.9,
        running_ollama_models=[
            {"name": "nomic-embed-text:latest"},
            {"name": "llama3.2:3b"},
        ],
        pressure_level=ResourcePressureLevel.ELEVATED,
        recommended_max_ctx=4096,
    )
    monkeypatch.setattr(gov, "aget_snapshot", AsyncMock(return_value=snap))

    unloaded = []

    async def fake_unload(name: str) -> bool:
        unloaded.append(name)
        return True

    res = await gov.prepare_local_inference(
        requested_model="qwen3:4b",
        ollama_url="http://localhost:11434",
        unload_fn=fake_unload,
    )

    assert set(unloaded) == {"nomic-embed-text:latest", "llama3.2:3b"}
    assert set(res["evicted_models"]) == {"nomic-embed-text:latest", "llama3.2:3b"}
