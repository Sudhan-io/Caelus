"""Native PySide6 Frameless Draggable Companion Mascot Window for S.H.A.M.U."""

import ctypes
import math
from typing import Optional, Union

from PySide6.QtCore import Qt, QTimer, QRectF, QPointF, QPoint, Signal
from PySide6.QtGui import (
    QPainter,
    QColor,
    QBrush,
    QPen,
    QRadialGradient,
    QPainterPath,
    QMouseEvent,
    QAction,
    QCursor,
)
from PySide6.QtWidgets import QWidget, QApplication, QLabel, QMenu

from shamu.ui.bridge import UIBridge, CompanionState


class CompanionWindow(QWidget):
    """Primary floating companion mascot window.
    
    Features:
    - Frameless, transparent background (`Qt.WA_TranslucentBackground`)
    - Always-on-top, draggable anywhere on desktop
    - Original procedural Cyber-Orca visual identity
    - 6 reactive visual states: IDLE, LISTENING, THINKING, SPEAKING, WAITING_APPROVAL, ERROR
    - Throttled event-driven animation timers for minimal idle CPU/GPU load
    - Windows display affinity exclusion (`WDA_EXCLUDEFROMCAPTURE`)
    - Right-click context menu and double-click drawer expansion
    """
    drawer_toggle_requested = Signal()
    ptt_toggle_requested = Signal()
    settings_requested = Signal()

    def __init__(
        self,
        bridge: Optional[UIBridge] = None,
        size: int = 140,
        parent=None,
    ):
        super().__init__(parent)
        self.bridge = bridge or UIBridge()
        self.mascot_size = size
        self.state = CompanionState.IDLE
        self.status_label = QLabel(self.state.value if hasattr(self.state, "value") else str(self.state), self)
        self.status_label.hide()
        self.bubble = None
        self.drawer = None
        self._is_dragging = False
        self._audio_level = 0.0
        self._tick_count = 0
        self._drag_pos: Optional[QPoint] = None

        self._init_window()
        self._init_animation()
        self._connect_signals()
        self._apply_capture_exclusion()
        self._position_default()

    def _init_window(self):
        self.setWindowTitle("SHAMU Companion")
        self.setFixedSize(self.mascot_size, self.mascot_size)
        self.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool |
            Qt.SubWindow
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setCursor(Qt.PointingHandCursor)

    def _init_animation(self):
        self.anim_timer = QTimer(self)
        self.anim_timer.timeout.connect(self._on_tick)
        self._update_timer_interval()
        self.anim_timer.start()

    def _connect_signals(self):
        if hasattr(self.bridge, "companion_state_changed"):
            self.bridge.companion_state_changed.connect(self.set_state)
        if hasattr(self.bridge, "ptt_pressed"):
            self.bridge.ptt_pressed.connect(lambda: self.set_state(CompanionState.LISTENING))
        if hasattr(self.bridge, "ptt_released"):
            self.bridge.ptt_released.connect(lambda: self.set_state(CompanionState.THINKING))
        if hasattr(self.bridge, "stream_finished"):
            self.bridge.stream_finished.connect(lambda: self.set_state(CompanionState.IDLE))
        if hasattr(self.bridge, "turn_finished"):
            self.bridge.turn_finished.connect(lambda: self.set_state(CompanionState.IDLE))

    def _apply_capture_exclusion(self):
        """Windows User32 display affinity: exclude companion from screenshots and OCR."""
        try:
            user32 = getattr(ctypes, "windll", None).user32 if hasattr(ctypes, "windll") else None
            if user32 is not None and hasattr(user32, "SetWindowDisplayAffinity"):
                WDA_EXCLUDEFROMCAPTURE = 0x00000011
                user32.SetWindowDisplayAffinity(int(self.winId()), WDA_EXCLUDEFROMCAPTURE)
        except Exception:
            pass

    def _position_default(self):
        """Places the companion comfortably in the bottom-right of the primary screen."""
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()
            x = avail.right() - self.mascot_size - 40
            y = avail.bottom() - self.mascot_size - 50
            self.move(x, y)

    def _update_timer_interval(self):
        """Dynamic throttle: 20 FPS when IDLE, 60 FPS when actively animating."""
        if self.state == CompanionState.IDLE:
            self.anim_timer.setInterval(50)  # 20 FPS (minimal CPU load)
        elif self.state in (CompanionState.LISTENING, CompanionState.SPEAKING, CompanionState.THINKING):
            self.anim_timer.setInterval(16)  # 60 FPS (ultra-smooth motion)
        else:
            self.anim_timer.setInterval(33)  # 30 FPS

    def set_state(self, state: Union[CompanionState, str]):
        """Sets the visual state and updates animation pacing."""
        if isinstance(state, str):
            try:
                state = CompanionState(state.lower())
            except ValueError:
                state = CompanionState.IDLE
        self.state = state
        if hasattr(self, "status_label"):
            self.status_label.setText(self.state.value if hasattr(self.state, "value") else str(self.state))
        self._update_timer_interval()
        self.update()

    def set_audio_level(self, level: float):
        """Sets normalized mic RMS level (0.0 to 1.0) for dynamic acoustic ripples."""
        self._audio_level = max(0.0, min(1.0, float(level)))
        self.update()

    def _on_tick(self):
        self._tick_count += 1
        self.update()

    # -------------------------------------------------------------------------
    # Mouse & Drag Interaction
    # -------------------------------------------------------------------------
    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self._is_dragging = True
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        elif event.button() == Qt.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._is_dragging and (event.buttons() & Qt.LeftButton) and self._drag_pos is not None:
            new_pos = event.globalPosition().toPoint() - self._drag_pos
            self.move(new_pos)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._is_dragging = False
        self._drag_pos = None
        event.accept()

    def closeEvent(self, event):
        if hasattr(self, "bubble") and self.bubble:
            try:
                self.bubble.close()
            except Exception:
                pass
        if hasattr(self, "drawer") and self.drawer:
            try:
                self.drawer.close()
            except Exception:
                pass
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        if event.button() == Qt.LeftButton:
            self.drawer_toggle_requested.emit()
            if hasattr(self.bridge, "drawer_toggled"):
                self.bridge.drawer_toggled.emit()
            event.accept()

    def _show_context_menu(self, global_pos: QPoint):
        menu = QMenu(self)
        menu.setStyleSheet("""
            QMenu {
                background-color: #141418;
                color: #e8fffa;
                border: 1px solid #00b4d8;
                border-radius: 6px;
                padding: 4px;
            }
            QMenu::item {
                padding: 6px 18px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #1f3a48;
                color: #78ffe2;
            }
        """)

        act_drawer = menu.addAction("📂 Open Workspace Drawer")
        act_drawer.triggered.connect(self.drawer_toggle_requested.emit)

        act_settings = menu.addAction("⚙ Audio & Voice Settings")
        act_settings.triggered.connect(self.settings_requested.emit)

        act_ptt = menu.addAction("🎤 Push to Talk")
        act_ptt.triggered.connect(self.ptt_toggle_requested.emit)

        menu.addSeparator()

        act_reset = menu.addAction("📍 Reset to Corner")
        act_reset.triggered.connect(self._position_default)

        menu.addSeparator()

        act_quit = menu.addAction("✕ Quit S.H.A.M.U.")
        act_quit.triggered.connect(QApplication.instance().quit)

        menu.exec(global_pos)

    # -------------------------------------------------------------------------
    # Procedural Cyber-Orca Mascot Vector Rendering (QPainter)
    # -------------------------------------------------------------------------
    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)

        w, h = self.width(), self.height()
        cx, cy = w / 2.0, h / 2.0
        t = self._tick_count * 0.05

        # 1. State-specific floating oscillation
        bob = math.sin(t) * 3.5 if self.state == CompanionState.IDLE else 0.0
        mcy = cy + bob

        # 2. State-driven Ambient Glow & Effects
        self._draw_state_effects(painter, cx, mcy, t)

        # 3. Cyber-Orca Fluke / Tail Fin (with gentle sway)
        self._draw_tail(painter, cx, mcy, t)

        # 4. Main Body Silhouette
        self._draw_body(painter, cx, mcy)

        # 5. Pectoral Fin
        self._draw_pectoral_fin(painter, cx, mcy)

        # 6. Dorsal Fin
        self._draw_dorsal_fin(painter, cx, mcy)

        # 7. Bioluminescent Eye & State Indicator
        self._draw_eye(painter, cx, mcy, t)

    def _draw_state_effects(self, painter: QPainter, cx: float, cy: float, t: float):
        """Draws reactive glows, acoustic rings, or hazard indicators."""
        if self.state == CompanionState.LISTENING:
            # Concentric audio-reactive acoustic pulse rings
            base_r = 46.0 + self._audio_level * 20.0
            for i, alpha in enumerate([180, 110, 50]):
                r = base_r + i * 8.0 + math.sin(t * 3.5 + i) * 3.0
                painter.setPen(QPen(QColor(120, 255, 226, alpha), 2.0 - i * 0.4))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(cx, cy), r, r)

        elif self.state == CompanionState.THINKING:
            # Orbital data particles
            orbit_angle = t * 2.5
            for i in range(3):
                a = orbit_angle + i * (2.0 * math.pi / 3.0)
                px = cx + math.cos(a) * 48.0
                py = cy + math.sin(a) * 16.0
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(0, 180, 216, 230))
                painter.drawEllipse(QPointF(px, py), 3.5, 3.5)

        elif self.state == CompanionState.SPEAKING:
            # Sonar soundwave ripples
            for i in range(2):
                wave_r = 44.0 + ((self._tick_count * 1.5 + i * 18) % 36)
                alpha = int(max(0, 160 * (1.0 - (wave_r - 44.0) / 36.0)))
                painter.setPen(QPen(QColor(0, 180, 216, alpha), 1.8))
                painter.setBrush(Qt.NoBrush)
                painter.drawEllipse(QPointF(cx, cy - 8), wave_r, wave_r * 0.7)

        elif self.state == CompanionState.WAITING_APPROVAL:
            # Amber hazard warning pulse
            pulse = (math.sin(t * 5.0) + 1.0) / 2.0
            grad = QRadialGradient(cx, cy, 54.0)
            grad.setColorAt(0.0, QColor(255, 183, 3, int(130 * pulse)))
            grad.setColorAt(1.0, QColor(255, 183, 3, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(cx, cy), 54.0, 54.0)

        elif self.state == CompanionState.ERROR:
            # Red glitch alert
            grad = QRadialGradient(cx, cy, 50.0)
            grad.setColorAt(0.0, QColor(239, 35, 60, 120))
            grad.setColorAt(1.0, QColor(239, 35, 60, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(grad)
            painter.drawEllipse(QPointF(cx, cy), 50.0, 50.0)

    def _draw_tail(self, painter: QPainter, cx: float, cy: float, t: float):
        tail_sway = math.sin(t * 1.8) * 3.5 if self.state == CompanionState.IDLE else 0.0
        tail = QPainterPath()
        tail.moveTo(cx - 32, cy + 2)
        tail.lineTo(cx - 48, cy - 10 + tail_sway)
        tail.lineTo(cx - 44, cy + 3)
        tail.lineTo(cx - 50, cy + 14 + tail_sway)
        tail.closeSubpath()

        painter.setPen(QPen(QColor(0, 180, 216, 160), 1.2))
        painter.setBrush(QColor(16, 24, 34, 240))
        painter.drawPath(tail)

    def _draw_body(self, painter: QPainter, cx: float, cy: float):
        body = QPainterPath()
        body.moveTo(cx - 32, cy)
        # Top dorsal curve
        body.cubicTo(cx - 26, cy - 24, cx + 18, cy - 24, cx + 38, cy - 6)
        # Rostrum / snout
        body.cubicTo(cx + 42, cy + 8, cx + 22, cy + 20, cx - 12, cy + 18)
        # Belly / ventral curve
        body.cubicTo(cx - 26, cy + 16, cx - 32, cy + 8, cx - 32, cy)

        # Body gradient: dark navy cyber-chassis
        grad = QRadialGradient(cx + 8, cy - 4, 45.0)
        grad.setColorAt(0.0, QColor(22, 34, 48, 250))
        grad.setColorAt(0.85, QColor(12, 18, 26, 250))
        grad.setColorAt(1.0, QColor(8, 12, 18, 255))

        painter.setPen(QPen(QColor(0, 180, 216, 210), 1.5))
        painter.setBrush(grad)
        painter.drawPath(body)

        # White cyber-patch (orca signature eyestpot/saddle)
        patch = QPainterPath()
        patch.moveTo(cx + 12, cy - 10)
        patch.cubicTo(cx + 22, cy - 14, cx + 28, cy - 8, cx + 20, cy - 5)
        patch.closeSubpath()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(230, 245, 255, 190))
        painter.drawPath(patch)

    def _draw_dorsal_fin(self, painter: QPainter, cx: float, cy: float):
        dorsal = QPainterPath()
        dorsal.moveTo(cx - 4, cy - 18)
        dorsal.lineTo(cx - 8, cy - 35)
        dorsal.lineTo(cx + 8, cy - 17)
        dorsal.closeSubpath()

        painter.setPen(QPen(QColor(0, 180, 216, 180), 1.2))
        painter.setBrush(QColor(18, 28, 40, 245))
        painter.drawPath(dorsal)

    def _draw_pectoral_fin(self, painter: QPainter, cx: float, cy: float):
        pectoral = QPainterPath()
        pectoral.moveTo(cx + 4, cy + 6)
        pectoral.lineTo(cx - 4, cy + 22)
        pectoral.lineTo(cx + 12, cy + 12)
        pectoral.closeSubpath()

        painter.setPen(QPen(QColor(0, 180, 216, 140), 1.0))
        painter.setBrush(QColor(14, 22, 32, 230))
        painter.drawPath(pectoral)

    def _draw_eye(self, painter: QPainter, cx: float, cy: float, t: float):
        eye_x = cx + 26.0
        eye_y = cy - 2.5

        if self.state == CompanionState.WAITING_APPROVAL:
            eye_color = QColor(255, 183, 3)
            eye_r = 3.6
        elif self.state == CompanionState.ERROR:
            eye_color = QColor(239, 35, 60)
            eye_r = 3.4
        elif self.state == CompanionState.LISTENING:
            eye_color = QColor(120, 255, 226)
            eye_r = 3.8
        elif self.state == CompanionState.SPEAKING:
            eye_color = QColor(144, 224, 239)
            eye_r = 3.4
        else:
            eye_color = QColor(0, 180, 216)
            eye_r = 3.0

        # Subtle bioluminescent eye pulse
        painter.setPen(Qt.NoPen)
        glow_alpha = int(120 + 80 * math.sin(t * 3.0))
        painter.setBrush(QColor(eye_color.red(), eye_color.green(), eye_color.blue(), glow_alpha))
        painter.drawEllipse(QPointF(eye_x, eye_y), eye_r + 1.5, eye_r + 1.5)

        painter.setBrush(eye_color)
        painter.drawEllipse(QPointF(eye_x, eye_y), eye_r, eye_r)
