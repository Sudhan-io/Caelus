import asyncio
from pathlib import Path
import pytest
from caelus.protocols import PermissionDeniedError
from caelus.security.firewall import ExecutionFirewall
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.audit_ledger import AuditIntegrityError


@pytest.mark.asyncio
async def test_tier_1_read_file_autonomous_execution(tmp_path: Path):
    doc_path = tmp_path / "doc.txt"
    doc_path.write_text("Autonomous read content", encoding="utf-8")

    firewall = ExecutionFirewall(workspace_root=tmp_path)

    result = await firewall.execute_tool(
        tool_name="read_file",
        arguments={"path": str(doc_path)},
        session_id="test-session",
        turn_id="turn-1",
    )

    assert result == "Autonomous read content"

    # Verify audit ledger (two-phase: intent + completion)
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 2


@pytest.mark.asyncio
async def test_tier_2_write_file_interactive_approval(tmp_path: Path):
    out_file = tmp_path / "output.txt"
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    approval_called = False

    async def mock_handler(req: ApprovalRequest) -> ApprovalResponse:
        nonlocal approval_called
        approval_called = True
        assert req.tool_name == "write_file"
        return ApprovalResponse(request_id=req.request_id, approved=True)

    firewall.approval_manager.register_handler(mock_handler)

    result = await firewall.execute_tool(
        tool_name="write_file",
        arguments={"path": str(out_file), "content": "Approved content"},
        session_id="test-session",
        turn_id="turn-2",
    )

    assert approval_called is True
    assert out_file.exists()
    assert out_file.read_text(encoding="utf-8") == "Approved content"

    # Verify audit ledger (two-phase: intent + completion)
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 2


@pytest.mark.asyncio
async def test_tier_3_powershell_double_confirmation(tmp_path: Path, monkeypatch):
    firewall = ExecutionFirewall(workspace_root=tmp_path)
    orig_run_powershell = firewall.process_guard.run_powershell

    async def _run_powershell_with_ci_timeout(command, cwd=None, timeout_sec=60.0):
        return await orig_run_powershell(command, cwd=cwd, timeout_sec=timeout_sec)

    monkeypatch.setattr(firewall.process_guard, "run_powershell", _run_powershell_with_ci_timeout)

    async def double_confirm_handler(req: ApprovalRequest) -> ApprovalResponse:
        assert req.requires_double_confirmation is True
        return ApprovalResponse(
            request_id=req.request_id,
            approved=True,
            double_confirmed=True,
        )

    firewall.approval_manager.register_handler(double_confirm_handler)

    res = await firewall.execute_tool(
        tool_name="powershell_exec",
        arguments={"command": "Write-Output 'P3 Verified'"},
        session_id="test-session",
        turn_id="turn-3",
    )

    assert "P3 Verified" in res.stdout
    assert res.exit_code == 0

    # Verify audit ledger recorded the execution (two-phase: intent + completion)
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 2


@pytest.mark.asyncio
async def test_denied_approval_aborts_execution(tmp_path: Path):
    target_file = tmp_path / "never_created.txt"
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    async def reject_handler(req: ApprovalRequest) -> ApprovalResponse:
        return ApprovalResponse(
            request_id=req.request_id,
            approved=False,
            reason="User denied action",
        )

    firewall.approval_manager.register_handler(reject_handler)

    with pytest.raises(PermissionDeniedError, match="User denied action"):
        await firewall.execute_tool(
            tool_name="write_file",
            arguments={"path": str(target_file), "content": "Should not exist"},
        )

    assert not target_file.exists()

    # Denied event was still committed to audit trail
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 1


@pytest.mark.asyncio
async def test_path_violation_outside_workspace_rejected(tmp_path: Path):
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    with pytest.raises(PermissionDeniedError, match="outside approved workspace"):
        await firewall.execute_tool(
            tool_name="read_file",
            arguments={"path": "C:\\Windows\\System32\\drivers\\etc\\hosts"},
        )

    # Denied attempt committed to audit trail
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 1


@pytest.mark.asyncio
async def test_prohibited_tool_rejected(tmp_path: Path):
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    with pytest.raises(PermissionDeniedError, match="permanently prohibited"):
        await firewall.execute_tool(
            tool_name="format_disk",
            arguments={"drive": "C:"},
        )

    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 1


@pytest.mark.asyncio
async def test_fail_closed_on_audit_ledger_corruption(tmp_path: Path):
    doc_path = tmp_path / "doc.txt"
    doc_path.write_text("test", encoding="utf-8")

    firewall = ExecutionFirewall(workspace_root=tmp_path)

    # Run valid tool
    await firewall.execute_tool("read_file", {"path": str(doc_path)})

    # Corrupt the audit ledger line
    lines = firewall.audit_ledger.log_path.read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace("read_file", "forged_tool")
    firewall.audit_ledger.log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    # Run integrity check - marks ledger locked
    check = firewall.audit_ledger.verify_integrity()
    assert check.is_valid is False
    assert firewall.audit_ledger.is_locked is True

    # Any subsequent tool execution must fail closed
    with pytest.raises(AuditIntegrityError, match="locked"):
        await firewall.execute_tool("read_file", {"path": str(doc_path)})


