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

