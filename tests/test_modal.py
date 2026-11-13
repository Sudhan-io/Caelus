import pytest
from PySide6.QtWidgets import QApplication
from shamu.ui.modal import ApprovalModal


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_approval_modal_display(qapp):
    modal = ApprovalModal(
        tool_name="powershell_exec",
        arguments={"command": "Get-Process"},
        reason="High-risk system shell execution.",
        timeout_seconds=30,
    )

    assert "powershell_exec" in modal.code_view.toPlainText() or "Get-Process" in modal.code_view.toPlainText()
    assert modal.timeout_remaining == 30
    assert not modal.approved

    # Simulate user approval
    modal._on_approve()
    assert modal.approved is True


def test_approval_modal_denial(qapp):
    modal = ApprovalModal(
        tool_name="delete_file",
        arguments={"path": "important.txt"},
        reason="Destructive file removal.",
    )

    # Simulate user rejection
    modal._on_deny()
    assert modal.approved is False


def test_approval_modal_requires_double_confirmation(qapp):
    """SEC-05: Double confirmation modal requires explicit checkbox acknowledgement."""
    modal = ApprovalModal(
        tool_name="delete_file",
        arguments={"path": "critical.db"},
        reason="Permanent deletion.",
        requires_double_confirmation=True,
    )
    assert modal.requires_double_confirmation is True
    assert hasattr(modal, "confirm_checkbox")
    assert modal.confirm_checkbox.isChecked() is False
    assert modal.approve_btn.isEnabled() is False
    assert modal.double_confirmed is False

    # Calling _on_approve without ticking checkbox does not grant approval
    modal._on_approve()
    assert modal.approved is False
    assert modal.double_confirmed is False


def test_approval_modal_double_confirmation_success(qapp):
    """SEC-05: Ticking explicit confirmation checkbox enables approval with double_confirmed=True."""
    modal = ApprovalModal(
        tool_name="delete_file",
        arguments={"path": "critical.db"},
        reason="Permanent deletion.",
        requires_double_confirmation=True,
    )
    modal.confirm_checkbox.setChecked(True)
    assert modal.approve_btn.isEnabled() is True

    modal._on_approve()
    assert modal.approved is True
    assert modal.double_confirmed is True


