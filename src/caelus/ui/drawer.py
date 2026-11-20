"""Expandable Workspace Drawer Widget for Caelus Desktop Experience."""

from typing import Optional, Dict, Any

from PySide6.QtCore import Qt, QPropertyAnimation, QEasingCurve, QRect, Signal
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QLabel,
    QScrollArea,
    QFrame,
    QApplication,
)

from caelus.ui.theme import FLUENT_DARK_THEME
from caelus.ui.bridge import UIBridge, CompanionState
from caelus.ui.window import ChatCard, TaskPlanCard, TaskReportCard
from caelus.ui.settings_card import CompanionSettingsWidget


class CompanionWorkspaceDrawer(QWidget):
    """Full-featured expandable productivity drawer.
    
    Houses:
    - Multi-turn conversation history with Markdown rendering (ChatCard)
    - Autonomous task planning & step execution visualizer (TaskPlanCard)
    - Task execution reports (TaskReportCard)
    - Live voice transcription indicator
    - Command entry field (/plan <objective> or natural prompt)
    - PTT and Send triggers
    - Audio device & Kokoro neural voice settings panel
    - Smooth slide-out / slide-in animation from screen edge
    """
    closed = Signal()
    opened = Signal()
    settings_saved = Signal(dict)

    def __init__(self, bridge: Optional[UIBridge] = None, width: int = 440, parent=None):
        super().__init__(parent)
        self.bridge = bridge or UIBridge()
        self.drawer_width = width
        self._is_open = False
        self._auto_scroll_enabled = True

        self.current_assistant_card: Optional[ChatCard] = None
        self.current_task_card: Optional[TaskPlanCard] = None
        self.task_cards: Dict[str, TaskPlanCard] = {}

        self._init_ui()
        self._init_animation()
        self._connect_signals()

    def _init_ui(self):
        self.setWindowTitle("Caelus Workspace")
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool
        )
        self.setStyleSheet(FLUENT_DARK_THEME)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        # Header Bar
        header = QHBoxLayout()
        title_label = QLabel("<b>Caelus</b> <span style='color: #a8dadc; font-size: 11px;'>Workspace</span>", self)
        title_label.setStyleSheet("font-size: 14px; color: #00b4d8;")
        header.addWidget(title_label)

        header.addStretch()

        self.status_pill = QLabel("● Ready", self)
        self.status_pill.setObjectName("StatusPill")
        header.addWidget(self.status_pill)

        self.settings_btn = QPushButton("⚙", self)
        self.settings_btn.setFixedSize(28, 24)
        self.settings_btn.setToolTip("Audio & Voice Settings")
        self.settings_btn.setAccessibleName("Toggle Settings Panel")
        self.settings_btn.clicked.connect(self.toggle_settings)
        header.addWidget(self.settings_btn)

        self.pin_btn = QPushButton("📌", self)
        self.pin_btn.setCheckable(True)
        self.pin_btn.setFixedSize(28, 24)
        self.pin_btn.setToolTip("Toggle Always on Top")
        self.pin_btn.clicked.connect(self._toggle_always_on_top)
        header.addWidget(self.pin_btn)

        self.collapse_btn = QPushButton("⇥", self)
        self.collapse_btn.setFixedSize(28, 24)
        self.collapse_btn.setToolTip("Collapse Drawer")
        self.collapse_btn.clicked.connect(self.close_drawer)
        header.addWidget(self.collapse_btn)

        main_layout.addLayout(header)

        # Settings Panel (toggled via settings button)
        self.settings_widget = CompanionSettingsWidget(self)
        self.settings_widget.closed.connect(self.close_settings)
        self.settings_widget.settings_saved.connect(self.settings_saved.emit)
        self.settings_widget.hide()
        main_layout.addWidget(self.settings_widget, stretch=1)

        # Chat / Task History Scroll Area
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(True)
        self.chat_container = QWidget()
        self.chat_layout = QVBoxLayout(self.chat_container)
        self.chat_layout.setContentsMargins(0, 0, 0, 0)
        self.chat_layout.setSpacing(8)
        self.chat_layout.addStretch()
        self.scroll_area.setWidget(self.chat_container)

        vsb = self.scroll_area.verticalScrollBar()
        vsb.rangeChanged.connect(self._on_scroll_range_changed)
        vsb.valueChanged.connect(self._on_scroll_value_changed)
        main_layout.addWidget(self.scroll_area, stretch=1)

        # Live speech transcription ribbon
        self.live_transcript_label = QLabel(self)
        self.live_transcript_label.setWordWrap(True)
        self.live_transcript_label.setStyleSheet(
            "background-color: #16242c; color: #78ffe2; border: 1px solid #00b4d8; "
            "padding: 6px 10px; border-radius: 4px; font-size: 11px;"
        )
        self.live_transcript_label.setVisible(False)
        main_layout.addWidget(self.live_transcript_label)

        # Bottom Input Container
        self.input_container = QWidget(self)
        input_container_layout = QVBoxLayout(self.input_container)
        input_container_layout.setContentsMargins(0, 0, 0, 0)
        input_container_layout.setSpacing(0)

        input_row = QHBoxLayout()
        self.input_field = QLineEdit(self.input_container)
        self.input_field.setPlaceholderText("Message Caelus or /plan <objective>...")
        self.input_field.returnPressed.connect(self._on_send)
        input_row.addWidget(self.input_field, stretch=1)

        self.ptt_btn = QPushButton("🎤", self.input_container)
        self.ptt_btn.setObjectName("PTTButton")
        self.ptt_btn.setFixedSize(36, 36)
        self.ptt_btn.setToolTip("Push to Talk")
        self.ptt_btn.clicked.connect(self._on_ptt)
        input_row.addWidget(self.ptt_btn)

        self.send_btn = QPushButton("Send", self.input_container)
        self.send_btn.setFixedHeight(36)
        self.send_btn.clicked.connect(self._on_send)
        input_row.addWidget(self.send_btn)

        input_container_layout.addLayout(input_row)
        main_layout.addWidget(self.input_container)

    def _init_animation(self):
        self.anim = QPropertyAnimation(self, b"geometry")
        self.anim.setDuration(220)
        self.anim.setEasingCurve(QEasingCurve.OutCubic)

    def _connect_signals(self):
        if hasattr(self.bridge, "chunk_received"):
            self.bridge.chunk_received.connect(self._on_chunk)
        if hasattr(self.bridge, "token_chunk"):
            self.bridge.token_chunk.connect(self._on_chunk)
        if hasattr(self.bridge, "status_updated"):
            self.bridge.status_updated.connect(self._on_status)
        if hasattr(self.bridge, "stream_finished"):
            self.bridge.stream_finished.connect(self._on_stream_finished)
        if hasattr(self.bridge, "turn_reset"):
            self.bridge.turn_reset.connect(self.clear_partial)
        if hasattr(self.bridge, "clear_partial"):
            self.bridge.clear_partial.connect(self.clear_partial)

        # Task Planning & Execution signal connections
        if hasattr(self.bridge, "task_plan_created"):
            self.bridge.task_plan_created.connect(self._on_task_plan_created)
            try:
                self.bridge.task_plan_created[object].connect(self._on_task_plan_created)
            except Exception:
                pass

        if hasattr(self.bridge, "task_step_progress"):
            self.bridge.task_step_progress.connect(self._on_task_step_progress)
            try:
                self.bridge.task_step_progress[object].connect(self._on_task_step_progress)
            except Exception:
                pass

        if hasattr(self.bridge, "task_plan_completed"):
            self.bridge.task_plan_completed.connect(self._on_task_plan_completed)
            try:
                self.bridge.task_plan_completed[object].connect(self._on_task_plan_completed)
            except Exception:
                pass

        if hasattr(self.bridge, "task_plan_approval_requested"):
            self.bridge.task_plan_approval_requested.connect(self._on_task_plan_approval_requested)
        if hasattr(self.bridge, "task_plan_report"):
            self.bridge.task_plan_report.connect(self.display_task_report)

        if hasattr(self.bridge, "drawer_toggled"):
            self.bridge.drawer_toggled.connect(self.toggle_drawer)

    # -------------------------------------------------------------------------
    # Drawer Slide-Out & Collapse Mechanics
    # -------------------------------------------------------------------------
    def open_drawer(self):
        """Slides drawer out from the right edge of the screen."""
        screen = QApplication.primaryScreen()
        if not screen:
            self.show()
            return

        avail = screen.availableGeometry()
        target_height = min(720, int(avail.height() * 0.85))
        y = avail.top() + (avail.height() - target_height) // 2

        start_rect = QRect(avail.right(), y, self.drawer_width, target_height)
        end_rect = QRect(avail.right() - self.drawer_width - 8, y, self.drawer_width, target_height)

        self.setGeometry(start_rect)
        self.show()
        self.raise_()
        self.activateWindow()

        self.anim.stop()
        self.anim.setStartValue(start_rect)
        self.anim.setEndValue(end_rect)
        self.anim.start()

        self._is_open = True
        self.opened.emit()

    def close_drawer(self):
        """Slides drawer into the right screen edge and hides."""
        if not self.isVisible():
            self._is_open = False
            return

        curr_geo = self.geometry()
        screen = self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else curr_geo

        end_rect = QRect(avail.right(), curr_geo.y(), self.drawer_width, curr_geo.height())

        self.anim.stop()
        self.anim.setStartValue(curr_geo)
        self.anim.setEndValue(end_rect)
        self.anim.finished.connect(self._on_close_anim_finished)
        self.anim.start()

        self._is_open = False
        self.closed.emit()

    def _on_close_anim_finished(self):
        try:
            self.anim.finished.disconnect(self._on_close_anim_finished)
        except Exception:
            pass
        self.hide()

    def toggle_drawer(self):
        if self._is_open and self.isVisible():
            self.close_drawer()
        else:
            self.open_drawer()

    def is_open(self) -> bool:
        return self._is_open

    def is_expanded(self) -> bool:
        """Returns True if the drawer is actively expanded and visible."""
        return self._is_open and self.isVisible()

    def expand(self):
        """Immediately expands the drawer (test & programmatic interface)."""
        self._is_open = True
        self.show()
        self.raise_()
        self.opened.emit()

    def collapse(self):
        """Immediately collapses and hides the drawer (test & programmatic interface)."""
        self._is_open = False
        self.anim.stop()
        self.hide()
        self.closed.emit()

    def toggle(self) -> bool:
        """Toggles drawer expansion state and returns new state."""
        if self.is_expanded():
            self.collapse()
        else:
            self.expand()
        return self.is_expanded()

    def open_settings(self):
        """Opens drawer and reveals the settings panel."""
        if not self._is_open or not self.isVisible():
            self.open_drawer()
        self.scroll_area.hide()
        self.live_transcript_label.hide()
        self.input_container.hide()
        self.settings_widget.show()

    def close_settings(self):
        """Hides settings panel and restores conversation view."""
        self.settings_widget.hide()
        self.scroll_area.show()
        self.input_container.show()

    def toggle_settings(self):
        """Toggles between conversation view and settings panel."""
        if self.settings_widget.isVisible():
            self.close_settings()
        else:
            self.open_settings()

    def _toggle_always_on_top(self, checked: bool):
        flags = self.windowFlags()
        if checked:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()

    # -------------------------------------------------------------------------
    # Chat & Messaging Methods
    # -------------------------------------------------------------------------
    def add_user_message(self, text: str):
        if text.strip() == "/clear":
            self.clear_messages()
            return
        card = ChatCard(text, is_user=True, parent=self.chat_container)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self._scroll_to_bottom()

    def add_assistant_message(self, text: str):
        card = ChatCard(text, is_user=False, parent=self.chat_container)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self._scroll_to_bottom()

    def clear_messages(self):
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.current_assistant_card = None
        self.current_task_card = None
        self.task_cards.clear()

    def start_assistant_turn(self):
        self.current_assistant_card = ChatCard("", is_user=False, parent=self.chat_container)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, self.current_assistant_card)
        self._scroll_to_bottom()

    def _on_chunk(self, delta: str):
        if self.current_assistant_card is None:
            self.start_assistant_turn()
        self.current_assistant_card.append_text(delta)
        self._scroll_to_bottom()

    def _on_status(self, status_text: str):
        self.status_pill.setText(f"● {status_text}")

    def _on_stream_finished(self):
        if self.current_assistant_card is not None:
            self.current_assistant_card.finalize()
        self.current_assistant_card = None

    def clear_partial(self):
        if self.current_assistant_card is not None:
            self.current_assistant_card.clear_text()

    def show_live_transcription(self, text: str):
        if text and text.strip():
            self.live_transcript_label.setText(f"🎤 {text.strip()}")
            self.live_transcript_label.setVisible(True)
        else:
            self.live_transcript_label.setVisible(False)

    def _on_send(self):
        text = self.input_field.text().strip()
        if not text:
            return
        self.input_field.clear()
        if hasattr(self.bridge, "user_message_sent"):
            self.bridge.user_message_sent.emit(text)

    def _on_ptt(self):
        if hasattr(self.bridge, "ptt_clicked"):
            self.bridge.ptt_clicked.emit()

    # -------------------------------------------------------------------------
    # Task Planning & Execution Card Support
    # -------------------------------------------------------------------------
    def add_task_plan(self, plan_or_id: Any, objective: str = "", total_steps: int = 0) -> TaskPlanCard:
        if hasattr(plan_or_id, "id") and hasattr(plan_or_id, "objective"):
            plan_id = plan_or_id.id
            obj = plan_or_id.objective
            steps = len(getattr(plan_or_id, "steps", []))
            card = TaskPlanCard(plan_id, obj, total_steps=steps, bridge=self.bridge, parent=self.chat_container)
            card.populate_from_plan(plan_or_id)
        elif isinstance(plan_or_id, dict):
            plan_id = plan_or_id.get("plan_id") or plan_or_id.get("id") or "plan"
            obj = plan_or_id.get("objective", "") or objective or f"Plan {plan_id}"
            steps = len(plan_or_id.get("steps", [])) or total_steps
            card = TaskPlanCard(plan_id, obj, total_steps=steps, bridge=self.bridge, parent=self.chat_container)
            if "steps" in plan_or_id:
                for s in plan_or_id["steps"]:
                    sid = s.get("step_id", "") or s.get("id", "")
                    sdesc = s.get("description", "")
                    sstat = s.get("status", "pending")
                    card.add_or_update_step(str(sid), description=sdesc, status=sstat)
        else:
            plan_id = str(plan_or_id)
            obj = objective or f"Plan {plan_id}"
            card = TaskPlanCard(plan_id, obj, total_steps=total_steps, bridge=self.bridge, parent=self.chat_container)

        self.current_task_card = card
        self.task_cards[plan_id] = card
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self._scroll_to_bottom()
        return card

    def update_step_progress(self, plan_id: str, step_id: str, status: str, detail: str = ""):
        """Updates progress on a specific plan's step."""
        card = self.task_cards.get(plan_id) or self.current_task_card
        if card:
            card.update_step_status(str(step_id), str(status), str(detail))
            self._scroll_to_bottom()

    def add_task_report(self, report: Any) -> TaskReportCard:
        """Adds a task report card to the drawer."""
        return self.display_task_report(report)

    def _on_task_plan_created(self, *args):
        if len(args) == 3:
            plan_id, objective, total_steps = args
            self.add_task_plan(plan_id, objective=objective, total_steps=total_steps)
        elif len(args) == 1:
            arg = args[0]
            if hasattr(arg, "id") and hasattr(arg, "objective"):
                self.add_task_plan(arg)
            elif hasattr(arg, "plan_id") and hasattr(arg, "objective"):
                self.add_task_plan(arg.plan_id, objective=arg.objective, total_steps=getattr(arg, "total_steps", 0))
            elif isinstance(arg, dict):
                self.add_task_plan(arg.get("id", "plan"), objective=arg.get("objective", ""), total_steps=arg.get("total_steps", 0))
            else:
                self.add_task_plan(str(arg))

    def _on_task_step_progress(self, *args):
        step_id = ""
        status = "in_progress"
        detail = ""

        if len(args) == 3:
            step_id, status, detail = args
        elif len(args) == 1:
            ev = args[0]
            if hasattr(ev, "step_id"):
                step_id = ev.step_id
                event_name = type(ev).__name__
                if "Completed" in event_name:
                    status = "completed"
                    detail = getattr(ev, "result", "")
                elif "Failed" in event_name:
                    status = "failed"
                    detail = getattr(ev, "error", "")
                elif "WaitingApproval" in event_name:
                    status = "waiting_approval"
                    detail = getattr(ev, "tool_name", "")
                else:
                    status = "in_progress"
                    detail = getattr(ev, "step_title", "")
            elif isinstance(ev, dict):
                step_id = ev.get("step_id", "")
                status = ev.get("status", "in_progress")
                detail = ev.get("detail", "")

        if self.current_task_card:
            self.current_task_card.update_step_status(str(step_id), str(status), str(detail))
            self._scroll_to_bottom()

        if step_id and step_id != "plan":
            self._on_status(f"Step {step_id}: {status}")

    def _on_task_plan_completed(self, *args):
        plan_id = ""
        success = True
        summary = ""

        if len(args) == 3:
            plan_id, success, summary = args
        elif len(args) == 1:
            ev = args[0]
            if hasattr(ev, "plan_id") and hasattr(ev, "success"):
                plan_id = ev.plan_id
                success = ev.success
                summary = getattr(ev, "summary", "")
            elif hasattr(ev, "status"):
                success = (str(ev.status).lower() in ("completed", "taskstatus.completed"))
                summary = getattr(ev, "final_output", "")
                self.display_task_report(ev)
                return

        card = self.task_cards.get(plan_id, self.current_task_card)
        if card:
            card.mark_completed(success, summary)
            self._scroll_to_bottom()

        self._on_status("Plan completed" if success else "Plan failed")

    def _on_task_plan_approval_requested(self, plan: Any, future: Any):
        plan_id = getattr(plan, "id", None) or (plan if isinstance(plan, str) else "plan")
        card = self.task_cards.get(plan_id, self.current_task_card)
        if card is None:
            card = self.add_task_plan(plan)
        card.set_approval_future(future)
        self._scroll_to_bottom()

    def display_task_report(self, report: Any) -> TaskReportCard:
        card = TaskReportCard(report, parent=self.chat_container)
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self._scroll_to_bottom()
        return card

    # -------------------------------------------------------------------------
    # Auto-Scroll
    # -------------------------------------------------------------------------
    def _scroll_to_bottom(self):
        if self._auto_scroll_enabled:
            vsb = self.scroll_area.verticalScrollBar()
            vsb.setValue(vsb.maximum())

    def _on_scroll_range_changed(self, min_val: int, max_val: int):
        if self._auto_scroll_enabled:
            self.scroll_area.verticalScrollBar().setValue(max_val)

    def _on_scroll_value_changed(self, value: int):
        vsb = self.scroll_area.verticalScrollBar()
        self._auto_scroll_enabled = (value >= vsb.maximum() - 25)


# Backwards compatibility alias for WP-2.3-E verification
WorkspaceDrawer = CompanionWorkspaceDrawer
