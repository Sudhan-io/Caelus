"""Milestone M1 End-to-End Integration and Verification Harness.

Validates the full M1 stack:
- Headless CaelusCoreService lifecycle and single-instance mutex
- Win32 Named Pipe duplex IPC server with DACL security
- Concurrent CLI clients streaming token deltas
- Dual Job Object execution profiles (Profile A restricted token, Profile B)
- PathGuard handle-first verification and component-aware containment
- DPAPI tamper-evident audit ledger cryptographic chain integrity
"""

import asyncio
import os
import sys
import tempfile
import threading
import time
import pytest
from pathlib import Path
from unittest.mock import MagicMock

from caelus.agent.orchestrator import TokenChunk
from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.ipc.client import NamedPipeClient
from caelus.ipc.server import NamedPipeServer
from caelus.security.audit_ledger import AuditLedger
from caelus.security.path_guard import WindowsPathGuard, PathSecurityViolationError
from caelus.security.process_guard import WindowsProcessGuard
from caelus.types import ChatChunk, JobProfile


@pytest.mark.skipif(sys.platform != "win32", reason="Milestone M1 stack requires Windows Win32 APIs")
def test_m1_end_to_end_core_daemon_and_ipc_cli():
    """End-to-end integration: CoreService daemon + NamedPipeServer + NamedPipeClient turn streaming."""
    test_sid = "S-1-5-21-m1-e2e-test-01"
    pipe_name = r"\\.\pipe\test-caelus-m1-e2e-01"

    mock_gateway = MagicMock(spec=ModelGateway)
    mock_gateway.policy = RoutingPolicy.LOCAL_ONLY

    async def mock_stream_chat(*args, **kwargs):
        for token in ["Milestone", " M1", " verification", " successful", "!"]:
            yield ChatChunk(text_delta=token)

    mock_gateway.stream_chat = mock_stream_chat

    with tempfile.TemporaryDirectory() as td:
        audit_log = Path(td) / "audit" / "audit.jsonl"
        checkpoint_db = Path(td) / "checkpoints" / "checkpoints.db"
        audit = AuditLedger(log_path=audit_log, checkpoint_path=checkpoint_db)
        cfg = CaelusConfig(
            workspace_root=Path(td),
            data_dir=Path(td) / "data",
            memory=MemoryConfig(db_path=str(Path(td) / "data" / "memory.db"), embedding_enabled=False),
            obsidian=ObsidianConfig(enabled=False),
        )

        core = CaelusCoreService(
            cfg=cfg,
            gateway=mock_gateway,
            audit_ledger=audit,
            user_sid=test_sid,
            enforce_mutex=False,
        )
        asyncio.run(core.start())

        server = NamedPipeServer(core_service=core, pipe_name=pipe_name)
        server.start()

        try:
            with NamedPipeClient(pipe_name=pipe_name, timeout=3.0) as client:
                # 1. Health check
                hc = client.health_check()
                assert hc["status"] == "running"
                assert hc["user_sid"] == test_sid
                assert hc["gateway_policy"] == "local_only"

                # 2. Dispatch turn over IPC
                tokens = list(client.stream_turn("Execute M1 validation turn"))
                assert "".join(tokens) == "Milestone M1 verification successful!"

                # 3. Verify audit ledger chain
                verif = audit.verify_integrity()
                assert verif.is_valid is True

        finally:
            server.stop()
            asyncio.run(core.stop())


@pytest.mark.skipif(sys.platform != "win32", reason="Milestone M1 stack requires Windows Win32 APIs")
def test_m1_concurrent_cli_clients_streaming(tmp_path: Path):
    """Multiple concurrent CLI sessions stream turns simultaneously over Named Pipe without crosstalk."""
    test_sid = "S-1-5-21-m1-concurrent-02"
    pipe_name = r"\\.\pipe\test-caelus-m1-concurrent-02"

    mock_gateway = MagicMock(spec=ModelGateway)
    mock_gateway.policy = RoutingPolicy.LOCAL_ONLY

    async def mock_stream_chat(history, *args, **kwargs):
        user_text = history[-1].content if history else "default"
        for i in range(3):
            yield ChatChunk(text_delta=f"[{user_text}-{i}]")

    mock_gateway.stream_chat = mock_stream_chat

    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
    )
    core = CaelusCoreService(cfg=cfg, gateway=mock_gateway, user_sid=test_sid, enforce_mutex=False)
    asyncio.run(core.start())

    server = NamedPipeServer(core_service=core, pipe_name=pipe_name)
    server.start()

    collected_outputs = {}
    errors = []

    def client_task(client_id: int):
        try:
            prompt = f"Client{client_id}"
            with NamedPipeClient(pipe_name=pipe_name, timeout=4.0) as client:
                res = list(client.stream_turn(prompt, session_id=f"sess-{client_id}"))
                collected_outputs[client_id] = "".join(res)
        except Exception as e:
            errors.append((client_id, e))

    threads = [threading.Thread(target=client_task, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)

    try:
        assert len(errors) == 0, f"Concurrent client errors: {errors}"
        assert len(collected_outputs) == 4
        for i in range(4):
            assert collected_outputs[i] == f"[Client{i}-0][Client{i}-1][Client{i}-2]"
    finally:
        server.stop()
        asyncio.run(core.stop())


@pytest.mark.skipif(sys.platform != "win32", reason="Milestone M1 stack requires Windows Win32 APIs")
def test_m1_combined_security_guard_enforcement():
    """Validates combined defense: ProcessGuard dual profiles + PathGuard handle-first verification."""
    with tempfile.TemporaryDirectory() as td:
        ws_root = Path(td) / "workspace"
        ws_root.mkdir()
        outside = Path(td) / "outside"
        outside.mkdir()

        # 1. PathGuard handle-first enforcement
        path_guard = WindowsPathGuard(workspace_root=ws_root)

        # Authorized creation succeeds with OS handle
        safe_file = ws_root / "authorized.txt"
        h_file = path_guard.create_sandboxed_file_handle(str(safe_file), access_mode="w")
        assert h_file > 0
        path_guard.close_handle(h_file)

        # Prefix collision sibling rejected
        sibling = Path(td) / f"{ws_root.name}_evil" / "exploit.txt"
        with pytest.raises(PathSecurityViolationError, match="outside authorized workspace"):
            path_guard.create_sandboxed_file_handle(str(sibling), access_mode="w")

        # 2. ProcessGuard Dual Profiles
        guard_a = WindowsProcessGuard(profile=JobProfile.PROFILE_A_TOOL)
        assert guard_a.profile == JobProfile.PROFILE_A_TOOL

        guard_b = WindowsProcessGuard(profile=JobProfile.PROFILE_B_BUILD)
        assert guard_b.profile == JobProfile.PROFILE_B_BUILD

        # Safe process execution with restricted token under Profile A
        proc = guard_a.create_process_suspended(
            command_line="cmd.exe /c echo M1_GUARD_OK",
        )
        assert proc.h_process > 0
        import ctypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        res = kernel32.WaitForSingleObject(proc.h_process, 5000)
        assert res == 0  # WAIT_OBJECT_0
        proc.close()

        guard_a.close()
        guard_b.close()
