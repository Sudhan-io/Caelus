"""Unit Tests for Caelus Desktop Shell and Overlay Controller."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from caelus.desktop.ipc_bridge import IPCMessage
from caelus.desktop.shell import CaelusDesktopShell
from caelus.desktop.win32 import is_window_clickthrough


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_desktop_shell_overlay_initialization(qapp):
    shell = CaelusDesktopShell(qapp=qapp)
    try:
        view = shell.overlay_view
        assert view is not None
        assert view.windowTitle() == "Caelus Desktop Overlay"

        # Verify transparent frameless always-on-top flags
        flags = view.windowFlags()
        assert bool(flags & Qt.FramelessWindowHint) is True
        assert bool(flags & Qt.WindowStaysOnTopHint) is True
        assert view.testAttribute(Qt.WA_TranslucentBackground) is True

        # Verify WebChannel registration
        assert shell.web_channel is not None
        assert shell.ipc is not None
    finally:
        shell.quit()


def test_desktop_shell_clickthrough_toggling_via_ipc(qapp):
    shell = CaelusDesktopShell(qapp=qapp)
    try:
        shell.overlay_view.show()
        qapp.processEvents()

        hwnd = int(shell.overlay_view.winId())

        # Initially clickthrough is True
        shell._on_set_hot(IPCMessage(topic="shell.set_hot", type="command", payload={"hot": False}))
        assert is_window_clickthrough(hwnd) is True

        # When cursor enters interactive element (hot=True), clickthrough becomes False
        shell._on_set_hot(IPCMessage(topic="shell.set_hot", type="command", payload={"hot": True}))
        assert is_window_clickthrough(hwnd) is False

        # When cursor leaves (hot=False), clickthrough restored to True
        shell._on_set_hot(IPCMessage(topic="shell.set_hot", type="command", payload={"hot": False}))
        assert is_window_clickthrough(hwnd) is True
    finally:
        shell.quit()


def test_desktop_shell_clean_shutdown(qapp):
    shell = CaelusDesktopShell(qapp=qapp)
    shell.overlay_view.show()
    qapp.processEvents()

    assert shell.overlay_view.isVisible() is True
    shell.quit()
    assert shell.overlay_view.isVisible() is False


def test_desktop_shell_open_dashboard(qapp):
    shell = CaelusDesktopShell(qapp=qapp)
    try:
        assert shell._dashboard_window is None
        shell.open_dashboard()
        assert shell._dashboard_window is not None
        assert shell._dashboard_window.isVisible() is True
        assert shell._dashboard_window.tabs.count() == 8
    finally:
        shell.quit()
