import asyncio
from unittest.mock import AsyncMock, patch

from caelus.agent.orchestrator import ModelLoading, TurnCompleted
from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.ollama_provider import _normalize_keep_alive


def test_keep_alive_default_and_never_unload():
    cfg = CaelusConfig()
    assert cfg.inference.keep_alive == "15m"
    assert _normalize_keep_alive("15m") == "15m"
    assert _normalize_keep_alive("never unload") == -1
    assert _normalize_keep_alive("never") == -1
    assert _normalize_keep_alive("-1") == -1


def test_core_service_propagates_explicit_config_to_gateway(tmp_path):
    ws = tmp_path / "ws"
    dd = tmp_path / "data"
    ws.mkdir()
    dd.mkdir()
    explicit_cfg = CaelusConfig(
        workspace_root=ws,
        data_dir=dd,
        local_model="custom-model:7b",
        gateway_policy="local_only",
        memory=MemoryConfig(db_path=str(dd / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
    )
    ambient_cfg = CaelusConfig(local_model="llama3.2:3b")
    with patch("caelus.gateway.router.get_config", return_value=ambient_cfg):
        svc = CaelusCoreService(explicit_cfg, user_sid="test-cfg-prop", enforce_mutex=False)
    assert svc.gateway.ollama.model == "custom-model:7b"
    assert svc.gateway._resolve_cfg().local_model == "custom-model:7b"


def test_model_loading_event_emitted_when_model_unloaded(tmp_path):
    ws = tmp_path / "ws"
    dd = tmp_path / "data"
    ws.mkdir()
    dd.mkdir()
    cfg = CaelusConfig(
        workspace_root=ws,
        data_dir=dd,
        local_model="qwen3.5:4b",
        gateway_policy="local_only",
        memory=MemoryConfig(db_path=str(dd / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
    )
    with patch("caelus.gateway.router.get_config", return_value=CaelusConfig(local_model="llama3.2:3b")):
        svc = CaelusCoreService(cfg, user_sid="test-cold", enforce_mutex=False)

    async def _fake_run_turn(*args, **kwargs):
        yield TurnCompleted(final_text="Hi there", tool_calls_executed=0, turn_counter=1)

    async def _run():
        with (
            patch("caelus.gateway.router.get_installed_ollama_models", return_value=["qwen3.5:4b"]),
            patch("caelus.gateway.ollama_provider.OllamaProvider.warmup_model", new=AsyncMock(return_value=True)),
            patch("caelus.gateway.resource_governor.get_ollama_running_models", return_value=[]),
        ):
            await svc.start()
            try:
                await svc.wait_for_warmup(timeout=5.0)
                svc.orchestrator = type("FakeOrch", (), {"run_turn": staticmethod(_fake_run_turn)})()
                svc.gateway.resource_governor._snapshot_cache.clear()
                events = []
                async for ev in svc.dispatch_turn(prompt="hi", session_id="s-cold", role_id="companion"):
                    events.append(ev)
                return events
            finally:
                await svc.stop()

    events = asyncio.run(_run())
    loading_events = [e for e in events if isinstance(e, ModelLoading)]
    assert len(loading_events) == 1
    assert loading_events[0].model == "qwen3.5:4b"
    assert "waking up" in loading_events[0].message.lower()