@pytest.mark.asyncio
async def test_tier_3_powershell_prohibited_command_rejected_by_firewall(tmp_path: Path):
    """SEC-02: Prohibited PowerShell execution through ExecutionFirewall must be rejected and audited."""
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    async def double_confirm_handler(req: ApprovalRequest) -> ApprovalResponse:
        return ApprovalResponse(
            request_id=req.request_id,
            approved=True,
            double_confirmed=True,
        )

    firewall.approval_manager.register_handler(double_confirm_handler)

    # Attempt an ExecutionPolicy bypass
    with pytest.raises(PermissionDeniedError, match="prohibited construct"):
        await firewall.execute_tool(
            tool_name="powershell_exec",
            arguments={"command": "powershell.exe -ExecutionPolicy Bypass -Command 'Get-Process'"},
            session_id="test-session",
            turn_id="turn-ps-bypass",
        )

    # Attempt a filesystem traversal outside workspace
    with pytest.raises(PermissionDeniedError, match="prohibited construct"):
        await firewall.execute_tool(
            tool_name="powershell_exec",
            arguments={"command": r"Get-Content C:\Windows\win.ini"},
            session_id="test-session",
            turn_id="turn-ps-path",
        )

    # Pre-execution AST rejections fail closed in authorize_tool_call (1 DENY audit record each = 2 total)
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 2
    audit_lines = firewall.audit_ledger.log_path.read_text(encoding="utf-8").splitlines()
    assert len(audit_lines) == 2
    assert all('"decision": "DENY"' in line and '"outcome": "DENIED"' in line for line in audit_lines)


@pytest.mark.asyncio
async def test_cmd_exec_rejected_by_firewall(tmp_path: Path):
    """SEC-02: cmd_exec is disabled and must be rejected as an unapproved capability."""
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    with pytest.raises(PermissionDeniedError, match="not registered"):
        await firewall.execute_tool(
            tool_name="cmd_exec",
            arguments={"command": "dir"},
            session_id="test-session",
            turn_id="turn-cmd",
        )

    # Rejection was audited
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 1


@pytest.mark.asyncio
async def test_powershell_dynamic_attacks_rejected_by_firewall(tmp_path: Path):
    """SEC-02: Dynamic PowerShell evasion attempts must be rejected by ExecutionFirewall."""
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    async def double_confirm_handler(req: ApprovalRequest) -> ApprovalResponse:
        return ApprovalResponse(
            request_id=req.request_id,
            approved=True,
            double_confirmed=True,
        )

    firewall.approval_manager.register_handler(double_confirm_handler)

    # 1. Environment variable path
    with pytest.raises(PermissionDeniedError, match="prohibited construct"):
        await firewall.execute_tool(
            tool_name="powershell_exec",
            arguments={"command": r"Get-Content $env:WINDIR\win.ini"},
        )

    # 2. Dynamic invocation via &
    with pytest.raises(PermissionDeniedError, match="prohibited construct"):
        await firewall.execute_tool(
            tool_name="powershell_exec",
            arguments={"command": "$c = 'calc'; & $c"},
        )

    # 3. String concatenation
    with pytest.raises(PermissionDeniedError, match="prohibited construct"):
        await firewall.execute_tool(
            tool_name="powershell_exec",
            arguments={"command": r'"C:\Win" + "dows\win.ini"'},
        )


@pytest.mark.asyncio
async def test_powershell_foreach_object_rejected_by_firewall(tmp_path: Path):
    """SEC-02-R2-01: ForEach-Object / % method execution must be rejected fail-closed by ExecutionFirewall and audited."""
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    async def double_confirm_handler(req: ApprovalRequest) -> ApprovalResponse:
        return ApprovalResponse(
            request_id=req.request_id,
            approved=True,
            double_confirmed=True,
        )

    firewall.approval_manager.register_handler(double_confirm_handler)

    # 1. Full cmdlet name with method name
    with pytest.raises(PermissionDeniedError, match="prohibited construct"):
        await firewall.execute_tool(
            tool_name="powershell_exec",
            arguments={"command": "Get-Process -Id 123 | ForEach-Object -MemberName Kill"},
            session_id="sec02-sess",
            turn_id="turn-foreach-1",
        )

    # 2. Alias % with positional method name
    with pytest.raises(PermissionDeniedError, match="prohibited construct"):
        await firewall.execute_tool(
            tool_name="powershell_exec",
            arguments={"command": "Get-Process | % Kill"},
            session_id="sec02-sess",
            turn_id="turn-foreach-2",
        )

    # Pre-execution AST rejections fail closed in authorize_tool_call (1 DENY audit record each = 2 total)
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 2
    audit_lines = firewall.audit_ledger.log_path.read_text(encoding="utf-8").splitlines()
    assert len(audit_lines) == 2
    assert all('"decision": "DENY"' in line and '"outcome": "DENIED"' in line for line in audit_lines)


