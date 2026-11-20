import pytest
from PySide6.QtCore import QObject
from caelus.ui.hotkey import GlobalHotkeyListener, MOD_CONTROL, MOD_SHIFT, VK_SPACE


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
    from caelus.ui import hotkey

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


def test_hotkey_captures_last_error_with_use_last_error(monkeypatch):
    """UI-08: Captures Win32 error code using ctypes.get_last_error()."""
    import ctypes
    from caelus.ui import hotkey

    class FailingUser32:
        def RegisterHotKey(self, *args):
            ctypes.set_last_error(1409)  # ERROR_HOTKEY_ALREADY_REGISTERED
            return 0
        def UnregisterHotKey(self, *args):
            pass

    monkeypatch.setattr(hotkey, "user32", FailingUser32())

    listener = GlobalHotkeyListener()
    emitted = []
    listener.registration_failed.connect(lambda msg: emitted.append(msg))

    listener.run()

    assert listener.last_error == 1409
    assert len(emitted) == 1
    assert "1409" in emitted[0]
    assert listener.last_error_message == emitted[0]


def test_hotkey_registration_failure_notifies_parent(monkeypatch):
    """UI-09: Registration failure signal notifies user via parent status update."""
    import ctypes
    from PySide6.QtCore import QObject
    from PySide6.QtWidgets import QLabel, QApplication
    from caelus.ui import hotkey

    app = QApplication.instance() or QApplication([])

    class MockParent(QObject):
        def __init__(self):
            super().__init__()
            self.status_pill = QLabel("● Ready")

    class FailingUser32:
        def RegisterHotKey(self, *args):
            ctypes.set_last_error(5)  # ERROR_ACCESS_DENIED
            return 0
        def UnregisterHotKey(self, *args):
            pass

    monkeypatch.setattr(hotkey, "user32", FailingUser32())

    parent = MockParent()
    listener = GlobalHotkeyListener(parent=parent)
    listener.run()

    assert "Hotkey Conflict" in parent.status_pill.text()
    assert listener.last_error == 5


def test_parse_hotkey_string():
    """WP-2.2.4: Test string parsing of user-configured hotkeys."""
    from caelus.ui.hotkey import parse_hotkey_string, MOD_CONTROL, MOD_SHIFT, MOD_ALT, MOD_WIN, VK_SPACE

    mods, vk = parse_hotkey_string("Ctrl+Shift+Space")
    assert mods == (MOD_CONTROL | MOD_SHIFT)
    assert vk == VK_SPACE

    mods, vk = parse_hotkey_string("Ctrl+Space")
    assert mods == MOD_CONTROL
    assert vk == VK_SPACE

    mods, vk = parse_hotkey_string("Alt+Space")
    assert mods == MOD_ALT
    assert vk == VK_SPACE

    mods, vk = parse_hotkey_string("Win+F5")
    assert mods == MOD_WIN
    assert vk == 0x74  # VK_F5


def test_ptt_hotkey_initialization():
    """WP-2.2.4: Dedicated Push-to-Talk hotkey parameters and signals."""
    from caelus.ui.hotkey import MOD_CONTROL, MOD_SHIFT, VK_SPACE
    listener = GlobalHotkeyListener(
        hotkey_id=1,
        modifiers=(MOD_CONTROL | MOD_SHIFT),
        vk_code=VK_SPACE,
        ptt_hotkey_id=2,
        ptt_modifiers=MOD_CONTROL,
        ptt_vk_code=VK_SPACE,
    )
    assert listener.hotkey_id == 1
    assert listener.modifiers == (MOD_CONTROL | MOD_SHIFT)
    assert listener.ptt_hotkey_id == 2
    assert listener.ptt_modifiers == MOD_CONTROL
    assert listener.ptt_vk_code == VK_SPACE
    assert hasattr(listener, "ptt_pressed")
    assert hasattr(listener, "ptt_released")
    assert hasattr(listener, "toggle_triggered")


def test_ptt_hotkey_wired_to_ui_bridge():
    """WP-2.2.4: PTT hotkey events route directly to UIBridge."""
    from caelus.ui.bridge import UIBridge

    bridge = UIBridge()
    listener = GlobalHotkeyListener(bridge=bridge)

    pressed_events = []
    released_events = []
    bridge.ptt_pressed.connect(lambda: pressed_events.append(True))
    bridge.ptt_released.connect(lambda: released_events.append(True))

    listener.ptt_pressed.emit()
    assert len(pressed_events) == 1

    listener.ptt_released.emit()
    assert len(released_events) == 1


def test_ptt_key_state_polling_checks(monkeypatch):
    """WP-2.2.4: Verify _is_key_pressed and _are_modifiers_pressed use GetAsyncKeyState."""
    from caelus.ui import hotkey

    class MockUser32State:
        def __init__(self):
            self.pressed_keys = {hotkey.VK_SPACE, hotkey.VK_CONTROL}

        def GetAsyncKeyState(self, vk):
            return -32768 if vk in self.pressed_keys else 0

    mock_u32 = MockUser32State()
    monkeypatch.setattr(hotkey, "user32", mock_u32)

    listener = GlobalHotkeyListener(ptt_modifiers=hotkey.MOD_CONTROL, ptt_vk_code=hotkey.VK_SPACE)

    assert listener._is_key_pressed(hotkey.VK_SPACE) is True
    assert listener._is_key_pressed(hotkey.VK_SHIFT) is False
    assert listener._are_modifiers_pressed(hotkey.MOD_CONTROL) is True
    assert listener._are_modifiers_pressed(hotkey.MOD_SHIFT) is False

    # Simulate release of Space key
    mock_u32.pressed_keys.remove(hotkey.VK_SPACE)
    assert listener._is_key_pressed(hotkey.VK_SPACE) is False




