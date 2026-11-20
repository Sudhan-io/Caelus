"""Windows Native Integration: Click-Through, Display Affinity & Window Styles."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

# Win32 Constants
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WDA_NONE = 0x00000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011  # Windows 10 2004+


def _get_user32():
    try:
        return ctypes.WinDLL("user32", use_last_error=True)
    except Exception:
        return getattr(ctypes, "windll", None).user32 if hasattr(ctypes, "windll") else None


user32 = _get_user32()

if user32 is not None:
    try:
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = wintypes.LONG
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
        user32.SetWindowLongW.restype = wintypes.LONG
        if hasattr(user32, "SetWindowDisplayAffinity"):
            user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.SetWindowDisplayAffinity.restype = wintypes.BOOL
    except Exception as e:
        logger.debug("Win32 API signature setup warning: %s", e)


def set_display_affinity_exclude(hwnd: int) -> bool:
    """Exclude window from screen capture and OCR using WDA_EXCLUDEFROMCAPTURE (0x11)."""
    if user32 is None or not hasattr(user32, "SetWindowDisplayAffinity"):
        return False
    try:
        res = user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        return bool(res)
    except Exception as e:
        logger.warning("Failed to set display affinity on hwnd %s: %s", hwnd, e)
        return False


def set_display_affinity_none(hwnd: int) -> bool:
    """Restore normal screen capture visibility using WDA_NONE (0x00)."""
    if user32 is None or not hasattr(user32, "SetWindowDisplayAffinity"):
        return False
    try:
        res = user32.SetWindowDisplayAffinity(hwnd, WDA_NONE)
        return bool(res)
    except Exception as e:
        logger.warning("Failed to restore display affinity on hwnd %s: %s", hwnd, e)
        return False


def set_window_clickthrough(hwnd: int, clickthrough: bool) -> bool:
    """Toggles WS_EX_TRANSPARENT on a window handle.
    
    When clickthrough is True, all mouse clicks, scrolls, and movements pass
    directly through to applications beneath this window.
    When False, the window is clickable and interactive.
    """
    if user32 is None or not hasattr(user32, "GetWindowLongW") or not hasattr(user32, "SetWindowLongW"):
        return False
    try:
        current_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        if clickthrough:
            new_style = current_style | WS_EX_TRANSPARENT
        else:
            new_style = current_style & ~WS_EX_TRANSPARENT
        
        if new_style != current_style:
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
        return True
    except Exception as e:
        logger.warning("Failed to toggle click-through on hwnd %s: %s", hwnd, e)
        return False


def is_window_clickthrough(hwnd: int) -> bool:
    """Check if the window currently has WS_EX_TRANSPARENT set."""
    if user32 is None or not hasattr(user32, "GetWindowLongW"):
        return False
    try:
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        return bool(style & WS_EX_TRANSPARENT)
    except Exception:
        return False


def get_cursor_pos() -> Tuple[int, int]:
    """Get the current global cursor position in screen coordinates."""
    if user32 is None or not hasattr(user32, "GetCursorPos"):
        return (0, 0)
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return (point.x, point.y)
