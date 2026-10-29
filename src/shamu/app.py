"""SHAMU Native Windows Desktop Application Runner (PySide6)."""

import asyncio
import ctypes
import sys
import threading
from typing import List, Optional
from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtWidgets import QApplication

from shamu.config import get_config
from shamu.types import ChatMessage, Role
from shamu.gateway.router import ModelGateway
from shamu.speech.pipeline import VoicePipeline
from shamu.security.firewall import SecurityFirewall
from shamu.security.audit import AuditLogger
from shamu.ui.window import MainWindow, UIBridge
from shamu.ui.tray import ShamuTrayIcon
from shamu.ui.hotkey import GlobalHotkeyListener
from shamu.ui.modal import ApprovalModal


class AgentWorker(QThread):
    """Background worker executing async LLM turns and voice pipeline."""

    def __init__(self, gateway: ModelGateway, bridge: UIBridge, parent=None):
        super().__init__(parent)
        self.gateway = gateway
        self.bridge = bridge
        self.history: List[ChatMessage] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._queue = asyncio.Queue()

    def run(self):
        """Dedicated event loop for async network and speech processing."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._worker_loop())

    async def _worker_loop(self):
        while True:
            item = await self._queue.get()
            if item is None:
                break
            action, payload = item
            if action == "chat":
                await self._process_chat(payload)

    async def _process_chat(self, user_text: str):
        self.history.append(ChatMessage(role=Role.USER, content=user_text))
        self.bridge.status_updated.emit("Thinking...")

        full_reply = []
        try:
            async for chunk in self.gateway.stream_chat(self.history):
                if chunk.text_delta:
                    self.bridge.chunk_received.emit(chunk.text_delta)
                    full_reply.append(chunk.text_delta)
            self.bridge.stream_finished.emit()
            self.bridge.status_updated.emit("Ready")

            reply_text = "".join(full_reply)
            if reply_text:
                self.history.append(ChatMessage(role=Role.ASSISTANT, content=reply_text))
        except Exception as e:
            self.bridge.chunk_received.emit(f"\n[Error: {e}]")
            self.bridge.stream_finished.emit()
            self.bridge.status_updated.emit("Error")

    def submit_user_message(self, text: str):
        """Enqueues user message into background asyncio loop."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(("chat", text)), self._loop)

    def stop(self):
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(None), self._loop)
        self.wait(1000)


class ShamuApp:
    """Master controller managing Qt application lifecycle."""

    def __init__(self):
        self._set_dpi_awareness()
        self.qapp = QApplication.instance() or QApplication(sys.argv)
        self.qapp.setApplicationName("SHAMU")
        self.qapp.setQuitOnLastWindowClosed(False)

        self.cfg = get_config()
        self.gateway = ModelGateway()
        self.firewall = SecurityFirewall()
        self.audit = AuditLogger()

        self.bridge = UIBridge()
        self.window = MainWindow(self.bridge)
        self.worker = AgentWorker(self.gateway, self.bridge)

        self.tray = ShamuTrayIcon(
            on_toggle_window=self.toggle_window,
            on_ptt=self.on_ptt_triggered,
            on_quit=self.quit,
        )

        self.hotkey = GlobalHotkeyListener()

        self._connect_signals()

    def _set_dpi_awareness(self):
        try:
            # Set per-monitor DPI awareness v2 on Windows 10/11
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

    def _connect_signals(self):
        self.bridge.user_message_sent.connect(self.worker.submit_user_message)
        self.bridge.ptt_clicked.connect(self.on_ptt_triggered)
        self.hotkey.hotkey_triggered.connect(self.on_global_hotkey)

    def toggle_window(self):
        if self.window.isVisible() and not self.window.isMinimized():
            self.window.hide()
        else:
            self.window.show()
            self.window.raise_()
            self.window.activateWindow()

    def on_ptt_triggered(self):
        self.window.show()
        self.window.activateWindow()
        self.bridge.status_updated.emit("Listening...")

    def on_global_hotkey(self):
        self.toggle_window()

    def quit(self):
        self.hotkey.stop()
        self.worker.stop()
        self.tray.hide()
        self.qapp.quit()

    def run(self) -> int:
        self.tray.show()
        self.window.show()
        self.worker.start()
        self.hotkey.start()
        return self.qapp.exec()


def main():
    app = ShamuApp()
    sys.exit(app.run())


if __name__ == "__main__":
    main()

