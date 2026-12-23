"""Offline unit tests for Guide Mode event wiring, Desktop Control RPCs, and instant commands (Pass #12B)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TokenChunk, TurnCompleted
from caelus.config import CaelusConfig, MemoryConfig
from caelus.core.service import CaelusCoreService, _match_instant_desktop_command
from caelus.ipc.protocol import Frame, FrameType
from caelus.ipc.server import NamedPipeServer
from caelus.security.audit_ledger import AuditLedger


def _make_service(tmp_path: Path, gateway=None) -> CaelusCoreService:
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=data_dir,
        memory=MemoryConfig(db_path=str(data_dir / "mem.db"), embedding_enabled=False),
    )
    ledger = AuditLedger(
        log_path=data_dir / "audit.jsonl",
        checkpoint_path=data_dir / "cp.db",
        master_key=b"D" * 32,
    )
    svc = CaelusCoreService(
        cfg=cfg,
        gateway=gateway,
        audit_ledger=ledger,
        user_sid="S-1-5-21-pass12b-test",
        enforce_mutex=False,
    )
    svc._running = True
    svc.orchestrator = AgentOrchestrator(gateway=svc.gateway, firewall=svc.firewall)
    return svc


@pytest.mark.asyncio
async def test_guide_mode_emits_overlay_guide_event_through_service(tmp_path: Path):
    svc = _make_service(tmp_path)
    emitted = []
    svc.register_event_sink(lambda name, data: emitted.append((name, data)))

    svc.update_desktop_control_settings({"mode": "guide"})
    with patch("caelus.tools.uia.uia_click_element") as click_spy:
        await svc.firewall.execute_tool("uia_click_element", {"x": 320, "y": 240})

    click_spy.assert_not_called()
    guide_events = [d for n, d in emitted if n == "overlay_guide"]
    assert len(guide_events) == 1
    assert guide_events[0]["mode"] == "guide"
    assert guide_events[0]["x"] == 320
    assert guide_events[0]["y"] == 240


@pytest.mark.asyncio
async def test_instant_command_bypasses_llm_and_enforces_firewall_guide_mode(tmp_path: Path):
    class FailGateway:
        policy = None

        async def stream_chat(self, *args, **kwargs):
            raise AssertionError("LLM stream_chat must NOT be called for instant command")
            yield  # pragma: no cover

    svc = _make_service(tmp_path, gateway=FailGateway())
    emitted = []
    svc.register_event_sink(lambda name, data: emitted.append((name, data)))
    svc.update_desktop_control_settings({"mode": "guide"})

    events = [
        e
        async for e in svc.dispatch_turn(
            "next tab",
            session_id="inst-guide",
            role_id="architect",
        )
    ]

    guide_events = [d for n, d in emitted if n == "overlay_guide"]
    assert len(guide_events) == 1
    tokens = "".join(e.text for e in events if isinstance(e, TokenChunk))
    assert "[Guide Mode]" in tokens
    done = [e for e in events if isinstance(e, TurnCompleted)]
    assert len(done) == 1
    assert done[0].model == "instant_router"


@pytest.mark.asyncio
async def test_instant_command_questions_and_disabled_flag_fall_through_to_llm(tmp_path: Path):
    assert _match_instant_desktop_command("how do I undo?") is None
    assert _match_instant_desktop_command("can you explain scroll down?") is None

    from caelus.types import ChatChunk

    gw_called = []

    class RecordingGateway:
        policy = None

        async def stream_chat(self, *args, **kwargs):
            gw_called.append(True)
            yield ChatChunk(text_delta="LLM handled undo.", finish_reason="stop")

    svc = _make_service(tmp_path, gateway=RecordingGateway())
    svc.update_desktop_control_settings({"instant_commands_enabled": False})

    events = [
        e
        async for e in svc.dispatch_turn(
            "undo",
            session_id="inst-off",
            role_id="architect",
        )
    ]

    assert gw_called == [True]
    done = [e for e in events if isinstance(e, TurnCompleted)]
    assert done[0].model != "instant_router"


@pytest.mark.asyncio
async def test_instant_command_respects_role_rbac_denial(tmp_path: Path):
    class FailGateway:
        policy = None

        async def stream_chat(self, *args, **kwargs):
            raise AssertionError("LLM must NOT be called when instant command is blocked by RBAC")
            yield  # pragma: no cover

    svc = _make_service(tmp_path, gateway=FailGateway())
    with patch("caelus.tools.uia.uia_hotkey") as hk_spy:
        events = [
            e
            async for e in svc.dispatch_turn(
                "undo",
                session_id="inst-rbac",
                role_id="scholar",
            )
        ]

    hk_spy.assert_not_called()
    tokens = "".join(e.text for e in events if isinstance(e, TokenChunk))
    assert "Action blocked:" in tokens
    done = [e for e in events if isinstance(e, TurnCompleted)]
    assert len(done) == 1
    assert done[0].tool_calls_executed == 0
    assert done[0].model == "instant_router"


def test_ipc_desktop_control_rpc_roundtrip(tmp_path: Path):
    svc = _make_service(tmp_path)
    srv = NamedPipeServer(core_service=svc, user_sid=svc.user_sid)
    frames = []
    srv._write_frame = lambda _stream, frame: frames.append(frame)

    def _call(method: str, params: dict, req_id: int):
        frames.clear()
        f = Frame(
            frame_type=FrameType.REQUEST,
            request_id=req_id,
            payload={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params},
        )
        srv._dispatch_rpc_request(object(), f)
        assert len(frames) == 1
        return json.loads(frames[0].payload_bytes.decode("utf-8"))

    initial = _call("caelus.get_desktop_control", {}, 1)
    assert initial["result"]["mode"] == "drive"

    updated = _call(
        "caelus.update_desktop_control",
        {"mode": "dry_run", "excluded_apps": ["keepass.exe", "Bitwarden.exe"]},
        2,
    )
    assert updated["result"]["mode"] == "dry_run"
    assert "keepass.exe" in updated["result"]["excluded_apps"]

    invalid = _call("caelus.update_desktop_control", {"mode": "turbo"}, 3)
    assert invalid["error"]["code"] == -32602
