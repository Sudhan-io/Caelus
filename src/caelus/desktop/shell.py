"""Caelus Native Windows Desktop Shell & Transparent Overlay Runner."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QTimer, QUrl, Qt, Slot
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

from caelus.config import CaelusConfig, get_config
from caelus.desktop.adapter import DesktopBackendAdapter
from caelus.desktop.ipc_bridge import IPCMessage, CaelusWebChannelBridge
from caelus.desktop.win32 import (
    set_display_affinity_exclude,
    set_display_affinity_none,
    set_window_clickthrough,
)
from caelus.gateway.router import ModelGateway
from caelus.memory.context_compactor import ContextCompactor
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.firewall import ExecutionFirewall
from caelus.security.approval_manager import ApprovalResponse
from caelus.speech.pipeline import VoicePipeline
from caelus.ui.approval_modal import ApprovalModal
from caelus.ui.hotkey import GlobalHotkeyListener
from caelus.ui.tray import CaelusTrayIcon

logger = logging.getLogger(__name__)


class CaelusDesktopShell(QObject):
    """Primary application controller managing transparent overlay webview, Win32 click-through, and Python backend."""

    def __init__(
        self,
        config: Optional[CaelusConfig] = None,
        model_name: Optional[str] = None,
        gateway: Optional[ModelGateway] = None,
        voice_pipeline: Optional[VoicePipeline] = None,
        firewall: Optional[ExecutionFirewall] = None,
        retriever: Optional[HybridRetriever] = None,
        compactor: Optional[ContextCompactor] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        qapp: Optional[QApplication] = None,
    ):
        super().__init__()
        self.config = config or get_config()
        if model_name:
            self.config.local_model = model_name
        self.qapp = qapp or QApplication.instance() or QApplication(sys.argv)
        self.qapp.setQuitOnLastWindowClosed(False)

        # Normalize default font point size to prevent setPointSize <= 0 (-1) warnings
        try:
            from PySide6.QtGui import QFont
            app_font = self.qapp.font()
            if app_font.pointSize() <= 0:
                app_font.setPointSize(10)
            app_font.setFamily("Segoe UI")
            self.qapp.setFont(app_font)
        except Exception:
            pass

        # 1. Initialize IPC Bridge
        self.ipc = CaelusWebChannelBridge(self)

        # 2. Initialize Backend Adapter
        self.adapter = DesktopBackendAdapter(
            bridge=self.ipc,
            config=self.config,
            gateway=gateway,
            firewall=firewall,
            voice_pipeline=voice_pipeline,
            retriever=retriever,
            compactor=compactor,
            memory_store=memory_store,
            parent=self,
        )

        # 3. WebChannel Setup
        self.web_channel = QWebChannel(self)
        self.web_channel.registerObject("caelusBridge", self.ipc)

        # 4. Construct Transparent Overlay Window
        self.overlay_view = QWebEngineView()
        self._init_overlay_window()

        # 5. Native Windows Global Hotkey Listener
        self.hotkey_listener = GlobalHotkeyListener(parent=self)
        self._init_hotkeys()

        # 6. Windows System Tray
        self.tray = CaelusTrayIcon(
            on_toggle_window=self.reveal_companion,
            on_ptt=self._on_tray_ptt,
            on_quit=self.quit,
            on_toggle_ask_bar=self.toggle_ask_bar,
            on_toggle_workspace=self.toggle_workspace,
            on_open_settings=self.open_settings,
            on_open_dashboard=self.open_dashboard,
            parent=self.overlay_view,
        )
        self._init_tray()

        # 7. Listen for Shell-level IPC commands
        self.ipc.register_handler("shell.set_hot", self._on_set_hot)
        self.ipc.register_handler("shell.quit", lambda msg: self.quit())
        self.ipc.register_handler("shell.toggle_workspace", lambda msg: self.toggle_workspace())
        self.ipc.register_handler("shell.open_dashboard", lambda msg: self.open_dashboard())
        self.ipc.register_handler("security.approval_request", self._on_approval_request_from_core)

        # Pending approval tracking
        self._active_modal: Optional[ApprovalModal] = None
        self._dashboard_window: Optional[Any] = None

    def _init_overlay_window(self) -> None:
        """Configures the full-screen transparent click-through QWebEngineView."""
        view = self.overlay_view
        view.setWindowTitle("Caelus Desktop Overlay")
        
        # Transparent frameless always-on-top flags
        view.setWindowFlags(
            Qt.FramelessWindowHint |
            Qt.WindowStaysOnTopHint |
            Qt.Tool
        )
        view.setAttribute(Qt.WA_TranslucentBackground, True)
        view.setAttribute(Qt.WA_ShowWithoutActivating, True)
        view.page().setBackgroundColor(Qt.transparent)

        # Enable modern WebGL and local storage
        settings = view.settings()
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessRemoteUrls, True)
        settings.setAttribute(QWebEngineSettings.LocalContentCanAccessFileUrls, True)
        settings.setAttribute(QWebEngineSettings.WebGLEnabled, True)
        settings.setAttribute(QWebEngineSettings.Accelerated2dCanvasEnabled, True)

        # Attach QWebChannel
        view.page().setWebChannel(self.web_channel)

        # Position across the primary screen
        screen = self.qapp.primaryScreen()
        geo = screen.geometry()
        view.setGeometry(geo)

        # Load web entry point
        web_dir = os.path.join(os.path.dirname(__file__), "web")
        index_html = os.path.join(web_dir, "index.html")
        view.setUrl(QUrl.fromLocalFile(index_html))

    def _apply_win32_attributes(self) -> None:
        """Applies display affinity and initial click-through on the native window handle."""
        try:
            hwnd = int(self.overlay_view.winId())
            # Ensure window is visible in screen capture and Snipping Tool (WDA_NONE = 0x00)
            set_display_affinity_none(hwnd)
            # Default state: full click-through so background windows receive clicks
            set_window_clickthrough(hwnd, True)
            logger.info("Win32 attributes applied to overlay hwnd %s (clickthrough=True, affinity=0x00)", hwnd)
        except Exception as e:
            logger.warning("Failed to apply Win32 attributes on overlay window: %s", e)

    def _init_hotkeys(self) -> None:
        """Connect global hotkeys to PTT and Ask Bar toggle actions."""
        self.hotkey_listener.ask_bar_triggered.connect(self.toggle_ask_bar)
        self.hotkey_listener.ptt_pressed.connect(lambda: self.ipc.postMessage(
            IPCMessage(topic="voice.ptt_press", type="command", source="shell").to_json()
        ))
        self.hotkey_listener.ptt_released.connect(lambda: self.ipc.postMessage(
            IPCMessage(topic="voice.ptt_release", type="command", source="shell").to_json()
        ))

    def _init_tray(self) -> None:
        """Wire and display system tray icon."""
        self.tray.show()

    def _on_tray_ptt(self) -> None:
        """Triggered from tray context menu."""
        self.ipc.postMessage(
            IPCMessage(topic="voice.ptt_press", type="command", source="tray").to_json()
        )

    # ------------------ Shell IPC Handlers ------------------

    def _on_set_hot(self, msg: IPCMessage) -> None:
        """Toggles Win32 click-through based on frontend hit-testing."""
        hot = bool(msg.payload.get("hot", False))
        hwnd = int(self.overlay_view.winId())
        # If hot is True, element takes clicks (clickthrough=False).
        # If hot is False, clicks pass through (clickthrough=True).
        set_window_clickthrough(hwnd, not hot)

    def _on_approval_request_from_core(self, msg: IPCMessage) -> None:
        """SEC-P0-02 Compliance: Spawns dedicated opaque modal for Tier 3 security confirmations."""
        req_id = msg.payload.get("request_id")
        tool_name = msg.payload.get("tool_name", "Unknown Tool")
        arguments = msg.payload.get("arguments", {})
        reason = msg.payload.get("reason", "Confirmation required")
        timeout_s = msg.payload.get("timeout_s", 60)

        # Spawns standalone opaque QDialog adhering strictly to SEC-P0-02
        modal = ApprovalModal(
            tool_name=tool_name,
            arguments=arguments,
            reason=reason,
            timeout_seconds=timeout_s,
            requires_double_confirmation=True,
            auto_deny_on_focus_loss=True,
            parent=None,
        )
        self._active_modal = modal

        def _on_finished(result: int):
            approved = (result == ApprovalModal.Accepted) or modal.approved
            self.ipc.postMessage(IPCMessage(
                topic="security.approval_response",
                type="response",
                reply_to=req_id,
                payload={"approved": approved, "request_id": req_id, "reason": "Modal closed by user"},
                source="shell",
            ).to_json())
            self._active_modal = None

        modal.finished.connect(_on_finished)
        modal.show()
        modal.raise_()
        modal.activateWindow()

    # ------------------ Public Controls ------------------

    @Slot()
    def reveal_companion(self) -> None:
        """Ensures the floating companion overlay is visible and active on desktop."""
        if not self.overlay_view.isVisible():
            self.overlay_view.show()
            self._apply_win32_attributes()
        self.overlay_view.raise_()
        self.overlay_view.activateWindow()
        hwnd = int(self.overlay_view.winId())
        try:
            import ctypes
            user32 = getattr(ctypes, "windll", None).user32 if hasattr(ctypes, "windll") else None
            if user32 and hasattr(user32, "SetForegroundWindow"):
                user32.SetForegroundWindow(hwnd)
        except Exception as e:
            logger.debug("SetForegroundWindow call failed: %s", e)

    @Slot()
    def open_dashboard(self, initial_tab: int = 0) -> None:
        """Opens or reveals the standalone Caelus Dashboard window."""
        if self._dashboard_window is None:
            from caelus.desktop.dashboard import CaelusDashboardWindow
            self._dashboard_window = CaelusDashboardWindow(
                config=self.config,
                memory_store=self.adapter.memory_store,
                firewall=self.adapter.firewall,
                voice_pipeline=self.adapter.voice_pipeline,
                gateway=self.adapter.gateway,
                adapter=self.adapter,
            )
            self._dashboard_window.settings_changed.connect(self._on_dashboard_settings_changed)

        if initial_tab > 0 and hasattr(self._dashboard_window, "tabs"):
            self._dashboard_window.tabs.setCurrentIndex(initial_tab)

        self._dashboard_window.show()
        self._dashboard_window.raise_()
        self._dashboard_window.activateWindow()

    def _on_dashboard_settings_changed(self, data: Dict[str, Any]) -> None:
        """Handles settings modifications from Dashboard."""
        if "orb_size" in data:
            self.ipc.emit_event("companion.set_size", {"size": data["orb_size"]})
        if data.get("reset_orb_position"):
            self.ipc.emit_event("companion.reset_position", {})

    @Slot()
    def open_settings(self) -> None:
        """Opens settings in both workspace drawer and dashboard."""
        self.reveal_companion()
        self.ipc.emit_event("workspace.open_settings", {})

    @Slot()
    def toggle_ask_bar(self) -> None:
        """Summons or toggles the Ask Bar, disabling click-through and focusing the input."""
        if not self.overlay_view.isVisible():
            self.overlay_view.show()
            self._apply_win32_attributes()
        hwnd = int(self.overlay_view.winId())
        set_window_clickthrough(hwnd, False)
        self.overlay_view.raise_()
        self.overlay_view.activateWindow()
        try:
            import ctypes
            user32 = getattr(ctypes, "windll", None).user32 if hasattr(ctypes, "windll") else None
            if user32 and hasattr(user32, "SetForegroundWindow"):
                user32.SetForegroundWindow(hwnd)
        except Exception as e:
            logger.debug("SetForegroundWindow call failed: %s", e)
        self.ipc.emit_event("askbar.toggle", {})

    def toggle_visibility(self) -> None:
        """Toggles the visibility of the overlay window."""
        if self.overlay_view.isVisible():
            self.overlay_view.hide()
        else:
            self.overlay_view.show()
            self._apply_win32_attributes()

    def toggle_workspace(self) -> None:
        """Signals frontend to toggle expanded workspace drawer."""
        self.ipc.emit_event("workspace.toggle", {})

    def run(self) -> int:
        """Launches the desktop shell."""
        self.overlay_view.show()
        self._apply_win32_attributes()
        self.tray.show()
        self.hotkey_listener.start()
        self.adapter.start()
        logger.info("Caelus Desktop Shell initialized successfully.")
        return self.qapp.exec()

    def quit(self) -> None:
        """Gracefully shuts down desktop shell and all background threads."""
        logger.info("Shutting down Caelus Desktop Shell...")
        if self._active_modal:
            try:
                self._active_modal.reject()
            except Exception:
                pass
        if self._dashboard_window:
            try:
                self._dashboard_window.close()
            except Exception:
                pass
        self.hotkey_listener.stop()
        self.adapter.stop()
        self.tray.hide()
        self.overlay_view.close()
        self.qapp.quit()
