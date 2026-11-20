"""Windows System Tray Icon and Context Menu for CAELUS."""

from typing import Callable, Optional
from PySide6.QtGui import QIcon, QPixmap, QColor, QPainter
from PySide6.QtWidgets import QSystemTrayIcon, QMenu, QApplication


def create_default_icon() -> QIcon:
    """Generates a stylish programmatic 32x32 circular icon for the system tray."""
    pixmap = QPixmap(32, 32)
    pixmap.fill(QColor(0, 0, 0, 0))  # Transparent

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    # Circle background
    painter.setBrush(QColor("#0077b6"))
    painter.setPen(QColor("#00b4d8"))
    painter.drawEllipse(2, 2, 28, 28)

    # Letter 'C' in center
    painter.setPen(QColor("#ffffff"))
    font = painter.font()
    font.setBold(True)
    font.setPixelSize(16)
    painter.setFont(font)
    painter.drawText(pixmap.rect(), 0x0084, "C")  # AlignCenter
    painter.end()

    return QIcon(pixmap)


class CaelusTrayIcon(QSystemTrayIcon):
    """System Tray controller enabling background dock and quick actions."""

    def __init__(
        self,
        on_toggle_window: Callable[[], None],
        on_ptt: Optional[Callable[[], None]] = None,
        on_quit: Optional[Callable[[], None]] = None,
        on_toggle_ask_bar: Optional[Callable[[], None]] = None,
        on_toggle_workspace: Optional[Callable[[], None]] = None,
        on_open_settings: Optional[Callable[[], None]] = None,
        on_open_dashboard: Optional[Callable[[], None]] = None,
        parent=None,
    ):
        super().__init__(create_default_icon(), parent)
        self.setToolTip("Caelus Desktop (Active)")

        self.on_toggle_window = on_toggle_window
        self.on_ptt = on_ptt
        self.on_quit = on_quit or (lambda: None)
        self.on_toggle_ask_bar = on_toggle_ask_bar
        self.on_toggle_workspace = on_toggle_workspace
        self.on_open_settings = on_open_settings
        self.on_open_dashboard = on_open_dashboard

        self._init_menu()
        self.activated.connect(self._on_activated)

    def _init_menu(self):
        menu = QMenu()
        menu.setStyleSheet("""
            QMenu {
                background-color: #0c1a24;
                color: #e8fffa;
                border: 1px solid #1d4a48;
                border-radius: 6px;
                padding: 6px;
                font-family: ui-monospace, "Segoe UI", sans-serif;
                font-size: 12px;
            }
            QMenu::item {
                padding: 6px 20px;
                border-radius: 4px;
            }
            QMenu::item:selected {
                background-color: #0077b6;
                color: #ffffff;
            }
            QMenu::separator {
                height: 1px;
                background: #1d4a48;
                margin: 4px 0;
            }
        """)

        # 1. Primary Action: Reveal / Toggle Caelus Desktop
        show_act = menu.addAction("Open Caelus")
        show_act.triggered.connect(self.on_toggle_window)

        # 2. Control Center / Dashboard
        if self.on_open_dashboard:
            dash_act = menu.addAction("Open Dashboard...")
            dash_act.triggered.connect(self.on_open_dashboard)

        # 3. Workspace
        if self.on_toggle_workspace:
            ws_act = menu.addAction("Toggle Workspace")
            ws_act.triggered.connect(self.on_toggle_workspace)

        # 4. Settings
        if self.on_open_settings:
            settings_act = menu.addAction("Settings")
            settings_act.triggered.connect(self.on_open_settings)

        menu.addSeparator()

        quit_act = menu.addAction("Exit Caelus")
        quit_act.triggered.connect(self.on_quit)

        self.setContextMenu(menu)

    def _trigger_ask_bar(self):
        if self.on_toggle_ask_bar:
            self.on_toggle_ask_bar()
        else:
            self.on_toggle_window()

    def _on_activated(self, reason):
        # Single-click or double-click on tray icon reveals the floating companion
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.on_toggle_window()

