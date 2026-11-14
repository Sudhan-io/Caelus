"""Floating Anchored Speech Bubble Widget for S.H.A.M.U. Companion."""

from typing import Optional, Any
from PySide6.QtCore import Qt, QTimer, QPoint, QRect, Signal
from PySide6.QtGui import (
    QPainter,
    QColor,
    QPen,
    QPainterPath,
    QEnterEvent,
)
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QApplication,
    QFrame,
)

from shamu.ui.bridge import UIBridge, CompanionState


class SpeechBubbleWidget(QWidget):
    """Floating acrylic speech bubble anchored to the companion window.
    
    Features:
    - Smart 4-way screen boundary placement (Top -> Bottom -> Right -> Left)
    - Directional tail polygon pointing toward the companion anchor
    - Progressive streaming text with debounced markdown parsing
    - Live Push-to-Talk transcription view
    - Thought-to-speech visual morphing
    - Auto-dismiss linger timer with hover cancellation
    - Micro action buttons ([📂 Drawer], [✕ Dismiss])
    """
    drawer_requested = Signal()
    dismissed = Signal()

    def __init__(
        self,
        anchor_widget: Optional[QWidget] = None,
        bridge: Optional[UIBridge] = None,
        timeout_ms: int = 5000,
        parent: Optional[QWidget] = None,
        **kwargs,
    ):
        super().__init__(parent)
        self.anchor_widget = anchor_widget
        self.bridge = bridge or UIBridge()
        self.timeout_ms = kwargs.get("timeout_ms", timeout_ms)

        self._raw_text = ""
        self._text_buffer = ""
        self._is_thought = False
        self._is_live_transcription = False
        self._hovered = False
        self._streaming = False
        self._tail_direction = "bottom"  # Tail points downwards by default (bubble is above anchor)

        self._init_ui()
        self._init_timer()
        self._connect_signals()

    def _init_ui(self):
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool |
            Qt.SubWindow
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMinimumWidth(220)
        self.setMaximumWidth(380)
        self.setMinimumHeight(70)
        self.setMaximumHeight(320)

        # Outer layout leaving padding for the bubble tail
        self.outer_layout = QVBoxLayout(self)
        self.outer_layout.setContentsMargins(10, 10, 10, 16)  # extra bottom margin for tail
        self.outer_layout.setSpacing(0)

        # Acrylic Bubble Body
        self.bubble_frame = QFrame(self)
        self.bubble_frame.setObjectName("BubbleFrame")
        self.bubble_frame.setStyleSheet("""
            QFrame#BubbleFrame {
                background-color: rgba(18, 22, 30, 0.95);
                border: 1px solid rgba(0, 180, 216, 0.45);
                border-radius: 10px;
            }
        """)

        frame_layout = QVBoxLayout(self.bubble_frame)
        frame_layout.setContentsMargins(12, 10, 12, 8)
        frame_layout.setSpacing(6)

        # Header Ribbon
        header_layout = QHBoxLayout()
        header_layout.setSpacing(6)

        self.tag_label = QLabel("● SHAMU", self.bubble_frame)
        self.tag_label.setStyleSheet("font-size: 11px; font-weight: bold; color: #00b4d8;")
        header_layout.addWidget(self.tag_label)

        header_layout.addStretch()

        self.drawer_btn = QPushButton("📂 Drawer", self.bubble_frame)
        self.drawer_btn.setFixedSize(64, 20)
        self.drawer_btn.setStyleSheet("""
            QPushButton {
                background-color: #1a2c38;
                color: #a8dadc;
                border: 1px solid #00b4d8;
                border-radius: 3px;
                font-size: 10px;
                padding: 1px 4px;
            }
            QPushButton:hover {
                background-color: #244254;
                color: #ffffff;
            }
        """)
        self.drawer_btn.clicked.connect(self._on_drawer_clicked)
        header_layout.addWidget(self.drawer_btn)

        self.close_btn = QPushButton("✕", self.bubble_frame)
        self.close_btn.setFixedSize(20, 20)
        self.close_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: #adb5bd;
                border: none;
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton:hover {
                color: #ef233c;
            }
        """)
        self.close_btn.clicked.connect(self.hide_bubble)
        header_layout.addWidget(self.close_btn)

        frame_layout.addLayout(header_layout)

        # Scrollable Text Container
        self.scroll_area = QScrollArea(self.bubble_frame)
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setStyleSheet("background: transparent; border: none;")

        self.text_container = QWidget()
        self.text_layout = QVBoxLayout(self.text_container)
        self.text_layout.setContentsMargins(0, 0, 0, 0)

        self.text_label = QLabel(self.text_container)
        self.text_label.setWordWrap(True)
        self.text_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.text_label.setStyleSheet("color: #e8fffa; font-size: 12px; line-height: 1.4;")
        self.text_layout.addWidget(self.text_label)
        self.label = self.text_label

        self.scroll_area.setWidget(self.text_container)
        frame_layout.addWidget(self.scroll_area)

        self.outer_layout.addWidget(self.bubble_frame)

    def _init_timer(self):
        self.dismiss_timer = QTimer(self)
        self.dismiss_timer.setSingleShot(True)
        self.dismiss_timer.timeout.connect(self._on_dismiss_timeout)

    def _connect_signals(self):
        if hasattr(self.bridge, "chunk_received"):
            self.bridge.chunk_received.connect(self.append_text)
        if hasattr(self.bridge, "token_chunk"):
            self.bridge.token_chunk.connect(self.append_text)
        if hasattr(self.bridge, "thought_chunk"):
            self.bridge.thought_chunk.connect(self.append_thought)
        if hasattr(self.bridge, "clear_partial"):
            self.bridge.clear_partial.connect(self.clear_text)
        if hasattr(self.bridge, "stream_finished"):
            self.bridge.stream_finished.connect(self.on_stream_finished)
        if hasattr(self.bridge, "turn_finished"):
            self.bridge.turn_finished.connect(self.on_stream_finished)
        if hasattr(self.bridge, "turn_reset"):
            self.bridge.turn_reset.connect(self.clear_text)

    # -------------------------------------------------------------------------
    # Spatial Boundary Avoidance & Tail Calculation
    # -------------------------------------------------------------------------
    def update_position(self):
        """Positions the bubble around the anchor widget with screen edge clamping."""
        if not self.anchor_widget:
            return

        anchor_geo = self.anchor_widget.frameGeometry()
        screen = self.anchor_widget.screen() or QApplication.primaryScreen()
        if not screen:
            return

        avail = screen.availableGeometry()
        bw, bh = self.width(), self.height()
        gap = 12

        # Candidate 1: Above anchor
        cand_x = anchor_geo.center().x() - bw // 2
        cand_y = anchor_geo.top() - bh - gap

        direction = "bottom"  # Tail points downwards to anchor below

        if cand_y < avail.top() + gap:
            # Candidate 2: Below anchor
            cand_y = anchor_geo.bottom() + gap
            direction = "top"  # Tail points upwards to anchor above
            if cand_y + bh > avail.bottom() - gap:
                # Candidate 3: Left or Right of anchor
                if anchor_geo.left() - bw - gap >= avail.left() + gap:
                    cand_x = anchor_geo.left() - bw - gap
                    cand_y = anchor_geo.center().y() - bh // 2
                    direction = "right"
                else:
                    cand_x = anchor_geo.right() + gap
                    cand_y = anchor_geo.center().y() - bh // 2
                    direction = "left"

        # Clamp horizontal position inside available screen
        cand_x = max(avail.left() + gap, min(cand_x, avail.right() - bw - gap))
        cand_y = max(avail.top() + gap, min(cand_y, avail.bottom() - bh - gap))

        self._tail_direction = direction
        self._update_tail_margins(direction)
        self.move(cand_x, cand_y)
        self.update()

    def _update_tail_margins(self, direction: str):
        """Adjusts outer margins to allocate room for the pointing tail polygon."""
        if direction == "bottom":
            self.outer_layout.setContentsMargins(10, 10, 10, 16)
        elif direction == "top":
            self.outer_layout.setContentsMargins(10, 16, 10, 10)
        elif direction == "right":
            self.outer_layout.setContentsMargins(10, 10, 16, 10)
        elif direction == "left":
            self.outer_layout.setContentsMargins(16, 10, 10, 10)

    # -------------------------------------------------------------------------
    # Text Streaming & Thought Morphing
    # -------------------------------------------------------------------------
    def show_message(self, text: str, is_thought: bool = False, duration_ms: Optional[int] = None):
        """Displays a message in the speech bubble with auto-dismiss."""
        self.dismiss_timer.stop()
        self._raw_text = text
        self._is_thought = is_thought
        self._is_live_transcription = False
        self._streaming = False

        self._update_tag()
        self._render_text()
        self.adjustSize()
        self.update_position()
        self.show()

        if duration_ms is None:
            # Auto-calculate linger dwell time based on text length (clamp 2.5s to 8.0s)
            duration_ms = max(2500, min(8000, int(1800 + len(text) * 28)))

        if not self._hovered:
            self.dismiss_timer.start(duration_ms)

    def append_text(self, token: str):
        """Appends streaming response tokens, morphing thought clouds into speech."""
        self.dismiss_timer.stop()
        self._streaming = True
        self._is_live_transcription = False

        if self._is_thought:
            # Morph from thought cloud into speech bubble on first response token
            self._is_thought = False
            self._raw_text = ""

        self._raw_text += token
        self._update_tag()
        self._render_text()
        self.adjustSize()
        self.update_position()
        if not self.isVisible():
            self.show()

    def append_thought(self, token: str):
        """Appends streaming reasoning / thought tokens."""
        self.dismiss_timer.stop()
        self._streaming = True
        self._is_thought = True
        self._raw_text += token
        self._update_tag()
        self._render_text()
        self.adjustSize()
        self.update_position()
        if not self.isVisible():
            self.show()

    def show_live_transcription(self, text: str):
        """Displays live incoming speech transcription during active PTT."""
        self.dismiss_timer.stop()
        self._raw_text = text
        self._is_thought = False
        self._is_live_transcription = True
        self._streaming = True
        self._update_tag()
        self._render_text()
        self.adjustSize()
        self.update_position()
        if not self.isVisible():
            self.show()

    def clear_text(self):
        """Clears accumulated text immediately."""
        self._raw_text = ""
        self._render_text()

    def on_stream_finished(self):
        """Finalizes streaming and starts auto-dismiss dwell timer."""
        self._streaming = False
        if self._raw_text:
            duration_ms = max(2500, min(8000, int(1800 + len(self._raw_text) * 28)))
            if not self._hovered:
                self.dismiss_timer.start(duration_ms)
        else:
            self.hide_bubble()

    def hide_bubble(self):
        """Closes the speech bubble."""
        self.dismiss_timer.stop()
        self._streaming = False
        self.hide()
        self.dismissed.emit()

    def _update_tag(self):
        if self._is_live_transcription:
            self.tag_label.setText("🎤 Listening...")
            self.tag_label.setStyleSheet("font-size: 11px; font-weight: bold; color: #78ffe2;")
        elif self._is_thought:
            self.tag_label.setText("💭 Thinking...")
            self.tag_label.setStyleSheet("font-size: 11px; font-weight: bold; color: #a8dadc;")
        else:
            self.tag_label.setText("● SHAMU")
            self.tag_label.setStyleSheet("font-size: 11px; font-weight: bold; color: #00b4d8;")

    def _render_text(self):
        self._text_buffer = self._raw_text
        self.text_label.setText(self._raw_text)

    def set_text(self, text: str):
        """Displays text in speech bubble and starts auto-dismiss timer."""
        self._raw_text = text
        self._text_buffer = text
        self._render_text()
        self.show()
        if self.anchor_widget:
            self.update_position()
        if self.timeout_ms > 0:
            self.dismiss_timer.start(self.timeout_ms)

    def append_token(self, token: str):
        """Appends a streaming token and refreshes auto-dismiss timer."""
        self._raw_text += token
        self._text_buffer = self._raw_text
        self._render_text()
        self.show()
        if self.anchor_widget:
            self.update_position()
        if self.timeout_ms > 0:
            self.dismiss_timer.start(self.timeout_ms)

    def dismiss(self):
        """Dismisses the speech bubble."""
        self.hide_bubble()

    def closeEvent(self, event):
        self.dismiss_timer.stop()
        event.accept()

    def _on_drawer_clicked(self):
        self.drawer_requested.emit()
        if hasattr(self.bridge, "drawer_toggled"):
            self.bridge.drawer_toggled.emit()

    def _on_dismiss_timeout(self):
        if not self._hovered and not self._streaming:
            self.hide_bubble()

    # -------------------------------------------------------------------------
    # Hover Pause Events
    # -------------------------------------------------------------------------
    def enterEvent(self, event: QEnterEvent):
        self._hovered = True
        self.dismiss_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        if not self._streaming and self.isVisible():
            self.dismiss_timer.start(2000)
        super().leaveEvent(event)

    # -------------------------------------------------------------------------
    # Custom Directional Pointer Tail Rendering
    # -------------------------------------------------------------------------
    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isVisible() or not self.anchor_widget:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        # Draw connecting tail polygon matching the frame background and border
        tail = QPainterPath()
        w, h = self.width(), self.height()

        if self._tail_direction == "bottom":
            tx = w // 2
            ty = h - 6
            tail.moveTo(tx - 10, ty - 10)
            tail.lineTo(tx, ty)
            tail.lineTo(tx + 10, ty - 10)
            tail.closeSubpath()
        elif self._tail_direction == "top":
            tx = w // 2
            ty = 6
            tail.moveTo(tx - 10, ty + 10)
            tail.lineTo(tx, ty)
            tail.lineTo(tx + 10, ty + 10)
            tail.closeSubpath()
        elif self._tail_direction == "right":
            tx = w - 6
            ty = h // 2
            tail.moveTo(tx - 10, ty - 10)
            tail.lineTo(tx, ty)
            tail.lineTo(tx - 10, ty + 10)
            tail.closeSubpath()
        elif self._tail_direction == "left":
            tx = 6
            ty = h // 2
            tail.moveTo(tx + 10, ty - 10)
            tail.lineTo(tx, ty)
            tail.lineTo(tx + 10, ty + 10)
            tail.closeSubpath()

        painter.setPen(QPen(QColor(0, 180, 216, 120), 1.0))
        painter.setBrush(QColor(18, 22, 30, 240))
        painter.drawPath(tail)


# Backwards compatibility alias for WP-2.3-E verification
SpeechBubble = SpeechBubbleWidget