@pytest.mark.asyncio
async def test_two_phase_write_ahead_audit_logging(tmp_path: Path):
    """SEC-07: ExecutionFirewall must write intent before side effects and complete in finally."""
    import json
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    intent_recorded_during_execution = False

    def monitored_executor(args):
        nonlocal intent_recorded_during_execution
        # Read audit log while the tool is inside execution
        lines = firewall.audit_ledger.log_path.read_text(encoding="utf-8").splitlines()
        if len(lines) == 1:
            rec = json.loads(lines[0])
            if rec["action_type"] == "EXECUTE_INTENT" and rec["outcome"] == "PENDING":
                intent_recorded_during_execution = True
        return "custom execution output"

    firewall.register_custom_executor("read_file", monitored_executor)

    res = await firewall.execute_tool(
        tool_name="read_file",
        arguments={"path": str(tmp_path / "dummy.txt")},
        session_id="sess-sec07",
        turn_id="turn-1",
    )

    assert res == "custom execution output"
    assert intent_recorded_during_execution is True, "Intent must be recorded before tool execution starts"

    # Integrity verification must succeed with both records present
    verify_res = firewall.audit_ledger.verify_integrity()
    assert verify_res.is_valid is True
    assert verify_res.verified_records == 2

    lines = firewall.audit_ledger.log_path.read_text(encoding="utf-8").splitlines()
    rec1 = json.loads(lines[0])
    rec2 = json.loads(lines[1])
    assert rec1["action_type"] == "EXECUTE_INTENT"
    assert rec1["outcome"] == "PENDING"
    assert rec2["action_type"] == "EXECUTE_COMPLETE"
    assert rec2["outcome"] == "SUCCESS"


@pytest.mark.asyncio
async def test_powershell_exec_flags_and_devnull_stdin(tmp_path: Path, monkeypatch):
    """Ensure powershell_exec sets non-interactive no-profile flags and run_command defaults to DEVNULL stdin."""
    import subprocess
    import sys
    from caelus.security.process_guard import ProcessResult

    firewall = ExecutionFirewall(workspace_root=tmp_path)
    captured_ps_call = {}

    async def fake_run_command(**kwargs):
        captured_ps_call.update(kwargs)
        return ProcessResult(exit_code=0, stdout="ok", stderr="", duration_ms=1.0)

    monkeypatch.setattr(firewall.process_guard, "run_command", fake_run_command)
    await firewall.process_guard.run_powershell("Write-Output 'ok'")

    ps_args = captured_ps_call["args"]
    assert "-NoProfile" in ps_args
    assert "-NonInteractive" in ps_args
    fmt_idx = ps_args.index("-InputFormat")
    cmd_idx = ps_args.index("-Command")
    assert ps_args[fmt_idx + 1] == "None"
    assert fmt_idx < cmd_idx
    assert captured_ps_call["stdin_input"] == "Write-Output 'ok'"

    # Verify direct run_command() uses DEVNULL stdin (never inherits parent stdin) when stdin_input is None
    guard = firewall.process_guard
    monkeypatch.undo()
    import ctypes

    closed_handles = []

    class _FakeKernel32:
        def CloseHandle(self, handle):
            closed_handles.append(handle)
            return 1

        def TerminateJobObject(self, handle, exit_code):
            return 1

    fake_kernel32 = _FakeKernel32()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: fake_kernel32)
    monkeypatch.setattr(guard, "_create_job_object", lambda profile=None: 123)
    monkeypatch.setattr(guard, "_assign_process_to_job", lambda handle, pid: True)
    monkeypatch.setattr(guard, "_resume_process_threads", lambda pid: True)

    spawn_kwargs = {}

    class _FakeProc:
        pid = 9999
        returncode = 0
        _transport = None

        async def communicate(self, input=None):
            return b"ok", b""

        async def wait(self):
            return 0

    async def fake_create_subprocess_exec(*args, **kwargs):
        spawn_kwargs.update(kwargs)
        return _FakeProc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_create_subprocess_exec)
    res = await guard.run_command(
        executable="powershell.exe",
        args=["-NoProfile", "-NonInteractive", "-InputFormat", "None", "-Command", "Write-Output 'ok'"],
        cwd=tmp_path,
        stdin_input=None,
    )
    assert res.exit_code == 0
    assert spawn_kwargs["stdin"] is asyncio.subprocess.DEVNULL
    if sys.platform == "win32":
        assert spawn_kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
        assert closed_handles == [123]





