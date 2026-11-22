"""Tests validating ApprovalModal UI isolation, plain-text rendering, 60s auto-deny countdown, focus loss handling, and security tier gating (WP-2.1.3 / SEC-P0-02)."""

import html
import json
import pytest
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QKeyEvent, QCloseEvent, QFocusEvent
from PySide6.QtWidgets import QApplication

from caelus.protocols import PermissionDeniedError
from caelus.security.tool_registry import PermissionTier
from caelus.security.firewall import ExecutionFirewall
from caelus.ui.approval_modal import ApprovalModal





def test_approval_modal_standalone_opaque_top_level(qapp):
    """WP-2.1.3 (1): Guarantee modal is a standalone, opaque, top-level QDialog with Qt.WindowStaysOnTopHint and ApplicationModal."""
    modal = ApprovalModal(
        tool_name="powershell_exec",
        arguments={"command": "Get-Process"},
        reason="System inspection",
    )

    # 1. Window flags: Dialog and WindowStaysOnTopHint
    flags = modal.windowFlags()
    assert bool(flags & Qt.WindowStaysOnTopHint) is True
    assert bool(flags & Qt.Dialog) is True

    # 2. Window modality: ApplicationModal (blocks interaction with underlying companion / main window)
    assert modal.windowModality() == Qt.ApplicationModal

    # 3. Opacity guarantees (anti-clickjacking / transparent overlay prevention)
    assert modal.testAttribute(Qt.WA_OpaquePaintEvent) is True
    assert modal.autoFillBackground() is True
    assert modal.objectName() == "ApprovalModal"


def test_approval_modal_plain_text_rendering(qapp):
    """WP-2.1.3 (2): Render arguments strictly as plain text, eliminating rich-text or HTML injection exploits."""
    injection_args = {
        "command": "<script>alert('pwned')</script>",
        "style": "<style>body { display: none; }</style>",
        "html": "<a href='javascript:void(0)'>Click here</a>",
        "nested": {"param": "<img src=x onerror=alert(1)>"},
    }
    modal = ApprovalModal(
        tool_name="<script>evil_tool</script>",
        arguments=injection_args,
        reason="<b onmouseover=evil()>Dangerous Reason</b>",
    )

    # 1. Code view strictly plain text
    assert modal.code_view.isReadOnly() is True
    assert modal.code_view.acceptRichText() is False
    plain_content = modal.code_view.toPlainText()
    assert "<script>alert('pwned')</script>" in plain_content
    assert "<style>body { display: none; }</style>" in plain_content
    assert "<img src=x onerror=alert(1)>" in plain_content

    # 2. Static labels must be Qt.PlainText
    assert modal.title_label.textFormat() == Qt.PlainText
    assert modal.args_header_label.textFormat() == Qt.PlainText
    assert modal.timer_label.textFormat() == Qt.PlainText

    # 3. Dynamic description label strictly escapes tool_name and reason
    desc = modal.desc_label.text()
    assert "<script>evil_tool</script>" not in desc
    assert html.escape("<script>evil_tool</script>", quote=True) in desc
    assert "<b onmouseover=evil()>" not in desc
    assert html.escape("<b onmouseover=evil()>", quote=True) in desc


def test_approval_modal_60s_auto_deny_countdown(qapp):
    """WP-2.1.3 (3): Enforce default 60s auto-deny countdown timer with live visual countdown."""
    modal = ApprovalModal(
        tool_name="delete_file",
        arguments={"path": "temp.txt"},
        reason="Clean up",
    )

    # Default timeout is 60 seconds
    assert modal.timeout_remaining == 60
    assert "60s" in modal.timer_label.text()
    assert modal.timer.isActive() is True
    assert not modal.approved

    # Simulate 1 second elapsed
    modal._tick()
    assert modal.timeout_remaining == 59
    assert "Auto-deny in 59s" in modal.timer_label.text()

    # Simulate countdown expiration (auto-deny)
    modal.timeout_remaining = 1
    modal._tick()
    assert modal.timeout_remaining == 0
    assert modal.approved is False
    assert modal.timer.isActive() is False


