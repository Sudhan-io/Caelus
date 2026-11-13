import pytest
from PySide6.QtCore import QObject
from shamu.ui.hotkey import GlobalHotkeyListener, MOD_CONTROL, MOD_SHIFT, VK_SPACE


def test_hotkey_listener_initialization():
    listener = GlobalHotkeyListener(
        hotkey_id=1,
        modifiers=(MOD_CONTROL | MOD_SHIFT),
        vk_code=VK_SPACE,
    )
    assert listener.hotkey_id == 1
    assert listener.modifiers == (MOD_CONTROL | MOD_SHIFT)
    assert listener.vk_code == VK_SPACE
    assert hasattr(listener, "hotkey_triggered")
    assert hasattr(listener, "registration_failed")


def test_hotkey_registration_failure(monkeypatch):
    """UX-03: When RegisterHotKey fails, registration_failed signal is emitted with error description."""
    import ctypes
    from shamu.ui import hotkey

    # Mock RegisterHotKey returning 0 (failure)
    class MockUser32:
        def RegisterHotKey(self, *args):
            return 0
        def UnregisterHotKey(self, *args):
            pass

    monkeypatch.setattr(hotkey, "user32", MockUser32())

    listener = GlobalHotkeyListener()
    failed_messages = []
    listener.registration_failed.connect(lambda msg: failed_messages.append(msg))

    listener.run()

    assert len(failed_messages) == 1
    assert "failed" in failed_messages[0].lower()


