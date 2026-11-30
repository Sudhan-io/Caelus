"""Integration test verifying Rust Win32 Named Pipe Client communicates with CaelusCoreService."""

import asyncio
import os
import subprocess
import sys
import pytest
from pathlib import Path
from unittest.mock import MagicMock

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService, get_user_sid
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.ipc.server import NamedPipeServer
from caelus.security.audit_ledger import AuditLedger
from caelus.types import ChatChunk


@pytest.mark.skipif(sys.platform != "win32", reason="Win32 Named Pipe requires Windows")
def test_rust_named_pipe_client_roundtrip_with_core_service(tmp_path):
    """Starts live CaelusCoreService and runs cargo test targeting the live pipe."""
    user_sid = get_user_sid()
    pipe_name = rf"\\.\pipe\test-caelus-rust-{os.getpid()}"

    mock_gateway = MagicMock(spec=ModelGateway)
    mock_gateway.policy = RoutingPolicy.LOCAL_ONLY

    audit_log = tmp_path / "audit" / "audit.jsonl"
    checkpoint_db = tmp_path / "checkpoints" / "checkpoints.db"
    audit = AuditLedger(
        log_path=audit_log,
        checkpoint_path=checkpoint_db,
        master_key=b"0123456789abcdef0123456789abcdef",
    )

    cfg = CaelusConfig()
    core = CaelusCoreService(
        cfg=cfg,
        gateway=mock_gateway,
        audit_ledger=audit,
        firewall=MagicMock(),
        user_sid=user_sid,
        enforce_mutex=False,
    )
    core._running = True

    server = NamedPipeServer(core_service=core, pipe_name=pipe_name, user_sid="test-local-ipc")
    server.start()

    try:
        env = os.environ.copy()
        env["TEST_CAELUS_PIPE"] = pipe_name

        test_binaries = list(Path("desktop/src-tauri/target/debug/build/caelus-desktop").glob("*/out/caelus_desktop_lib-*.exe"))
        assert len(test_binaries) > 0, "Compiled Rust test binary not found"
        test_binary = str(test_binaries[0])

        res = subprocess.run(
            [test_binary, "test_live_named_pipe_roundtrip_if_configured"],
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )

        assert res.returncode == 0, f"Rust test failed:\nStdout: {res.stdout}\nStderr: {res.stderr}"
        assert "test ipc::tests::test_live_named_pipe_roundtrip_if_configured ... ok" in res.stdout
        assert "test result: ok. 1 passed" in res.stdout

    finally:
        server.stop()
