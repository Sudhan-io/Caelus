"""Interactive Tier 3 Security Approval Modal for dangerous tool confirmations."""

import json
from typing import Any, Dict
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QTextEdit,
    QPushButton,
)
from shamu.ui.theme import FLUENT_DARK_THEME


class ApprovalModal(QDialog):
    """Prominent modal dialog requiring explicit user approval for Tier 3 actions."""

    def __init__(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        reason: str,
        timeout_seconds: int = 30,
        parent=None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Security Confirmation Required — SHAMU")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.resize(460, 360)
        self.setStyleSheet(FLUENT_DARK_THEME)

        self.timeout_remaining = timeout_seconds
        self.approved = False

        self._init_ui(tool_name, arguments, reason)
        self._init_timer()

    def _init_ui(self, tool_name: str, arguments: Dict[str, Any], reason: str):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(12)

        # Warning Title
        title_label = QLabel("⚠️ High-Risk Action Confirmation", self)
        title_label.setStyleSheet("font-size: 16px; font-weight: bold; color: #ffb703;")
        layout.addWidget(title_label)

        # Description
        desc_label = QLabel(
            f"SHAMU is requesting to execute <b>{tool_name}</b>.<br>"
            f"<span style='color: #adb5bd;'>{reason}</span>",
            self,
        )
        desc_label.setWordWrap(True)
        layout.addWidget(desc_label)

        # Code review box showing exact parameters
        layout.addWidget(QLabel("Proposed Arguments / Script:", self))
        self.code_view = QTextEdit(self)
        self.code_view.setReadOnly(True)
        self.code_view.setStyleSheet("""
            QTextEdit {
                background-color: #141418;
                border: 1px solid #3a3a46;
                border-radius: 6px;
                color: #a8dadc;
                font-family: 'Consolas', monospace;
                font-size: 12px;
                padding: 8px;
            }
        """)
        formatted_args = json.dumps(arguments, indent=2)
        self.code_view.setPlainText(formatted_args)
        layout.addWidget(self.code_view, stretch=1)

        # Countdown & Action Buttons
        button_row = QHBoxLayout()
        self.timer_label = QLabel(f"Auto-deny in {self.timeout_remaining}s", self)
        self.timer_label.setStyleSheet("color: #6c757d; font-size: 11px;")
        button_row.addWidget(self.timer_label)

        button_row.addStretch()

        self.deny_btn = QPushButton("Deny Action", self)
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
        self.approve_btn.setStyleSheet("""
            QPushButton {
                background-color: #d90429;
                color: #ffffff;
                font-weight: bold;
                border-radius: 6px;
                padding: 8px 18px;
            }
            QPushButton:hover { background-color: #ef233c; }
        """)
        self.approve_btn.clicked.connect(self._on_approve)
        button_row.addWidget(self.approve_btn)

        layout.addLayout(button_row)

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
        self.timer.stop()
        self.approved = True
        self.accept()

    def _on_deny(self):
        self.timer.stop()
        self.approved = False
        self.reject()

