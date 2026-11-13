"""Tests for ExecutionFirewall process protection and Windows critical system binary guard (CANON-P1-01)."""

import os
import sys
import time
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import psutil

from shamu.protocols import PermissionDeniedError, ToolExecutionError
from shamu.security.approval_manager import ApprovalManager, ApprovalResponse
from shamu.security.audit_ledger import AuditLedger
from shamu.security.firewall import (
    CRITICAL_SYSTEM_PROCESSES,
    ExecutionFirewall,
    PermissionTier,
    ProcessProtectionError,
    SecurityFirewall,
    is_critical_process_name,
)


def _create_test_firewall(ws: Path, memory_store=None) -> ExecutionFirewall:
    audit_dir = ws / ".shamu" / "audit"
    cp_dir = ws / ".shamu" / "checkpoints"
    audit_dir.mkdir(parents=True, exist_ok=True)
    cp_dir.mkdir(parents=True, exist_ok=True)
    ledger = AuditLedger(
        log_path=audit_dir / "audit.jsonl",
        checkpoint_path=cp_dir / "checkpoints.db",
        master_key=b"F" * 32,
    )
    appr_mgr = ApprovalManager()

    async def auto_approve(req):
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    appr_mgr.register_handler(auto_approve)
    return ExecutionFirewall(
        workspace_root=ws,
        approval_manager=appr_mgr,
        audit_ledger=ledger,
        memory_store=memory_store,
    )


def test_critical_process_name_helper():
    """Verify is_critical_process_name identifies critical binaries with/without .exe and case-insensitively."""
    assert is_critical_process_name("csrss.exe")
    assert is_critical_process_name("CSRSS.EXE")
    assert is_critical_process_name("csrss")
    assert is_critical_process_name("lsass.exe")
    assert is_critical_process_name("smss.exe")
    assert is_critical_process_name("services.exe")
    assert is_critical_process_name("wininit.exe")
    assert is_critical_process_name("dwm.exe")
    assert is_critical_process_name("svchost.exe")
    assert is_critical_process_name("System")
    assert is_critical_process_name("system idle process")

    # Legitimate non-critical binaries must not match
    assert not is_critical_process_name("python.exe")
    assert not is_critical_process_name("notepad.exe")
    assert not is_critical_process_name("chrome.exe")
    assert not is_critical_process_name("")
    assert not is_critical_process_name(None)


@pytest.mark.asyncio
async def test_system_and_self_pid_protection(tmp_path: Path):
    """Core system PIDs (<= 4) and current process PID must always be rejected."""
    fw = _create_test_firewall(tmp_path)

    # PID 0 (System Idle)
    with pytest.raises(ProcessProtectionError):
        await fw.execute_tool("kill_process", {"pid": 0})

    # PID 4 (System)
    with pytest.raises(ProcessProtectionError):
        await fw.execute_tool("kill_process", {"pid": 4})

    # Negative PID
    with pytest.raises(ProcessProtectionError):
        await fw.execute_tool("kill_process", {"pid": -1})

    # Current process PID
    with pytest.raises(ProcessProtectionError):
        await fw.execute_tool("kill_process", {"pid": os.getpid()})

    # Legacy evaluate_tool_call also marks these PROHIBITED
    dec_4 = fw.evaluate_tool_call("kill_process", {"pid": 4})
    assert dec_4.tier == PermissionTier.PROHIBITED
    assert not dec_4.allowed

    dec_self = fw.evaluate_tool_call("kill_process", {"pid": os.getpid()})
    assert dec_self.tier == PermissionTier.PROHIBITED
    assert not dec_self.allowed


@pytest.mark.asyncio
@pytest.mark.parametrize("binary_name", [
    "csrss.exe",
    "lsass.exe",
    "smss.exe",
    "services.exe",
    "wininit.exe",
    "winlogon.exe",
    "dwm.exe",
    "svchost.exe",
    "CSRSS.EXE",
    "lsass",
])
async def test_critical_windows_processes_blocked(tmp_path: Path, binary_name: str):
    """Mocks critical Windows system processes to verify kill_process strictly blocks them."""
    fw = _create_test_firewall(tmp_path)
    fake_pid = 7788

    mock_proc = MagicMock()
    mock_proc.is_running.return_value = True
    mock_proc.create_time.return_value = 1000.0
    mock_proc.name.return_value = binary_name
    mock_proc.exe.return_value = f"C:\\Windows\\System32\\{binary_name}"

    with patch("psutil.Process", return_value=mock_proc):
        with pytest.raises(ProcessProtectionError) as exc_info:
            await fw.execute_tool("kill_process", {"pid": fake_pid})
        assert "protected Windows critical system process" in str(exc_info.value)
        # Verify proc.terminate() was NEVER called
        assert not mock_proc.terminate.called

        # Also verify evaluate_tool_call marks it PROHIBITED
        dec = fw.evaluate_tool_call("kill_process", {"pid": fake_pid})
        assert dec.tier == PermissionTier.PROHIBITED
        assert not dec.allowed


