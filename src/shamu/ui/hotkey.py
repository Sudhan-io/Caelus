"""Native Windows Global Hotkey Listener using Win32 RegisterHotKey and GetAsyncKeyState."""

import ctypes
from ctypes import wintypes
import logging
from typing import Optional, Tuple
from PySide6.QtCore import QThread, Signal

logger = logging.getLogger(__name__)

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

VK_SPACE = 0x20
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt key
VK_LWIN = 0x5B
VK_RWIN = 0x5C

try:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
except Exception:
    user32 = getattr(ctypes, "windll", None).user32 if hasattr(ctypes, "windll") else None

if user32 is not None and hasattr(user32, "RegisterHotKey"):
    try:
        user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
        user32.RegisterHotKey.restype = wintypes.BOOL
        user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.UnregisterHotKey.restype = wintypes.BOOL
    except Exception:
        pass

if user32 is not None and hasattr(user32, "GetAsyncKeyState"):
    try:
        user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        user32.GetAsyncKeyState.restype = ctypes.c_short
    except Exception:
        pass


def parse_hotkey_string(hotkey_str: str) -> Tuple[int, int]:
    """Parse a hotkey combination string like 'Ctrl+Shift+Space' into (modifiers, vk_code)."""
    parts = [p.strip().lower() for p in hotkey_str.split("+") if p.strip()]
    mods = 0
    vk = VK_SPACE

    for p in parts:
        if p in ("ctrl", "control"):
            mods |= MOD_CONTROL
        elif p == "shift":
            mods |= MOD_SHIFT
        elif p in ("alt", "option", "menu"):
            mods |= MOD_ALT
        elif p in ("win", "cmd", "command", "super"):
            mods |= MOD_WIN
        elif p in ("space", "spacebar"):
            vk = VK_SPACE
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper())
        elif p.startswith("f") and p[1:].isdigit():
            fn_num = int(p[1:])
            if 1 <= fn_num <= 24:
                vk = 0x6F + fn_num  # VK_F1 is 0x70

    return mods, vk


