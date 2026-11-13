"""Native Windows Global Hotkey Listener using Win32 RegisterHotKey."""

import ctypes
from ctypes import wintypes
from PySide6.QtCore import QThread, Signal

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
VK_SPACE = 0x20

user32 = ctypes.windll.user32


class GlobalHotkeyListener(QThread):
    """Listens for global Windows hotkey triggers even when window is unfocused."""
    hotkey_triggered = Signal()
    registration_failed = Signal(str)

    def __init__(
        self,
        hotkey_id: int = 1,
        modifiers: int = (MOD_CONTROL | MOD_SHIFT),
        vk_code: int = VK_SPACE,
        parent=None,
    ):
        super().__init__(parent)
        self.hotkey_id = hotkey_id
        self.modifiers = modifiers
        self.vk_code = vk_code
        self._running = False

    def run(self):
        self._running = True
        # Register global hotkey
        success = user32.RegisterHotKey(None, self.hotkey_id, self.modifiers, self.vk_code)
        if not success:
            err = ctypes.get_last_error()
            self.registration_failed.emit(
                f"Global hotkey registration failed (Win32 error {err}). Hotkey may be reserved by another application."
            )
            return

        msg = wintypes.MSG()
        try:
            while self._running:
                # PeekMessage / GetMessage to process Windows message queue
                if user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                    if msg.message == WM_HOTKEY and msg.wParam == self.hotkey_id:
                        self.hotkey_triggered.emit()
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))
                self.msleep(30)
        finally:
            user32.UnregisterHotKey(None, self.hotkey_id)

    def stop(self):
        self._running = False
        self.wait(1000)

