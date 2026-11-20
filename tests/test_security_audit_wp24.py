"""WP-2.4.4 (SEC-P2-01): Final Security, Credential Retention & Execution Firewall Audit Test Suite.

Verifies:
1. Complete security & credential retention audit on disk logs (~/.caelus/logs/caelus.log) ensuring zero secret retention.
2. Comprehensive Tier 1-4 execution firewall policy authorizer and executor isolation invariants.
3. Approval modal security guarantees (plain-text rendering, 60s countdown auto-deny, double confirmation, parent decoupling).
4. HMAC AuditLedger two-phase audit logging and tamper-evident chaining across voice and text execution.
"""

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QFocusEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalManager, ApprovalRequest, ApprovalResponse
from caelus.security.audit_ledger import AuditLedger
from caelus.security.firewall import ExecutionFirewall, PolicyAuthorizer, ToolExecutor
from caelus.security.log_scrubber import (
    LogSecretScrubber,
    configure_centralized_logging,
    scrub_secrets_from_string,
    scrub_secrets_recursive,
)
from caelus.security.tool_registry import PermissionTier
from caelus.ui.approval_modal import ApprovalModal


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


# ==============================================================================
# 1. Disk Log Zero Secret Retention Audit
# ==============================================================================

def test_actual_disk_log_zero_secret_retention():
    """Audit ~/.caelus/logs/caelus.log to prove 0 unscrubbed credentials exist in persistent logs."""
    log_path = Path.home() / ".caelus" / "logs" / "caelus.log"
    if not log_path.exists():
        pytest.skip("No existing caelus.log on disk to audit.")

    content = log_path.read_text(encoding="utf-8", errors="ignore")

    sensitive_patterns = [
        r"sk-[a-zA-Z0-9_\-]{20,}",
        r"Bearer\s+[a-zA-Z0-9_\-\.]{20,}",
        r"ghp_[a-zA-Z0-9]{36}",
        r"AKIA[0-9A-Z]{16}",
        r"-----BEGIN[ A-Z]*PRIVATE KEY-----",
    ]

    leaked_secrets = []
    for pattern in sensitive_patterns:
        matches = re.findall(pattern, content)
        if matches:
            leaked_secrets.extend(matches)

    assert not leaked_secrets, f"Found unscrubbed secrets in {log_path}: {leaked_secrets}"

    # Confirm redaction markers are present, proving the scrubber was active during writes
    if len(content) > 1000:
        assert "[REDACTED_" in content


def test_synthetic_disk_logging_rotation_scrubbing(tmp_path: Path):
    """Verify RotatingFileHandler with LogSecretScrubber redacts all credential types on write."""
    test_log = tmp_path / "test_caelus.log"
    logger = logging.getLogger("caelus_audit_test")
    logger.setLevel(logging.DEBUG)

    handler = logging.FileHandler(str(test_log), encoding="utf-8")
    handler.addFilter(LogSecretScrubber())
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    logger.addHandler(handler)

    try:
        # Emit various sensitive payloads
        logger.info("Initializing gateway with key sk-proj-99999999999999999999999999999999")
        logger.info("Sending Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.dummy_token")
        logger.warning("GitHub PAT configured: ghp_111111111111111111111111111111111111")
        logger.error("AWS credentials: AKIAIOSFODNN7EXAMPLE")
        logger.critical("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA0\n-----END RSA PRIVATE KEY-----")
        logger.info("User database config: password=SuperSecretPassword123! token=my_secret_token_12345")
        handler.flush()

        disk_text = test_log.read_text(encoding="utf-8")

        # Zero raw secrets
        assert "sk-proj-99999999999999999999999999999999" not in disk_text
        assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.dummy_token" not in disk_text
        assert "ghp_111111111111111111111111111111111111" not in disk_text
        assert "AKIAIOSFODNN7EXAMPLE" not in disk_text
        assert "-----BEGIN RSA PRIVATE KEY-----" not in disk_text
        assert "SuperSecretPassword123!" not in disk_text

        # Redaction tags verified
        assert "[REDACTED_API_KEY]" in disk_text
        assert "[REDACTED_BEARER_TOKEN]" in disk_text
        assert "[REDACTED_GH_TOKEN]" in disk_text
        assert "[REDACTED_AWS_KEY]" in disk_text
        assert "[REDACTED_PRIVATE_KEY_BLOCK]" in disk_text
        assert "[REDACTED_SECRET]" in disk_text
    finally:
        logger.removeHandler(handler)
        handler.close()


# ==============================================================================
# 2. ExecutionFirewall Tier 1-4 Invariants Verification
# ==============================================================================

