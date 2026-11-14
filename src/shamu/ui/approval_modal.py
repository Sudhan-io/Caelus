"""Interactive Tier 3 Security Approval Modal for dangerous tool confirmations with UI isolation (CANON-P2-01, SEC-P0-02)."""

from __future__ import annotations

import html
import json
from typing import Any, Dict, Optional
from PySide6.QtCore import Qt, QTimer, QEvent
from PySide6.QtGui import QKeyEvent, QCloseEvent
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QPushButton,
    QCheckBox,
)
from shamu.ui.theme import FLUENT_DARK_THEME


class ApprovalModal(QDialog):
    """Standalone, opaque, top-level modal dialog requiring explicit user approval for Tier 2/3 actions."""

    def __init__(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        reason: str,
        timeout_seconds: int = 60,
        requires_double_confirmation: bool = False,
        auto_deny_on_focus_loss: bool = False,
        parent=None,
    ):
        # Security Guard (SEC-P0-02 / WP-2.3-C): ApprovalModal must NEVER be embedded inside or
        # parented to a translucent companion mascot window, preventing transparency/clickjacking attacks.
        if parent is not None and getattr(parent, "testAttribute", None) and parent.testAttribute(Qt.WA_TranslucentBackground):
            parent = None

        super().__init__(parent)
        self.setObjectName("ApprovalModal")
        self.setWindowTitle("Security Confirmation Required — SHAMU")

        # Guarantee modal is a standalone, top-level QDialog with Qt.WindowStaysOnTopHint
        self.setWindowFlags(Qt.Dialog | Qt.WindowStaysOnTopHint)
        self.setWindowModality(Qt.ApplicationModal)

        # Guarantee solid opaque rendering to prevent clickjacking and transparent overlay spoofing
        self.setAttribute(Qt.WA_TranslucentBackground, False)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)
        self.setAutoFillBackground(True)
        self.setStyleSheet(FLUENT_DARK_THEME + """
            QDialog#ApprovalModal {
                background-color: #1a1a24;
                border: 2px solid #ffb703;
                border-radius: 8px;
            }
        """)
        self.resize(480, 400)

        self.tool_name = str(tool_name) if tool_name is not None else "None"
        self.arguments = arguments
        self.reason = str(reason) if reason is not None else ""
        self.timeout_remaining = timeout_seconds
        self.requires_double_confirmation = requires_double_confirmation
        self.auto_deny_on_focus_loss = auto_deny_on_focus_loss
        self.approved = False
        self.double_confirmed = False
        self.confirm_checkbox: Optional[QCheckBox] = None

        self._init_ui(self.tool_name, arguments, self.reason)
        self._init_timer()

    def _init_ui(self, tool_name: str, arguments: Dict[str, Any], reason: str):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(12)

        # Warning Title (Strictly Plain Text)
        self.title_label = QLabel("⚠️ High-Risk Action Confirmation", self)
        self.title_label.setTextFormat(Qt.PlainText)
        self.title_label.setStyleSheet("font-size: 16px; font-weight: bold; color: #ffb703;")
        layout.addWidget(self.title_label)

        # Description with strict HTML escaping to prevent rich-text / script injection
        safe_tool = html.escape(str(tool_name), quote=True)
        escaped_reason = html.escape(str(reason), quote=True)
        safe_reason = escaped_reason.replace("\r\n", "<br>").replace("\n", "<br>")

        self.desc_label = QLabel(
            f"SHAMU is requesting to execute <b>{safe_tool}</b>.<br>"
            f"<span style='color: #adb5bd;'>{safe_reason}</span>",
            self,
        )
        self.desc_label.setWordWrap(True)
        self.desc_label.setTextFormat(Qt.RichText)
        layout.addWidget(self.desc_label)

        # Code review box showing exact parameters (Strictly Plain Text)
        self.args_header_label = QLabel("Proposed Arguments / Script:", self)
        self.args_header_label.setTextFormat(Qt.PlainText)
        self.args_header_label.setStyleSheet("font-size: 12px; color: #ced4da; font-weight: 500;")
        layout.addWidget(self.args_header_label)

        self.code_view = QTextEdit(self)
        self.code_view.setReadOnly(True)
        self.code_view.setAcceptRichText(False)
        self.code_view.setStyleSheet("""
            QTextEdit {
                background-color: #141418;
                border: 1px solid #3a3a46;
                border-radius: 6px;
                color: #a8dadc;
                font-family: 'Consolas', 'Segoe UI Monospace', monospace;
                font-size: 12px;
                padding: 8px;
            }
        """)
        try:
            formatted_args = json.dumps(arguments, indent=2, default=str)
        except Exception:
            formatted_args = str(arguments)
        self.code_view.setPlainText(formatted_args)
        layout.addWidget(self.code_view, stretch=1)

        # Explicit Double-Confirmation Checkbox for Tier 3 High-Impact Actions
        if self.requires_double_confirmation:
            self.confirm_checkbox = QCheckBox(
                "I acknowledge this is a high-risk action and explicitly confirm execution",
                self,
            )
            self.confirm_checkbox.setStyleSheet("""
                QCheckBox {
                    color: #ffb703;
                    font-size: 12px;
                    font-weight: bold;
                    spacing: 8px;
                }
                QCheckBox::indicator {
                    width: 18px;
                    height: 18px;
                    border: 1px solid #ffb703;
                    border-radius: 4px;
                    background-color: #1a1a24;
                }
                QCheckBox::indicator:checked {
                    background-color: #ffb703;
                }
            """)
            self.confirm_checkbox.toggled.connect(self._on_confirm_toggled)
            layout.addWidget(self.confirm_checkbox)

        # Countdown & Action Buttons
        button_row = QHBoxLayout()
        self.timer_label = QLabel(f"Auto-deny in {self.timeout_remaining}s", self)
        self.timer_label.setTextFormat(Qt.PlainText)
        self.timer_label.setStyleSheet("color: #6c757d; font-size: 11px;")
        button_row.addWidget(self.timer_label)

        button_row.addStretch()

        self.deny_btn = QPushButton("Deny Action", self)
        self.deny_btn.setAutoDefault(True)
        self.deny_btn.setDefault(True)
        self.deny_btn.setStyleSheet("""
            QPushButton {
                background-color: #495057;
                color: #ffffff;
                border-radius: 6px;
                padding: 8px 16px;
            }
            QPushButton:hover { background-color: #6c757d; }
        """)
        self.deny_btn.clicked.connect(self._on_deny)
        button_row.addWidget(self.deny_btn)

        self.approve_btn = QPushButton("Approve & Execute", self)
        self.approve_btn.setAutoDefault(False)
        self.approve_btn.setDefault(False)
        self.approve_btn.setStyleSheet("""
            QPushButton {
                background-color: #d90429;
                color: #ffffff;
                font-weight: bold;
                border-radius: 6px;
                padding: 8px 18px;
            }
            QPushButton:hover { background-color: #ef233c; }
            QPushButton:disabled {
                background-color: #3a3a46;
                color: #6c757d;
            }
        """)
        self.approve_btn.setEnabled(not self.requires_double_confirmation)
        self.approve_btn.clicked.connect(self._on_approve)
        button_row.addWidget(self.approve_btn)

        layout.addLayout(button_row)
        self.setTabOrder(self.deny_btn, self.approve_btn)
        self.deny_btn.setFocusPolicy(Qt.StrongFocus)
        self.deny_btn.setFocus(Qt.OtherFocusReason)

    def _on_confirm_toggled(self, checked: bool):
        self.approve_btn.setEnabled(checked)

    def _init_timer(self):
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    def _tick(self):
        self.timeout_remaining -= 1
        self.timer_label.setText(f"Auto-deny in {self.timeout_remaining}s")
        if self.timeout_remaining <= 0:
            self._on_deny()

    def _on_approve(self):
        if self.requires_double_confirmation:
            if not (self.confirm_checkbox and self.confirm_checkbox.isChecked()):
                return
            self.double_confirmed = True
        self.approved = True
        self.accept()

    def _on_deny(self):
        self.reject()

    def on_loss_of_focus(self):
        """Explicit programmatic hook for focus loss auto-denial."""
        self._on_deny()

    def changeEvent(self, event: QEvent):
        """Handle window activation change; auto-deny if loss of focus occurs and enabled."""
        if event.type() == QEvent.Type.ActivationChange:
            if not self.isActiveWindow() and self.auto_deny_on_focus_loss:
                self._on_deny()
        super().changeEvent(event)

    def focusOutEvent(self, event):
        """Handle focus loss; auto-deny if configured."""
        if self.auto_deny_on_focus_loss:
            self._on_deny()
        try:
            super().focusOutEvent(event)
        except Exception:
            pass

    def reject(self):
        """Halt countdown timer and safely reject approval on Esc or explicit cancel."""
        if hasattr(self, "timer") and self.timer.isActive():
            self.timer.stop()
        self.approved = False
        self.double_confirmed = False
        super().reject()

    def accept(self):
        """Halt countdown timer on acceptance."""
        if hasattr(self, "timer") and self.timer.isActive():
            self.timer.stop()
        super().accept()

    def verify_isolation_guarantees(self) -> Dict[str, bool]:
        """Validates that anti-clickjacking and top-level isolation invariants hold."""
        flags = self.windowFlags()
        return {
            "stays_on_top": bool(flags & Qt.WindowStaysOnTopHint),
            "is_dialog": bool(flags & Qt.Dialog),
            "is_application_modal": self.windowModality() == Qt.ApplicationModal,
            "not_translucent": not self.testAttribute(Qt.WA_TranslucentBackground),
            "is_opaque": self.windowOpacity() >= 1.0,
            "parent_is_not_translucent": not (
                self.parent() is not None
                and getattr(self.parent(), "testAttribute", None)
                and self.parent().testAttribute(Qt.WA_TranslucentBackground)
            ),
        }

    def showEvent(self, event):
        """Ensure modal raises above companion windows and focus defaults safely to Deny button."""
        super().showEvent(event)
        self.raise_()
        self.activateWindow()
        if hasattr(self, "deny_btn"):
            self.deny_btn.setFocus(Qt.OtherFocusReason)

    def exec(self) -> int:
        """Executes modal while raising above companion windows and defaulting focus safely."""
        self.raise_()
        self.activateWindow()
        if hasattr(self, "deny_btn"):
            self.deny_btn.setFocus()
        return super().exec()

    def closeEvent(self, event: QCloseEvent):
        """Ensure timer is stopped when user closes the modal window."""
        if hasattr(self, "timer") and self.timer.isActive():
            self.timer.stop()
        self.approved = False
        self.double_confirmed = False
        super().closeEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        """Prevent accidental approval via Return/Enter without user intent."""
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            focus_w = self.focusWidget()
            if (self.approve_btn.hasFocus() or focus_w is self.approve_btn) and self.approve_btn.isEnabled():
                self._on_approve()
            else:
                event.ignore()
            return
        if event.key() == Qt.Key_Escape:
            self.reject()
            return
        super().keyPressEvent(event)
