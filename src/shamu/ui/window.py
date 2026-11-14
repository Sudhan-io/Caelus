"""PySide6 Floating Companion Desktop Window for SHAMU."""

from typing import Optional, Any
from PySide6.QtCore import Qt, Signal, QObject, QTimer
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QLabel,
    QScrollArea,
    QFrame,
)
from shamu.ui.theme import FLUENT_DARK_THEME


class UIBridge(QObject):
    """Thread-safe signals for updating the GUI from worker threads."""
    user_message_sent = Signal(str)
    ptt_clicked = Signal()
    chunk_received = Signal(str)
    status_updated = Signal(str)
    stream_finished = Signal()
    approval_requested = Signal(object, object)
    turn_reset = Signal()
    clear_partial = Signal()


class ChatCard(QFrame):
    """Visual speech card for user or assistant messages."""

    def __init__(self, text: str, is_user: bool = False, debounce_ms: int = 50, parent=None):
        super().__init__(parent)
        self.setObjectName("UserCard" if is_user else "AssistantCard")
        self._raw_text = text
        self.debounce_ms = debounce_ms
        self._pending_markdown = False

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.timeout.connect(self._render_markdown)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)

        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.label)

        self._render_markdown()

    def _render_markdown(self):
        self._pending_markdown = False
        if hasattr(self.label, "setMarkdown"):
            self.label.setMarkdown(self._raw_text)
        else:
            self.label.setText(self._raw_text)

    def append_text(self, new_text: str):
        self._raw_text += new_text
        if self.debounce_ms <= 0:
            self._render_markdown()
            return

        # Progressive text update immediately without expensive markdown document re-parsing
        self.label.setText(self._raw_text)
        self._pending_markdown = True

        # Debounce full markdown parsing
        if not self._render_timer.isActive():
            self._render_timer.start(self.debounce_ms)

    def flush(self):
        """Immediately flush and render pending markdown formatting."""
        if hasattr(self, "_render_timer") and self._render_timer.isActive():
            self._render_timer.stop()
        self._render_markdown()

    def clear_text(self):
        """Immediately reset all accumulated and rendered text (e.g. on provider failover)."""
        if hasattr(self, "_render_timer") and self._render_timer.isActive():
            self._render_timer.stop()
        self._raw_text = ""
        self._pending_markdown = False
        if hasattr(self.label, "setMarkdown"):
            self.label.setMarkdown("")
        else:
            self.label.setText("")

    def finalize(self):
        """Finalize card display when streaming finishes."""
        self.flush()


class MainWindow(QMainWindow):
    """Floating companion window for SHAMU desktop interactions."""

    def __init__(self, bridge: Optional[UIBridge] = None):
        super().__init__()
        self.bridge = bridge or UIBridge()
        self.setWindowTitle("SHAMU Desktop Assistant")
        self.resize(420, 620)
        self.setStyleSheet(FLUENT_DARK_THEME)

        self.current_assistant_card: Optional[ChatCard] = None
        self._auto_scroll_enabled = True

        self._init_ui()
        self._connect_signals()

    def _init_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(14, 14, 14, 14)
        main_layout.setSpacing(10)

        # Header Bar
        header = QHBoxLayout()
        title_label = QLabel("<b>SHAMU</b>", self)
        title_label.setStyleSheet("font-size: 15px; color: #00b4d8;")
        header.addWidget(title_label)

        header.addStretch()

        self.status_pill = QLabel("● Ready", self)
        self.status_pill.setObjectName("StatusPill")
        header.addWidget(self.status_pill)

        self.pin_btn = QPushButton("📌", self)
        self.pin_btn.setCheckable(True)
        self.pin_btn.setFixedSize(30, 26)
        self.pin_btn.clicked.connect(self._toggle_always_on_top)
        header.addWidget(self.pin_btn)

        main_layout.addLayout(header)

        # Chat History Scroll Area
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

        # Bottom Input Row
        input_row = QHBoxLayout()
        self.input_field = QLineEdit(self)
        self.input_field.setPlaceholderText("Type a message or press Win+Space...")
        self.input_field.returnPressed.connect(self._on_send)
        input_row.addWidget(self.input_field, stretch=1)

        self.ptt_btn = QPushButton("🎤", self)
        self.ptt_btn.setObjectName("PTTButton")
        self.ptt_btn.setFixedSize(36, 36)
        self.ptt_btn.setToolTip("Push to Talk")
        self.ptt_btn.clicked.connect(self._on_ptt)
        input_row.addWidget(self.ptt_btn)

        self.send_btn = QPushButton("Send", self)
        self.send_btn.setFixedHeight(36)
        self.send_btn.clicked.connect(self._on_send)
        input_row.addWidget(self.send_btn)

        main_layout.addLayout(input_row)

    def _connect_signals(self):
        self.bridge.chunk_received.connect(self._on_chunk)
        self.bridge.status_updated.connect(self._on_status)
        self.bridge.stream_finished.connect(self._on_stream_finished)
        self.bridge.turn_reset.connect(self._on_turn_reset)
        self.bridge.clear_partial.connect(self.clear_partial)

    def _toggle_always_on_top(self, checked: bool):
        flags = self.windowFlags()
        if checked:
            flags |= Qt.WindowStaysOnTopHint
        else:
            flags &= ~Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)
        self.show()

    def _on_send(self):
        text = self.input_field.text().strip()
        if not text:
            return
        self.input_field.clear()
        self.bridge.user_message_sent.emit(text)

    def _on_ptt(self):
        self.bridge.ptt_clicked.emit()

    def add_user_message(self, text: str):
        if text.strip() == "/clear":
            self.clear_messages()
            return
        card = ChatCard(text, is_user=True, parent=self.chat_container)
        # Insert before bottom stretch
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self._scroll_to_bottom()

    def add_assistant_message(self, text: str):
        card = ChatCard(text, is_user=False, parent=self.chat_container)
        # Insert before bottom stretch
        self.chat_layout.insertWidget(self.chat_layout.count() - 1, card)
        self._scroll_to_bottom()

    def clear_messages(self):
        """Removes all chat cards from the conversation view."""
        while self.chat_layout.count() > 1:
            item = self.chat_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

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
        """Clears any partial tokens rendered in the current assistant card."""
        if self.current_assistant_card is not None:
            self.current_assistant_card.clear_text()

    def _on_turn_reset(self):
        """Handles mid-stream failover turn reset by clearing partial text."""
        self.clear_partial()

    def connect_hotkey(self, hotkey_listener: Any):
        """Connect hotkey listener to notify the user of registration errors."""
        if hasattr(hotkey_listener, "registration_failed"):
            hotkey_listener.registration_failed.connect(self._on_hotkey_registration_failed)

    def _on_hotkey_registration_failed(self, error_msg: str):
        self._on_status("Hotkey Conflict")

    def _scroll_to_bottom(self):
        if self._auto_scroll_enabled:
            vsb = self.scroll_area.verticalScrollBar()
            vsb.setValue(vsb.maximum())

    def _on_scroll_range_changed(self, min_val: int, max_val: int):
        """Smoothly track new content when auto-scroll is active."""
        if self._auto_scroll_enabled:
            self.scroll_area.verticalScrollBar().setValue(max_val)

    def _on_scroll_value_changed(self, value: int):
        """Pause auto-scroll if user manually scrolls up; resume when scrolled back to bottom."""
        vsb = self.scroll_area.verticalScrollBar()
        self._auto_scroll_enabled = (value >= vsb.maximum() - 25)


