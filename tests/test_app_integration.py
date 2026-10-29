import pytest
from PySide6.QtWidgets import QApplication
from shamu.app import ShamuApp


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_shamu_app_initialization(qapp, monkeypatch):
    # Prevent starting real native Windows hotkey hook during CI unit test
    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()
    assert app.window is not None
    assert app.tray is not None
    assert app.gateway is not None
    assert app.firewall is not None
    assert app.worker is not None

    # Test toggling window
    app.window.hide()
    assert not app.window.isVisible()
    app.toggle_window()
    assert app.window.isVisible()

    app.quit()