def test_approval_modal_loss_of_focus_auto_deny(qapp):
    """WP-2.1.3 (3): Enforce auto-deny on loss of window activation/focus when configured."""
    modal = ApprovalModal(
        tool_name="powershell_exec",
        arguments={"command": "Restart-Service"},
        reason="Service restart",
        auto_deny_on_focus_loss=True,
    )
    assert modal.timer.isActive() is True

    # Simulate programmatic or OS loss of focus
    modal.on_loss_of_focus()
    assert modal.approved is False
    assert modal.timer.isActive() is False


def test_approval_modal_focus_out_event(qapp):
    """WP-2.1.3 (3): FocusOutEvent auto-denies when auto_deny_on_focus_loss is enabled."""
    modal = ApprovalModal(
        tool_name="kill_process",
        arguments={"pid": 1234},
        reason="Kill rogue task",
        auto_deny_on_focus_loss=True,
    )

    focus_out_ev = QFocusEvent(QEvent.Type.FocusOut)
    modal.focusOutEvent(focus_out_ev)
    assert modal.approved is False
    assert modal.timer.isActive() is False


def test_approval_modal_double_confirmation_tier3(qapp):
    """WP-2.1.3 (4): Double confirmation checkbox required for Tier 3 High-Impact tools."""
    modal = ApprovalModal(
        tool_name="delete_file",
        arguments={"path": "production.db"},
        reason="Permanent deletion of production database",
        requires_double_confirmation=True,
    )

    assert modal.requires_double_confirmation is True
    assert modal.confirm_checkbox is not None
    assert modal.confirm_checkbox.isChecked() is False
    assert modal.approve_btn.isEnabled() is False

    # Attempt approval without checking checkbox -> stays unapproved
    modal._on_approve()
    assert modal.approved is False
    assert modal.double_confirmed is False

    # Check confirmation checkbox -> enables approve button
    modal.confirm_checkbox.setChecked(True)
    assert modal.approve_btn.isEnabled() is True

    modal._on_approve()
    assert modal.approved is True
    assert modal.double_confirmed is True


def test_approval_modal_escape_and_close_events(qapp):
    """Ensure Escape key or window close immediately cancels and stops countdown."""
    modal = ApprovalModal(
        tool_name="test_tool",
        arguments={},
        reason="Test",
        timeout_seconds=60,
    )
    assert modal.timer.isActive() is True

    # Escape key
    esc_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Escape, Qt.NoModifier)
    modal.keyPressEvent(esc_ev)
    assert modal.timer.isActive() is False
    assert modal.approved is False

    # Close event
    modal2 = ApprovalModal(
        tool_name="test_tool_2",
        arguments={},
        reason="Test 2",
    )
    assert modal2.timer.isActive() is True
    close_ev = QCloseEvent()
    modal2.closeEvent(close_ev)
    assert modal2.timer.isActive() is False
    assert modal2.approved is False


def test_approval_modal_enter_key_safety(qapp):
    """Ensure Enter key does not accidentally approve unless the approve button has focus and is enabled."""
    modal = ApprovalModal(
        tool_name="powershell_exec",
        arguments={"cmd": "dir"},
        reason="Safe listing",
    )

    # Press Enter while neither approve nor deny button has focus
    enter_ev = QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Return, Qt.NoModifier)
    modal.keyPressEvent(enter_ev)
    assert modal.approved is False

    # Show modal and give approve button focus, then press Enter
    modal.show()
    modal.approve_btn.setFocus()
    modal.keyPressEvent(enter_ev)
    assert modal.approved is True
    modal.close()


