from pathlib import Path
import pytest
from shamu.security.firewall import SecurityFirewall, PermissionTier, PermissionDecision
from shamu.security.audit import AuditLogger


def test_permission_tier_classification(tmp_path: Path):
    firewall = SecurityFirewall(workspace_root=tmp_path)

    # Tier 1 Safe actions
    d1 = firewall.evaluate_tool_call("read_file", {"path": str(tmp_path / "doc.txt")})
    assert d1.tier == PermissionTier.TIER_1_AUTO
    assert not d1.requires_confirmation
    assert d1.allowed

    d2 = firewall.evaluate_tool_call("get_system_metrics", {})
    assert d2.tier == PermissionTier.TIER_1_AUTO

    # Tier 2 Audited actions
    d3 = firewall.evaluate_tool_call("write_file", {"path": str(tmp_path / "notes.txt"), "content": "hi"})
    assert d3.tier == PermissionTier.TIER_2_AUDITED
    assert not d3.requires_confirmation
    assert d3.allowed

    # Tier 3 Confirmation Mandatory actions
    d4 = firewall.evaluate_tool_call("powershell_exec", {"command": "Get-Process"})
    assert d4.tier == PermissionTier.TIER_3_CONFIRMATION
    assert d4.requires_confirmation

    d5 = firewall.evaluate_tool_call("delete_file", {"path": str(tmp_path / "notes.txt")})
    assert d5.tier == PermissionTier.TIER_3_CONFIRMATION
    assert d5.requires_confirmation


def test_path_traversal_escalation(tmp_path: Path):
    firewall = SecurityFirewall(workspace_root=tmp_path)

    # Attempting to read outside workspace escalates to Tier 3
    d = firewall.evaluate_tool_call("read_file", {"path": "C:\\Windows\\System32\\cmd.exe"})
    assert d.tier == PermissionTier.TIER_3_CONFIRMATION
    assert d.requires_confirmation
    assert "outside approved workspace" in d.reason.lower()


def test_audit_logger(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    logger = AuditLogger(log_file=log_file)

    logger.log_event(
        tool_name="write_file",
        arguments={"path": "test.txt"},
        tier=PermissionTier.TIER_2_AUDITED,
        approval_status="AUTO_APPROVED",
    )

    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")
    assert "write_file" in content
    assert "TIER_2_AUDITED" in content

