"""Regression tests for the top 3 confirmed bugs from docs/CAELUS_ARCH_AUDIT.md."""

from __future__ import annotations

import asyncio
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from caelus import app as caelus_app
from caelus.cli import CaelusREPL
from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService
from caelus.ipc.protocol import Frame, FrameType
from caelus.ipc.server import NamedPipeServer
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.types import ChatMessage, MemoryRecord, Role


class _MemoryStream:
    """Minimal in-memory binary stream capturing IPC Response frames."""

    def __init__(self) -> None:
        self.buf = bytearray()

    def write(self, data: bytes) -> int:
        self.buf.extend(data)
        return len(data)

    def read_frame(self) -> Frame:
        return Frame.read_from_stream(io.BytesIO(bytes(self.buf)))


def test_ensure_daemon_running_does_not_raise_nameerror_for_os(tmp_path: Path) -> None:
    """Bug 1: app.py _ensure_daemon_running() used os.environ without importing os."""
    fake_proc = MagicMock()
    fake_proc.poll.return_value = 0  # exit immediately so loop terminates fast
    fake_proc.returncode = 0

    with (
        patch("caelus.ipc.NamedPipeClient") as mock_client_cls,
        patch.object(caelus_app, "_is_valid_python_candidate", return_value=True),
        patch.object(caelus_app.subprocess, "Popen", return_value=fake_proc) as mock_popen,
        patch.object(Path, "home", return_value=tmp_path),
    ):
        mock_client = mock_client_cls.return_value
        mock_client.connect.side_effect = RuntimeError("not running")
        mock_client.close.return_value = None

        caelus_app._ensure_daemon_running(timeout_sec=0.05)

    assert mock_popen.called
    env_arg = mock_popen.call_args.kwargs.get("env")
    assert isinstance(env_arg, dict)
    assert env_arg.get("CAELUS_DAEMON_QUIET_STDERR") == "1"


@pytest.mark.asyncio
async def test_run_ptt_capture_speaks_each_flushed_sentence_in_order(tmp_path: Path) -> None:
    """Bug 2: _run_ptt_capture() passed List[str] from splitter.flush() to _speak_sentence()."""
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    svc._ptt_active = False

    spoken: list[str] = []
    emitted: list[tuple[str, dict]] = []
    svc.register_event_sink(lambda name, data: emitted.append((name, data)))

    class _FakeVP:
        def __init__(self) -> None:
            self.capture = None

        async def listen_and_transcribe(self, timeout_sec: float = 10.0) -> str:
            return "hello"

        async def speak(self, text: str) -> None:
            assert isinstance(text, str)
            spoken.append(text.strip())

    fake_vp = _FakeVP()
    svc._voice_pipeline = fake_vp

    async def _fake_dispatch_turn(session_id: str, prompt: str):
        yield SimpleNamespace(text="First sentence. Trailing fragment without period")

    with (
        patch.object(svc, "dispatch_turn", side_effect=_fake_dispatch_turn),
        patch("caelus.speech.voice_commands.VoiceCommandRouter.try_execute", return_value=None),
    ):
        await svc._run_ptt_capture("voice-ptt-test")

    errors = [d for n, d in emitted if n == "voice_state" and d.get("state") == "error"]
    assert not errors, f"Unexpected PTT voice error(s): {errors}"
    assert spoken == ["First sentence.", "Trailing fragment without period"]


def test_ipc_clear_session_clears_only_target_session_not_long_term_memory(tmp_path: Path) -> None:
    """Bug 3a: ipc/server.py had no caelus.clear_session handler; must clear only target session history."""
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    cfg.memory.db_path = tmp_path / "memory.db"
    store = SQLiteMemoryStore(cfg.memory)
    svc = CaelusCoreService(cfg=cfg, memory_store=store, enforce_mutex=False)

    # Seed two sessions + one long-term memory record
    target_msgs = [ChatMessage(role=Role.USER, content="target question")]
    other_msgs = [ChatMessage(role=Role.USER, content="other question")]
    store._sync_save_session("sess-a", target_msgs)
    store._sync_save_session("sess-b", other_msgs)
    svc._session_histories["sess-a"] = list(target_msgs)
    svc._session_histories["sess-b"] = list(other_msgs)
    asyncio.run(
        store.store(
            MemoryRecord(
                id="mem-long-term-1",
                content="Important long-term user fact",
                category="fact",
                source="test",
            )
        )
    )

    server = NamedPipeServer(core_service=svc, pipe_name="\\\\.\\pipe\\caelus-test-unused")
    stream = _MemoryStream()
    req = Frame(
        frame_type=FrameType.REQUEST,
        request_id=7,
        payload={"jsonrpc": "2.0", "id": 7, "method": "caelus.clear_session", "params": {"session_id": "sess-a"}},
    )
    try:
        server._dispatch_rpc_request(stream, req)
        resp_frame = stream.read_frame()
        payload = resp_frame.payload_json()
        assert "error" not in payload, f"RPC returned error: {payload}"
        assert payload.get("result", {}).get("cleared") is True

        assert "sess-a" not in svc._session_histories
        assert store._sync_load_session("sess-a") == []
        assert "sess-b" in svc._session_histories
        assert len(store._sync_load_session("sess-b")) == 1
        # Long-term memory must remain intact
        all_mem = asyncio.run(store.get_all())
        assert any("Important long-term user fact" in m.content for m in all_mem)
    finally:
        if server._loop is not None and server._loop.is_running():
            server._loop.call_soon_threadsafe(server._loop.stop)
        if server._loop_thread is not None:
            server._loop_thread.join(timeout=1.0)
        store.close()


def test_cli_clear_prints_error_when_ipc_call_fails() -> None:
    """Bug 3b: cli.py /clear swallowed IPC exceptions and printed 'Conversation history cleared.'."""
    buf = io.StringIO()
    console = Console(file=buf, force_terminal=False, no_color=True)
    fake_client = MagicMock()
    fake_client.call.side_effect = RuntimeError("Method 'caelus.clear_session' not found")

    repl = CaelusREPL(console=console, client=fake_client, session_id="cli-test")
    repl.history.append(ChatMessage(role=Role.USER, content="hi"))

    repl.handle_slash_command("/clear")
    output = buf.getvalue()

    assert "Method 'caelus.clear_session' not found" in output
    assert "Conversation history cleared." not in output