@pytest.mark.asyncio
async def test_firewall_four_permission_tiers_and_prohibited_tools(tmp_path):
    """WP-2.1.3 (4): Verify 4 security tiers and hard-block PROHIBITED tools."""
    fw = ExecutionFirewall(workspace_root=tmp_path)

    # 1. Tier 1: Read-Only (Autonomous)
    dec_t1 = fw.evaluate_tool_call("read_file", {"path": "test.txt"})
    assert dec_t1.tier.canonical() == PermissionTier.TIER_1_READ_ONLY
    assert dec_t1.allowed is True
    assert dec_t1.requires_confirmation is False

    # 2. Tier 2: Mutation (Audited / Single confirmation)
    dec_t2 = fw.evaluate_tool_call("write_file", {"path": "test.txt", "content": "hi"})
    assert dec_t2.tier.canonical() == PermissionTier.TIER_2_MUTATION
    assert dec_t2.allowed is True

    # 3. Tier 3: High-Impact (Confirmation / Double confirmation)
    dec_t3 = fw.evaluate_tool_call("delete_file", {"path": "test.txt"})
    assert dec_t3.tier.canonical() == PermissionTier.TIER_3_HIGH_IMPACT
    assert dec_t3.requires_confirmation is True

    # 4. Prohibited tools: format_disk, reg_delete, disable_firewall, elevate_uac, __*
    for prohibited in ("format_disk", "reg_delete", "disable_firewall", "elevate_uac", "__hidden_hack"):
        dec_proh = fw.evaluate_tool_call(prohibited, {})
        assert dec_proh.tier == PermissionTier.PROHIBITED
        assert dec_proh.allowed is False
        assert "permanently prohibited" in dec_proh.reason

        # execute_tool must raise PermissionDeniedError
        with pytest.raises(PermissionDeniedError, match="permanently prohibited"):
            await fw.execute_tool(prohibited, {})


def test_approval_modal_decouples_from_translucent_parent(qapp):
    """WP-2.3-C (1): Guarantee ApprovalModal refuses to be parented to translucent companion widgets."""
    from PySide6.QtWidgets import QWidget

    # Simulated translucent companion widget
    companion = QWidget()
    companion.setAttribute(Qt.WA_TranslucentBackground, True)

    modal = ApprovalModal(
        tool_name="delete_file",
        arguments={"path": "important.doc"},
        reason="Delete document",
        parent=companion,
    )

    # Modal must have decoupled itself from the translucent parent
    assert modal.parent() is None
    assert modal.testAttribute(Qt.WA_TranslucentBackground) is False
    assert modal.testAttribute(Qt.WA_OpaquePaintEvent) is True
    guarantees = modal.verify_isolation_guarantees()
    assert guarantees["stays_on_top"] is True
    assert guarantees["is_application_modal"] is True
    assert guarantees["is_opaque"] is True
    assert guarantees["not_translucent"] is True
    assert guarantees["parent_is_not_translucent"] is True


def test_approval_modal_stays_on_top_and_raises_above_companion(qapp):
    """WP-2.3-C (2): Guarantee ApprovalModal stays on top of companion windows and defaults focus to Deny."""
    from PySide6.QtWidgets import QWidget

    companion = QWidget()
    companion.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.SubWindow)
    companion.setAttribute(Qt.WA_TranslucentBackground, True)
    companion.show()

    modal = ApprovalModal(
        tool_name="powershell_exec",
        arguments={"command": "Stop-Service"},
        reason="Stopping service",
    )

    try:
        modal.show()
        qapp.processEvents()
        # Verify modal window flags & modality
        assert bool(modal.windowFlags() & Qt.WindowStaysOnTopHint) is True
        assert modal.windowModality() == Qt.ApplicationModal

        # Verify initial focus is on Deny button to prevent focus trapping & accidental approval
        assert modal.deny_btn.hasFocus() is True
        assert modal.approve_btn.hasFocus() is False
    finally:
        modal.close()
        modal.deleteLater()
        companion.close()
        companion.deleteLater()
        qapp.processEvents()


def test_companion_cannot_trap_focus_away_from_approval_modal(qapp):
    """WP-2.3-C (3): Guarantee companion windows cannot trap focus or intercept events while ApprovalModal is open."""
    from PySide6.QtWidgets import QWidget, QPushButton

    companion = QWidget()
    companion.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.SubWindow)
    comp_btn = QPushButton("Companion Action", companion)
    companion.show()

    modal = ApprovalModal(
        tool_name="kill_process",
        arguments={"pid": 9999},
        reason="Terminate process",
        auto_deny_on_focus_loss=True,
    )

    try:
        modal.show()
        # Modal is application modal: blocks interaction with companion
        assert modal.windowModality() == Qt.ApplicationModal

        # Auto-deny hook works if focus is forcibly switched away
        modal.on_loss_of_focus()
        assert modal.approved is False
        assert modal.timer.isActive() is False
    finally:
        modal.close()
        modal.deleteLater()
        companion.close()
        companion.deleteLater()
        qapp.processEvents()

