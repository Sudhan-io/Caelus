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

