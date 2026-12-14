import asyncio
from pathlib import Path
from unittest.mock import MagicMock

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.types import ChatChunk, ChatMessage, Role


class _FakeLocalProvider:
    model = "qwen3.5:4b"

    async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None, **kwargs):
        yield ChatChunk(text_delta="Local architecture answer.")


class _FailIfCalledCloudProvider:
    provider_id = "openrouter"
    model = "google/gemini-2.5-flash"
    api_key = None
    requires_api_key = True
    base_url = "https://openrouter.ai/api/v1"

    async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
        raise AssertionError("Cloud provider must not be called when API key is missing!")
        yield  # pragma: no cover


class _FailingConfiguredCloudProvider:
    provider_id = "openrouter"
    model = "google/gemini-2.5-flash"
    api_key = "sk-fake-key"
    requires_api_key = True
    base_url = "https://openrouter.ai/api/v1"

    async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
        raise RuntimeError("OpenRouter upstream 503 error")
        yield  # pragma: no cover


def test_complex_task_without_openrouter_key_falls_back_to_local_and_exposes_health(tmp_path):
    gw = ModelGateway(
        ollama_provider=_FakeLocalProvider(),
        openrouter_provider=_FailIfCalledCloudProvider(),
        policy=RoutingPolicy.AUTO_FALLBACK,
    )
    prompt = "Design a distributed consensus protocol and refactor our multi-step state machine."
    tier = gw.classify_task_tier(prompt, role_id="architect")
    assert tier == "cloud"

    async def _run():
        chunks = []
        async for ch in gw._stream_chat_with_policy(
            RoutingPolicy.AUTO_FALLBACK,
            [ChatMessage(role=Role.USER, content=prompt)],
            task_tier=tier,
        ):
            if ch.text_delta:
                chunks.append(ch.text_delta)
        return "".join(chunks)

    reply = asyncio.run(_run())
    assert "Local architecture answer." in reply
    assert "API key not configured" not in reply
    assert gw.last_cloud_fallback_reason is not None
    assert "No cloud provider configured" in gw.last_cloud_fallback_reason

    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path / "data")
    svc = CaelusCoreService(cfg=cfg)
    svc.gateway = gw
    hc = svc.health_check()
    assert hc["last_cloud_fallback_reason"] == gw.last_cloud_fallback_reason


def test_configured_cloud_failure_falls_back_to_local_without_raw_error():
    gw = ModelGateway(
        ollama_provider=_FakeLocalProvider(),
        openrouter_provider=_FailingConfiguredCloudProvider(),
        policy=RoutingPolicy.AUTO_FALLBACK,
    )

    async def _run():
        chunks = []
        async for ch in gw._stream_chat_with_policy(
            RoutingPolicy.AUTO_FALLBACK,
            [ChatMessage(role=Role.USER, content="Plan a multi-step architecture refactoring.")],
            task_tier="cloud",
        ):
            if ch.text_delta:
                chunks.append(ch.text_delta)
        return "".join(chunks)

    reply = asyncio.run(_run())
    assert "Local architecture answer." in reply
    assert "OpenRouter upstream 503" not in reply
    assert gw.last_cloud_fallback_reason is not None
    assert "fell back to local" in gw.last_cloud_fallback_reason.lower()