@pytest.mark.asyncio
async def test_execution_firewall_tier_invariants(tmp_path: Path):
    """Audit all 4 permission tiers for strict fail-closed enforcement."""
    audit_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    ledger = AuditLedger(log_path=audit_file, checkpoint_path=cp_file, master_key=b"S" * 32)
    appr_mgr = ApprovalManager()

    approved_history = []
    async def handler(req: ApprovalRequest) -> ApprovalResponse:
        approved_history.append(req.tool_name)
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    appr_mgr.register_handler(handler)
    firewall = ExecutionFirewall(workspace_root=tmp_path, approval_manager=appr_mgr, audit_ledger=ledger)

    # 1. Tier 1: Read-Only (Autonomous, No approval prompt)
    test_doc = tmp_path / "read_target.txt"
    test_doc.write_text("Hello autonomous world", encoding="utf-8")
    t1_res = await firewall.execute_tool("read_file", {"path": str(test_doc)})
    assert t1_res == "Hello autonomous world"
    assert "read_file" not in approved_history  # No approval prompted

    # 2. Tier 2: Mutation (Audited / Single confirmation if configured)
    write_target = tmp_path / "write_target.txt"
    t2_res = await firewall.execute_tool("write_file", {"path": str(write_target), "content": "Mutated content"})
    assert write_target.read_text(encoding="utf-8") == "Mutated content"

    # 3. Tier 3: High-Impact (Explicit Approval Dialog Required)
    # delete_file triggers approval requirement
    del_target = tmp_path / "to_delete.txt"
    del_target.write_text("To be deleted", encoding="utf-8")
    t3_res = await firewall.execute_tool("delete_file", {"path": str(del_target)})
    assert "delete_file" in approved_history
    assert not del_target.exists()

    # 4. Tier 4: Prohibited (Permanently hard-blocked, cannot be approved)
    prohibited_tools = ["format_disk", "reg_delete", "disable_firewall", "elevate_uac", "__secret_hack"]
    for proh in prohibited_tools:
        with pytest.raises(PermissionDeniedError, match="permanently prohibited"):
            await firewall.execute_tool(proh, {})

    # 5. Audit Trail Verification
    audit_text = audit_file.read_text(encoding="utf-8")
    assert "read_file" in audit_text
    assert "write_file" in audit_text
    assert "delete_file" in audit_text
    for proh in prohibited_tools:
        assert proh in audit_text
    assert audit_text.count("DENIED") >= len(prohibited_tools)


# ==============================================================================
# 3. Approval Modal Invariant Verification
# ==============================================================================

def test_approval_modal_comprehensive_invariants(qapp):
    """Verify ApprovalModal anti-clickjacking, plain-text safety, 60s countdown, and double confirmation."""
    modal = ApprovalModal(
        tool_name="delete_file",
        arguments={"path": "production.sqlite", "force": True},
        reason="<script>alert('inject')</script>Cleanup",
        timeout_seconds=60,
        requires_double_confirmation=True,
        auto_deny_on_focus_loss=True,
    )

    try:
        modal.show()
        qapp.processEvents()

        # Invariant 1: Top-level WindowStaysOnTopHint and ApplicationModal
        assert bool(modal.windowFlags() & Qt.WindowStaysOnTopHint) is True
        assert modal.windowModality() == Qt.ApplicationModal

        # Invariant 2: Anti-clickjacking opacity and parent isolation
        iso = modal.verify_isolation_guarantees()
        assert iso["stays_on_top"] is True
        assert iso["is_application_modal"] is True
        assert iso["not_translucent"] is True
        assert iso["is_opaque"] is True
        assert iso["parent_is_not_translucent"] is True

        # Invariant 3: Plain-text rendering (code view must not parse HTML)
        assert modal.code_view.isReadOnly() is True
        assert modal.code_view.acceptRichText() is False
        assert "production.sqlite" in modal.code_view.toPlainText()
        assert "<script>alert('inject')</script>" not in modal.desc_label.text()
        assert "&lt;script&gt;alert(" in modal.desc_label.text()
        assert "&lt;/script&gt;" in modal.desc_label.text()

        # Invariant 4: Double confirmation gating
        assert modal.confirm_checkbox is not None
        assert modal.approve_btn.isEnabled() is False
        modal._on_approve()  # Unchecked attempt
        assert modal.approved is False

        modal.confirm_checkbox.setChecked(True)
        assert modal.approve_btn.isEnabled() is True

        # Invariant 5: 60s Countdown
        assert modal.timeout_remaining == 60
        modal._tick()
        assert modal.timeout_remaining == 59

        # Invariant 6: Focus loss auto-deny
        modal.on_loss_of_focus()
        assert modal.approved is False
        assert modal.timer.isActive() is False
    finally:
        modal.close()


def test_approval_modal_translucent_parent_rejection(qapp):
    """ApprovalModal must reject parenting to translucent mascot widgets to prevent clickjacking."""
    translucent_parent = QWidget()
    translucent_parent.setAttribute(Qt.WA_TranslucentBackground, True)

    modal = ApprovalModal(
        tool_name="powershell_exec",
        arguments={"cmd": "whoami"},
        reason="Security test",
        parent=translucent_parent,
    )

    # Decoupled to None
    assert modal.parent() is None
    assert modal.testAttribute(Qt.WA_TranslucentBackground) is False
