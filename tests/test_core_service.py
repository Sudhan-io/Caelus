"""Unit and integration tests for headless CaelusCoreService."""

import ast
import asyncio
import os
import sys
import tempfile
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core import CaelusCoreService, SingleInstanceError
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.security.audit_ledger import AuditIntegrityError, AuditLedger, AuditVerificationResult
from caelus.types import ChatChunk, ChatMessage, Role


def test_zero_qt_imports_in_core_package():
    """WP-M1-01 constraint: Zero imports of PySide6, PyQt, or QtWebEngine in src/caelus/core."""
    core_dir = Path("src/caelus/core")
    prohibited = {"pyside6", "pyqt5", "pyqt6", "qtwebengine", "qtcore", "qtwidgets", "qtgui"}

    for py_file in core_dir.glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.split(".")[0].lower()
                    assert root_mod not in prohibited, f"Prohibited GUI import '{alias.name}' in {py_file}"
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    root_mod = node.module.split(".")[0].lower()
                    assert root_mod not in prohibited, f"Prohibited GUI import '{node.module}' in {py_file}"


@pytest.mark.asyncio
async def test_core_service_lifecycle_headless(tmp_path: Path):
    """CaelusCoreService starts, health checks, and stops cleanly without Qt."""
    # Use unique test SID and isolated config/data_dir to prevent host state leakage
    test_sid = "S-1-5-21-test-lifecycle-001"
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db")),
        obsidian=ObsidianConfig(enabled=False),
    )
    service = CaelusCoreService(cfg=cfg, user_sid=test_sid)

    assert service.is_running is False
    hc_before = service.health_check()
    assert hc_before["status"] == "stopped"

    await service.start()
    assert service.is_running is True

    hc_after = service.health_check()
    assert hc_after["status"] == "running"
    assert hc_after["user_sid"] == test_sid
    assert hc_after["gateway_policy"] == "local_only"

    await service.stop()
    assert service.is_running is False


@pytest.mark.asyncio
async def test_duplicate_instance_mutex_rejected(tmp_path: Path):
    """Attempting to start a second service instance with the same SID raises SingleInstanceError."""
    if sys.platform != "win32":
        pytest.skip("Win32 mutex enforcement test requires Windows")

    test_sid = "S-1-5-21-test-mutex-collision-002"
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db")),
        obsidian=ObsidianConfig(enabled=False),
    )
    service1 = CaelusCoreService(cfg=cfg, user_sid=test_sid)
    service2 = CaelusCoreService(cfg=cfg, user_sid=test_sid)

    await service1.start()
    try:
        with pytest.raises(SingleInstanceError, match="Another CaelusCoreService instance is already running"):
            await service2.start()
    finally:
        await service1.stop()


@pytest.mark.asyncio
async def test_audit_ledger_fail_closed_on_corruption():
    """Corrupted audit ledger causes CaelusCoreService.start() to fail closed with AuditIntegrityError."""
    test_sid = "S-1-5-21-test-audit-fail-003"
    mock_ledger = MagicMock()
    mock_ledger.verify_integrity.return_value = AuditVerificationResult(
        is_valid=False,
        verified_records=10,
        violation_reason="HMAC hash chain signature mismatch at record 5",
        tampered_sequence_id=5,
    )

    service = CaelusCoreService(audit_ledger=mock_ledger, user_sid=test_sid, enforce_mutex=False)

    with pytest.raises(AuditIntegrityError, match="Audit ledger corrupted on startup"):
        await service.start()

    assert service.is_running is False


@pytest.mark.asyncio
async def test_dispatch_turn_streaming(tmp_path: Path):
    """dispatch_turn streams tokens and updates history correctly."""
    test_sid = "S-1-5-21-test-dispatch-004"

    # Mock gateway
    mock_gateway = MagicMock(spec=ModelGateway)
    mock_gateway.policy = RoutingPolicy.LOCAL_ONLY

    async def fake_stream_chat(*args, **kwargs):
        for token in ["Hello", " world", "!"]:
            yield ChatChunk(text_delta=token)

    mock_gateway.stream_chat = fake_stream_chat

    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db")),
        obsidian=ObsidianConfig(enabled=False),
    )
    service = CaelusCoreService(
        cfg=cfg,
        gateway=mock_gateway,
        user_sid=test_sid,
        enforce_mutex=False,
    )
    await service.start()

    tokens = []
    async for event in service.dispatch_turn("Hi"):
        if hasattr(event, "text"):
            tokens.append(event.text)

    assert "".join(tokens) == "Hello world!"
    await service.stop()