class GlobalHotkeyListener(QThread):
    """Listens for global Windows hotkey triggers even when window is unfocused.
    
    Supports Ask Bar activation (Ctrl+Space default) and Push-to-Talk (Ctrl+Shift+Space default).
    """
    hotkey_triggered = Signal()
    toggle_triggered = Signal()  # Semantic alias for window visibility toggle
    ask_bar_triggered = Signal() # Dedicated signal to summon/toggle Ask Bar
    ptt_pressed = Signal()       # Push-to-talk KeyDown event
    ptt_released = Signal()      # Push-to-talk KeyUp event
    registration_failed = Signal(str)

    def __init__(
        self,
        hotkey_id: int = 1,
        modifiers: int = MOD_CONTROL,
        vk_code: int = VK_SPACE,
        ptt_hotkey_id: int = 2,
        ptt_modifiers: int = (MOD_CONTROL | MOD_SHIFT),
        ptt_vk_code: int = VK_SPACE,
        enable_ptt: bool = True,
        bridge=None,
        parent=None,
    ):
        super().__init__(parent)
        self.hotkey_id = hotkey_id
        self.modifiers = modifiers
        self.vk_code = vk_code

        self.ptt_hotkey_id = ptt_hotkey_id
        self.ptt_modifiers = ptt_modifiers
        self.ptt_vk_code = ptt_vk_code
        self.enable_ptt = enable_ptt

        self._running = False
        self._ptt_active = False
        self.last_error: Optional[int] = None
        self.last_error_message: Optional[str] = None
        self.registered_hotkey_str: str = "Ctrl+Space"

        # Connect registration failure signal to notify the user
        self.registration_failed.connect(self._on_registration_failed)

        # Wire directly to UIBridge if supplied
        if bridge is not None:
            self.connect_to_bridge(bridge)

    def connect_to_bridge(self, bridge):
        """Connect hotkey signals directly to a UIBridge instance."""
        if hasattr(bridge, "ptt_pressed"):
            self.ptt_pressed.connect(bridge.ptt_pressed.emit)
        if hasattr(bridge, "ptt_released"):
            self.ptt_released.connect(bridge.ptt_released.emit)

    def _on_registration_failed(self, error_message: str):
        """Notification handler for hotkey registration failure."""
        self.last_error_message = error_message
        logger.warning("Global hotkey registration warning: %s", error_message)
        parent = self.parent()
        if parent is not None:
            if hasattr(parent, "status_pill"):
                parent.status_pill.setText("● Hotkey Conflict")
            elif hasattr(parent, "bridge") and hasattr(parent.bridge, "status_updated"):
                parent.bridge.status_updated.emit("Hotkey Conflict")

    def _is_key_pressed(self, vk: int) -> bool:
        """Checks if a virtual key code is currently held down using GetAsyncKeyState."""
        if user32 is None or not hasattr(user32, "GetAsyncKeyState"):
            return False
        try:
            return bool(user32.GetAsyncKeyState(vk) & 0x8000)
        except Exception:
            return False

    def _are_modifiers_pressed(self, mods: int) -> bool:
        """Checks if required modifier keys are currently physically pressed."""
        if user32 is None or not hasattr(user32, "GetAsyncKeyState"):
            return False
        try:
            if (mods & MOD_CONTROL) and not (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000):
                return False
            if (mods & MOD_SHIFT) and not (user32.GetAsyncKeyState(VK_SHIFT) & 0x8000):
                return False
            if (mods & MOD_ALT) and not (user32.GetAsyncKeyState(VK_MENU) & 0x8000):
                return False
            if (mods & MOD_WIN):
                lwin = user32.GetAsyncKeyState(VK_LWIN) & 0x8000
                rwin = user32.GetAsyncKeyState(VK_RWIN) & 0x8000
                if not (lwin or rwin):
                    return False
            return True
        except Exception:
            return False

    def _register_hotkey_safely(self, hotkey_id: int, modifiers: int, vk_code: int) -> bool:
        """Registers hotkey with MOD_NOREPEAT, falling back to basic modifiers if needed."""
        if user32 is None or not hasattr(user32, "RegisterHotKey"):
            return False

        # Attempt registration with MOD_NOREPEAT to prevent message floods
        success = user32.RegisterHotKey(None, hotkey_id, modifiers | MOD_NOREPEAT, vk_code)
        if not success:
            # Fall back without MOD_NOREPEAT
            success = user32.RegisterHotKey(None, hotkey_id, modifiers, vk_code)
        return bool(success)

    def run(self):
        self._running = True
        self._ptt_active = False

        if user32 is None or not hasattr(user32, "RegisterHotKey"):
            self.registration_failed.emit("Win32 User32 not available for global hotkey registration.")
            return

        # 1. Register primary Ask Bar activation hotkey (Ctrl+Space default)
        fallback_ok = False
        toggle_ok = self._register_hotkey_safely(self.hotkey_id, self.modifiers, self.vk_code)
        if toggle_ok:
            logger.info("Global hotkey %s successfully registered (ID=%d).", self.registered_hotkey_str, self.hotkey_id)
        else:
            err = ctypes.get_last_error() or (ctypes.GetLastError() if hasattr(ctypes, "GetLastError") else 0)
            self.last_error = err
            err_desc = f": {ctypes.FormatError(err).strip()}" if err else ""
            logger.warning(
                "Primary global hotkey %s registration failed (Win32 error %d%s). Attempting fallback Alt+Space...",
                self.registered_hotkey_str,
                err,
                err_desc,
            )
            # Attempt fallback to Alt+Space
            fallback_ok = self._register_hotkey_safely(self.hotkey_id, MOD_ALT, VK_SPACE)
            if fallback_ok:
                self.registered_hotkey_str = "Alt+Space"
                logger.info("Fallback global hotkey Alt+Space registered successfully (ID=%d).", self.hotkey_id)
            else:
                fallback_err = ctypes.get_last_error() or (ctypes.GetLastError() if hasattr(ctypes, "GetLastError") else 0)
                self.registration_failed.emit(
                    f"Global hotkey registration failed for Ctrl+Space (error {err}) and Alt+Space (error {fallback_err}). "
                    "Shortcuts may be held by another application (e.g. PowerToys, IME, or IDE)."
                )

        # 2. Register secondary Push-to-Talk hotkey if enabled and distinct
        ptt_ok = False
        if self.enable_ptt and (self.ptt_hotkey_id != self.hotkey_id):
            ptt_ok = self._register_hotkey_safely(self.ptt_hotkey_id, self.ptt_modifiers, self.ptt_vk_code)
            if ptt_ok:
                logger.info("Dedicated Push-to-Talk hotkey registered (ID=%d, mods=%d, vk=%d).", self.ptt_hotkey_id, self.ptt_modifiers, self.ptt_vk_code)
            else:
                logger.debug(
                    "Dedicated Push-to-Talk hotkey registration skipped or unavailable (ID=%d). Fallback to button PTT.",
                    self.ptt_hotkey_id,
                )

        if not (toggle_ok or fallback_ok or (self.enable_ptt and ptt_ok)):
            return

        if user32 is None or not hasattr(user32, "PeekMessageW"):
            return

        msg = wintypes.MSG()
        try:
            while self._running:
                # Process all pending Windows messages
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):  # PM_REMOVE
                    if msg.message == WM_HOTKEY:
                        if msg.wParam == self.hotkey_id:
                            self.ask_bar_triggered.emit()
                            self.hotkey_triggered.emit()
                            self.toggle_triggered.emit()
                        elif self.enable_ptt and msg.wParam == self.ptt_hotkey_id:
                            if not self._ptt_active:
                                self._ptt_active = True
                                self.ptt_pressed.emit()

                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))

                # Track PTT release state via physical keyboard state
                if self._ptt_active:
                    key_held = self._is_key_pressed(self.ptt_vk_code)
                    mods_held = self._are_modifiers_pressed(self.ptt_modifiers)
                    if not (key_held and mods_held):
                        self._ptt_active = False
                        self.ptt_released.emit()

                self.msleep(15)
        finally:
            if self._ptt_active:
                self._ptt_active = False
                self.ptt_released.emit()

            if user32 is not None and hasattr(user32, "UnregisterHotKey"):
                user32.UnregisterHotKey(None, self.hotkey_id)
                if self.enable_ptt and (self.ptt_hotkey_id != self.hotkey_id):
                    user32.UnregisterHotKey(None, self.ptt_hotkey_id)

    def stop(self):
        self._running = False
        if self._ptt_active:
            self._ptt_active = False
            self.ptt_released.emit()
        self.wait(1000)
