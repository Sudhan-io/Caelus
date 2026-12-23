"""Unit tests for Core IPC/CLI Stabilization Pass #2."""

from __future__ import annotations

import asyncio
import builtins
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from caelus.agent.orchestrator import TokenChunk, TurnCompleted, TurnError
from caelus.config import CaelusConfig
from caelus.ipc.protocol import FrameType
from caelus.ipc.server import NamedPipeServer


def test_config_load_from_file_default_path_no_typeerror(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    cfg = CaelusConfig.load_from_file()
    assert isinstance(cfg, CaelusConfig)


def test_config_load_permission_error_does_not_create_corrupted_backup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text('{"local_model": "qwen3.5:4b"}', encoding="utf-8")

    real_open = builtins.open

    def _deny_open(file, *args, **kwargs):
        if Path(file) == cfg_path:
            raise PermissionError(13, "Permission denied", str(cfg_path))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _deny_open)
    cfg = CaelusConfig.load_from_file(cfg_path)
    assert isinstance(cfg, CaelusConfig)
    assert not (tmp_path / "config.json.corrupted").exists()


def test_config_save_to_file_atomic_no_leftover_tmp(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    cfg = CaelusConfig(local_model="qwen3.5:4b", user_name="Tester")
    cfg.save_to_file(cfg_path)

    parsed = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert parsed["local_model"] == "qwen3.5:4b"
    assert parsed["user_name"] == "Tester"
    assert list(tmp_path.glob(".config.*.tmp")) == []


def test_server_shared_external_loop_not_closed_on_stop() -> None:
    ext_loop = asyncio.new_event_loop()
    try:
        core_svc = MagicMock()
        core_svc.user_sid = "S-1-5-21-test-loop"
        core_svc.firewall = None
        server = NamedPipeServer(
            core_service=core_svc,
            pipe_name=r"\\.\pipe\caelus-test-shared-loop",
            user_sid="S-1-5-21-test-loop",
            loop=ext_loop,
        )
        assert server._owns_loop is False
        server._running = True
        server.stop()
        assert not ext_loop.is_closed()
    finally:
        if not ext_loop.is_closed():
            ext_loop.close()


@pytest.mark.asyncio
async def test_server_no_stream_delta_emitted_after_turn_error() -> None:
    loop = asyncio.get_running_loop()

    async def _fake_dispatch_turn(**kwargs):
        yield TurnError(error="boom", error_type="ProviderUnavailableError")
        yield TokenChunk(text="trailing")
        yield TurnCompleted(final_text="trailing", tool_calls_executed=0, turn_counter=1)

    core_svc = MagicMock()
    core_svc.user_sid = "S-1-5-21-test-err"
    core_svc.firewall = None
    core_svc.dispatch_turn = _fake_dispatch_turn

    server = NamedPipeServer(
        core_service=core_svc,
        pipe_name=r"\\.\pipe\caelus-test-err-stream",
        user_sid="S-1-5-21-test-err",
        loop=loop,
    )
    written_frames = []
    server._write_frame = lambda stream, frame: written_frames.append(frame)

    fake_stream = object()
    server._handle_dispatch_turn(fake_stream, 42, {"prompt": "hi", "session_id": "s-err"})

    for _ in range(50):
        await asyncio.sleep(0.01)
        if "s-err" not in server._active_turns and written_frames:
            break

    frame_types = [f.frame_type for f in written_frames]
    assert frame_types == [FrameType.ERROR]


@pytest.mark.asyncio
async def test_server_client_disconnect_denies_pending_approval() -> None:
    loop = asyncio.get_running_loop()
    core_svc = MagicMock()
    core_svc.user_sid = "S-1-5-21-test-disc"
    core_svc.firewall = None

    server = NamedPipeServer(
        core_service=core_svc,
        pipe_name=r"\\.\pipe\caelus-test-disconnect",
        user_sid="S-1-5-21-test-disc",
        loop=loop,
    )
    fake_stream = object()
    fut: asyncio.Future[dict] = loop.create_future()
    server._pending_approvals["appr-1"] = (fut, fake_stream, "s-disc")

    server._cleanup_client_approvals(fake_stream)
    await asyncio.sleep(0.01)

    assert fut.done()
    res = fut.result()
    assert res["approved"] is False
    assert res["decision"] == "deny"
    assert "appr-1" not in server._pending_approvals
