"""Tests for Phase 4 workspace FileIndex RPC and ToolResultEnvelope propagation."""

from typing import Any, AsyncIterator, Dict, List

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, ToolExecuted
from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService
from caelus.ipc.protocol import Frame, FrameType
from caelus.ipc.server import NamedPipeServer
from caelus.security.firewall import ExecutionFirewall
from caelus.tools.ripgrep import list_workspace_files_safe
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall


@pytest.mark.asyncio
async def test_list_workspace_files_safe_excludes_secrets_and_build_dirs(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('ok')\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Caelus\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=123\n", encoding="utf-8")
    (tmp_path / "private.key").write_text("KEY\n", encoding="utf-8")
    (tmp_path / ".caelus").mkdir()
    (tmp_path / ".caelus" / "audit.db").write_text("db\n", encoding="utf-8")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text("x\n", encoding="utf-8")

    files = await list_workspace_files_safe(tmp_path, max_results=500, timeout_sec=5.0)
    assert "src/main.py" in files
    assert "README.md" in files
    assert ".env" not in files
    assert "private.key" not in files
    assert not any(".caelus" in f or "node_modules" in f for f in files)


def test_named_pipe_server_list_workspace_files_rpc(tmp_path):
    (tmp_path / "app.ts").write_text("export const x = 1;\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("TOKEN=abc\n", encoding="utf-8")

    cfg = CaelusConfig(workspace_root=tmp_path)
    fw = ExecutionFirewall(workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, firewall=fw, enforce_mutex=False)
    server = NamedPipeServer(core_service=svc, pipe_name=r"\\.\pipe\caelus-test-unused")

    written: List[Any] = []
    server._write_frame = lambda _stream, frame: written.append(frame)  # type: ignore[method-assign]
    try:
        req_frame = Frame(
            frame_type=FrameType.REQUEST,
            request_id=42,
            payload={"method": "caelus.list_workspace_files", "params": {"max_results": 100}},
        )
        server._dispatch_rpc_request(None, req_frame)
        import time
        deadline = time.monotonic() + 2.0
        while not written and time.monotonic() < deadline:
            time.sleep(0.01)
    finally:
        if server._loop and not server._loop.is_closed():
            server._loop.call_soon_threadsafe(server._loop.stop)
            if server._loop_thread:
                server._loop_thread.join(timeout=2.0)

    assert len(written) == 1
    payload = written[0].payload_json()
    assert payload["id"] == 42
    files = payload["result"]["files"]
    assert "app.ts" in files
    assert ".env.local" not in files


@pytest.mark.asyncio
async def test_orchestrator_emits_tool_result_envelope_with_duration(tmp_path):
    (tmp_path / "hello.txt").write_text("echo:hi\n", encoding="utf-8")

    class _ToolGateway:
        def __init__(self) -> None:
            self.calls = 0

        async def stream_chat(self, _messages, tools=None) -> AsyncIterator[ChatChunk]:
            self.calls += 1
            if self.calls == 1:
                yield ChatChunk(
                    tool_call_delta=ToolCall(id="c1", name="read_file", arguments='{"path":"hello.txt"}'),
                    finish_reason="tool_calls",
                )
            else:
                yield ChatChunk(text_delta="Done.", finish_reason="stop")

    fw = ExecutionFirewall(workspace_root=tmp_path)
    orch = AgentOrchestrator(gateway=_ToolGateway(), firewall=fw)
    events = [ev async for ev in orch.run_turn([ChatMessage(role=Role.USER, content="run")])]
    executed = [e for e in events if isinstance(e, ToolExecuted)]
    assert len(executed) == 1
    assert executed[0].duration_ms is not None
    assert executed[0].envelope is not None
    assert executed[0].envelope.tool_name == "read_file"
    assert executed[0].envelope.status == "completed"
    assert "echo:hi" in executed[0].envelope.summary


@pytest.mark.asyncio
async def test_list_workspace_files_safe_fallback_when_rg_missing(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "keep.py").write_text("ok\n", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1\n", encoding="utf-8")

    async def _no_rg(*_args, **_kwargs):
        raise __import__("caelus.protocols", fromlist=["CaelusError"]).CaelusError("rg not found")

    monkeypatch.setattr("caelus.tools.ripgrep.rg_glob_files", _no_rg)
    files = await list_workspace_files_safe(tmp_path, max_results=50, timeout_sec=3.0)
    assert "src/keep.py" in files
    assert ".env" not in files