@pytest.mark.asyncio
async def test_fail_closed_access_denied_on_process_open(tmp_path: Path):
    """Fail-closed: If psutil.Process(pid) raises AccessDenied, termination is rejected."""
    fw = _create_test_firewall(tmp_path)
    fake_pid = 8899

    with patch("psutil.Process", side_effect=psutil.AccessDenied(pid=fake_pid)):
        with pytest.raises(ProcessProtectionError) as exc_info:
            await fw.execute_tool("kill_process", {"pid": fake_pid})
        assert "fail-closed" in str(exc_info.value).lower()

        # evaluate_tool_call also fails closed
        dec = fw.evaluate_tool_call("kill_process", {"pid": fake_pid})
        assert dec.tier == PermissionTier.PROHIBITED
        assert not dec.allowed


@pytest.mark.asyncio
async def test_fail_closed_access_denied_on_name_query(tmp_path: Path):
    """Fail-closed: If proc.name() raises AccessDenied, termination is rejected."""
    fw = _create_test_firewall(tmp_path)
    fake_pid = 8899

    mock_proc = MagicMock()
    mock_proc.is_running.return_value = True
    mock_proc.create_time.return_value = 1000.0
    mock_proc.name.side_effect = psutil.AccessDenied(pid=fake_pid)

    with patch("psutil.Process", return_value=mock_proc):
        with pytest.raises(ProcessProtectionError) as exc_info:
            await fw.execute_tool("kill_process", {"pid": fake_pid})
        assert "fail-closed" in str(exc_info.value).lower()
        assert not mock_proc.terminate.called


@pytest.mark.asyncio
async def test_fail_closed_empty_process_name(tmp_path: Path):
    """Fail-closed: If process name is empty or None, termination is rejected."""
    fw = _create_test_firewall(tmp_path)
    fake_pid = 8899

    mock_proc = MagicMock()
    mock_proc.is_running.return_value = True
    mock_proc.create_time.return_value = 1000.0
    mock_proc.name.return_value = ""

    with patch("psutil.Process", return_value=mock_proc):
        with pytest.raises(ProcessProtectionError) as exc_info:
            await fw.execute_tool("kill_process", {"pid": fake_pid})
        assert "fail-closed" in str(exc_info.value).lower()
        assert not mock_proc.terminate.called


@pytest.mark.asyncio
async def test_toctou_pid_reuse_prevention(tmp_path: Path):
    """PID reuse / TOCTOU protection: If create_time changes between validation and kill, abort."""
    fw = _create_test_firewall(tmp_path)
    fake_pid = 6677

    mock_proc = MagicMock()
    mock_proc.is_running.return_value = True
    # Initial inspection returns create_time 1000.0, post-validation returns 2000.0 (different process reused PID)
    mock_proc.create_time.side_effect = [1000.0, 2000.0]
    mock_proc.name.return_value = "worker_child.exe"
    mock_proc.exe.return_value = "C:\\app\\worker_child.exe"

    with patch("psutil.Process", return_value=mock_proc):
        res = await fw.execute_tool("kill_process", {"pid": fake_pid})
        assert "not found" in res
        assert not mock_proc.terminate.called


@pytest.mark.asyncio
async def test_nonexistent_pid_graceful_handling(tmp_path: Path):
    """Non-existent process PID returns informative message without raising."""
    fw = _create_test_firewall(tmp_path)
    res = await fw.execute_tool("kill_process", {"pid": 9999999})
    assert "not found" in res


@pytest.mark.asyncio
async def test_legitimate_user_process_termination(tmp_path: Path):
    """Legitimate disposable child process is successfully validated and terminated."""
    fw = _create_test_firewall(tmp_path)

    sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        pid = sub.pid
        result = await fw.execute_tool("kill_process", {"pid": pid})
        assert "terminated successfully" in result
        time.sleep(0.2)
        assert sub.poll() is not None
    finally:
        if sub.poll() is None:
            sub.kill()


@pytest.mark.asyncio
async def test_audit_logging_on_critical_process_block(tmp_path: Path):
    """Blocked attempts on critical processes must be recorded in the audit ledger as DENIED."""
    fw = _create_test_firewall(tmp_path)
    fake_pid = 7711

    mock_proc = MagicMock()
    mock_proc.is_running.return_value = True
    mock_proc.create_time.return_value = 1000.0
    mock_proc.name.return_value = "lsass.exe"

    with patch("psutil.Process", return_value=mock_proc):
        with pytest.raises(ProcessProtectionError):
            await fw.execute_tool("kill_process", {"pid": fake_pid})

    # Read audit log
    audit_file = tmp_path / ".shamu" / "audit" / "audit.jsonl"
    assert audit_file.exists()
    content = audit_file.read_text(encoding="utf-8")
    assert "DENIED" in content
    assert "kill_process" in content
    assert "protected Windows critical system process" in content
