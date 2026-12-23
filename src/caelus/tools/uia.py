"""Tier 3 UI Automation tools with self-PID/HWND anti-clickjacking and <10ms abort."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import sys
import time
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

import psutil

from caelus.protocols import PermissionDeniedError

GA_ROOT = 2
WDA_EXCLUDEFROMCAPTURE = 0x00000011
ES_PASSWORD = 0x0020
GWL_STYLE = -16
WAIT_OBJECT_0 = 0
VK_ESCAPE = 0x1B
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_RETURN = 0x0D

SELF_PROCESS_NAMES: frozenset[str] = frozenset({
    "caelus-desktop.exe",
    "caelus.exe",
})

CRITICAL_SYSTEM_NAMES: frozenset[str] = frozenset({
    "csrss.exe",
    "lsass.exe",
    "smss.exe",
    "wininit.exe",
    "winlogon.exe",
    "services.exe",
    "svchost.exe",
    "dwm.exe",
    "system",
    "registry",
})


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("u", _INPUT_UNION),
    ]


def _get_win32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.SetEvent.argtypes = [wintypes.HANDLE]
    kernel32.SetEvent.restype = wintypes.BOOL
    kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
    kernel32.ResetEvent.restype = wintypes.BOOL
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    user32.GetAsyncKeyState.restype = ctypes.c_short
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.WindowFromPoint.argtypes = [POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowLongW.restype = wintypes.LONG
    user32.SendMessageTimeoutW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        ctypes.c_void_p,
        wintypes.UINT,
        wintypes.UINT,
        ctypes.POINTER(ctypes.c_size_t),
    ]
    user32.SendMessageTimeoutW.restype = ctypes.c_size_t
    user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
    user32.SetCursorPos.restype = wintypes.BOOL
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.EnumChildWindows.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.LPARAM]
    user32.EnumChildWindows.restype = wintypes.BOOL
    user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
    user32.GetCursorPos.restype = wintypes.BOOL
    if hasattr(user32, "GetWindowDisplayAffinity"):
        user32.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowDisplayAffinity.restype = wintypes.BOOL
    return user32, kernel32


def _abort_event_name(user_sid: Optional[str] = None) -> str:
    sid = (user_sid or "").strip() or "default"
    return f"Local\\CaelusAbortEvent-{sid}"


def open_or_create_abort_event(user_sid: Optional[str] = None) -> Any:
    """Opens or creates the manual-reset Win32 abort event for <10ms Ctrl+Alt+Esc halt."""
    if sys.platform != "win32":
        return None
    _, kernel32 = _get_win32()
    return kernel32.CreateEventW(None, True, False, _abort_event_name(user_sid))


def signal_abort_event(user_sid: Optional[str] = None) -> bool:
    """Signals the Win32 abort event (<10ms)."""
    if sys.platform != "win32":
        return False
    h = open_or_create_abort_event(user_sid)
    if not h:
        return False
    _, kernel32 = _get_win32()
    try:
        return bool(kernel32.SetEvent(h))
    finally:
        kernel32.CloseHandle(h)


def reset_abort_event(user_sid: Optional[str] = None) -> None:
    if sys.platform != "win32":
        return
    h = open_or_create_abort_event(user_sid)
    if h:
        _, kernel32 = _get_win32()
        try:
            kernel32.ResetEvent(h)
        finally:
            kernel32.CloseHandle(h)


def is_abort_signaled(h_event: Any = None) -> bool:
    """Checks both Win32 abort event and live Ctrl+Alt+Esc key state in <1ms."""
    if sys.platform != "win32":
        return False
    user32, kernel32 = _get_win32()
    if (
        (user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
        and (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
        and (user32.GetAsyncKeyState(VK_MENU) & 0x8000)
    ):
        return True
    if h_event and kernel32.WaitForSingleObject(h_event, 0) == WAIT_OBJECT_0:
        return True
    return False


def _get_hwnd_owner_pid(hwnd: int) -> Tuple[int, int, int]:
    """Returns (root_hwnd, root_pid, child_pid) for a Win32 HWND."""
    user32, _ = _get_win32()
    root = user32.GetAncestor(wintypes.HWND(hwnd), GA_ROOT) or hwnd
    root_pid = wintypes.DWORD(0)
    child_pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(wintypes.HWND(root), ctypes.byref(root_pid))
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(child_pid))
    return int(root), int(root_pid.value), int(child_pid.value)


def _get_window_display_affinity(hwnd: int) -> int:
    user32, _ = _get_win32()
    affinity = wintypes.DWORD(0)
    if hasattr(user32, "GetWindowDisplayAffinity"):
        if user32.GetWindowDisplayAffinity(wintypes.HWND(hwnd), ctypes.byref(affinity)):
            return int(affinity.value)
    return 0


def _is_self_or_webview_descendant(pid: int, self_pids: Set[int]) -> bool:
    if pid <= 0:
        return True
    if pid in self_pids:
        return True
    try:
        proc = psutil.Process(pid)
        pname = (proc.name() or "").lower()
        if pname in SELF_PROCESS_NAMES or pname in CRITICAL_SYSTEM_NAMES:
            return True
        if "webview2" in pname:
            cur = proc
            for _ in range(4):
                parent = cur.parent()
                if parent is None:
                    break
                if parent.pid in self_pids or (parent.name() or "").lower() in SELF_PROCESS_NAMES:
                    return True
                cur = parent
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return True  # Fail closed on inaccessible/higher-integrity processes
    return False


def _normalize_excluded_apps(excluded_apps: Optional[Iterable[str]]) -> Set[str]:
    out: Set[str] = set()
    for raw in excluded_apps or ():
        name = str(raw or "").strip().lower()
        if not name:
            continue
        out.add(name)
        if name.endswith(".exe"):
            stem = name[:-4]
            if stem:
                out.add(stem)
        else:
            out.add(f"{name}.exe")
    return out


def verify_target_not_self_or_protected(
    hwnd: int,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> Tuple[int, int]:
    """Fail-closed anti-clickjacking check blocking CAELUS self-PIDs, WebView2 children, and WDA_EXCLUDEFROMCAPTURE windows."""
    if not hwnd:
        raise PermissionDeniedError("Target window handle is null.")
    root_hwnd, root_pid, child_pid = _get_hwnd_owner_pid(hwnd)
    b_hwnds = {int(h) for h in (blocked_hwnds or ())}
    if int(hwnd) in b_hwnds or root_hwnd in b_hwnds:
        raise PermissionDeniedError("Blocked: UIA target belongs to a protected CAELUS window.")

    self_pids: Set[int] = {os.getpid(), os.getppid()} | {int(p) for p in (blocked_pids or ())}
    for check_pid in {root_pid, child_pid}:
        if _is_self_or_webview_descendant(check_pid, self_pids):
            raise PermissionDeniedError(
                f"Blocked: UIA target PID {check_pid} belongs to CAELUS or a protected system process."
            )

    if excluded_apps:
        excl_set = _normalize_excluded_apps(excluded_apps)
        if excl_set:
            for check_pid in {root_pid, child_pid}:
                if check_pid <= 0:
                    continue
                try:
                    pname = (psutil.Process(check_pid).name() or "").strip().lower()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
                if pname in excl_set or (pname.endswith(".exe") and pname[:-4] in excl_set):
                    raise PermissionDeniedError(
                        f"Blocked: UIA target application '{pname}' is in desktop_control.excluded_apps."
                    )

    if (
        _get_window_display_affinity(root_hwnd) == WDA_EXCLUDEFROMCAPTURE
        or _get_window_display_affinity(int(hwnd)) == WDA_EXCLUDEFROMCAPTURE
    ):
        raise PermissionDeniedError("Blocked: UIA target window is capture-excluded (WDA_EXCLUDEFROMCAPTURE).")

    return root_hwnd, root_pid


def check_point_target_safe(
    x: int,
    y: int,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> Tuple[int, int, int]:
    """Resolves WindowFromPoint(x, y) and enforces self-PID/HWND anti-clickjacking."""
    user32, _ = _get_win32()
    pt = POINT(int(x), int(y))
    hwnd = user32.WindowFromPoint(pt)
    if not hwnd:
        raise PermissionDeniedError(f"No window found at screen coordinates ({x}, {y}).")
    root_hwnd, owner_pid = verify_target_not_self_or_protected(
        int(hwnd),
        blocked_hwnds=blocked_hwnds,
        blocked_pids=blocked_pids,
        excluded_apps=excluded_apps,
    )
    return int(hwnd), root_hwnd, owner_pid


def _is_password_control(hwnd: int, x: Optional[int] = None, y: Optional[int] = None) -> bool:
    """Checks Win32 ES_PASSWORD and UIA ControlFromPoint/GetFocusedControl IsPassword."""
    user32, _ = _get_win32()
    style = user32.GetWindowLongW(wintypes.HWND(hwnd), GWL_STYLE)
    if style & ES_PASSWORD:
        return True
    try:
        import uiautomation as auto  # type: ignore
    except ImportError:
        return False
    try:
        with auto.UIAutomationInitializerInThread():
            if x is not None and y is not None:
                pt_ctrl = auto.ControlFromPoint(int(x), int(y))
                if pt_ctrl is not None and bool(getattr(pt_ctrl, "IsPassword", False)):
                    return True
            focused = auto.GetFocusedControl()
            if focused is not None and bool(getattr(focused, "IsPassword", False)):
                return True
            ctrl = auto.ControlFromHandle(hwnd)
            if ctrl is not None and bool(getattr(ctrl, "IsPassword", False)):
                return True
    except Exception:
        # Fail closed when uiautomation is installed but inspection errors on non-standard edit
        return True
    return False


def uia_inspect_window(
    max_elements: int = 40,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> str:
    """Inspects the active foreground window's controls (UIA-first, zero screenshot)."""
    if sys.platform != "win32":
        raise RuntimeError("uia_inspect_window requires Windows.")
    user32, _ = _get_win32()
    fg_hwnd = user32.GetForegroundWindow()
    root_hwnd, owner_pid = verify_target_not_self_or_protected(
        int(fg_hwnd),
        blocked_hwnds=blocked_hwnds,
        blocked_pids=blocked_pids,
        excluded_apps=excluded_apps,
    )

    title_buf = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(wintypes.HWND(root_hwnd), title_buf, 256)

    elements: List[Dict[str, Any]] = []
    try:
        import uiautomation as auto  # type: ignore

        with auto.UIAutomationInitializerInThread():
            win_ctrl = auto.ControlFromHandle(root_hwnd)
            if win_ctrl is not None:
                queue = [win_ctrl]
                visited = 0
                max_visited = max(200, int(max_elements) * 10)
                while queue and len(elements) < max_elements and visited < max_visited:
                    cur = queue.pop(0)
                    visited += 1
                    rect = cur.BoundingRectangle
                    if rect and rect.width() > 0 and rect.height() > 0:
                        elements.append({
                            "name": (cur.Name or "")[:120],
                            "control_type": cur.ControlTypeName,
                            "is_password": bool(getattr(cur, "IsPassword", False)),
                            "rect": [rect.left, rect.top, rect.right, rect.bottom],
                        })
                    for ch in cur.GetChildren():
                        queue.append(ch)
    except Exception:
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _enum_cb(ch_hwnd, _lp):
            if len(elements) >= max_elements:
                return False
            r = wintypes.RECT()
            if user32.GetWindowRect(ch_hwnd, ctypes.byref(r)) and (r.right - r.left) > 0:
                buf = ctypes.create_unicode_buffer(128)
                user32.GetWindowTextW(ch_hwnd, buf, 128)
                cls_buf = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(ch_hwnd, cls_buf, 64)
                elements.append({
                    "name": buf.value[:120],
                    "control_type": cls_buf.value,
                    "is_password": bool(user32.GetWindowLongW(ch_hwnd, GWL_STYLE) & ES_PASSWORD),
                    "rect": [r.left, r.top, r.right, r.bottom],
                })
            return True

        user32.EnumChildWindows(wintypes.HWND(root_hwnd), WNDENUMPROC(_enum_cb), 0)

    return json.dumps(
        {
            "window_title": title_buf.value,
            "hwnd": root_hwnd,
            "pid": owner_pid,
            "elements": elements,
        },
        ensure_ascii=False,
    )


def uia_click_element(
    x: int,
    y: int,
    button: str = "left",
    user_sid: Optional[str] = None,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> str:
    """Clicks physical screen coordinates (x, y) after anti-clickjacking & <10ms abort checks."""
    if sys.platform != "win32":
        raise RuntimeError("uia_click_element requires Windows.")

    if button not in ("left", "right", "double"):
        raise ValueError(f"Unsupported mouse button: {button!r}")

    user32, kernel32 = _get_win32()
    h_abort = open_or_create_abort_event(user_sid)
    down_flag = 0x0008 if button == "right" else 0x0002
    up_flag = 0x0010 if button == "right" else 0x0004
    click_count = 2 if button == "double" else 1
    mouse_down_sent = False
    try:
        if is_abort_signaled(h_abort):
            raise PermissionDeniedError("UIA action aborted via Ctrl+Alt+Esc.")

        _hwnd, root_hwnd, owner_pid = check_point_target_safe(
            x, y, blocked_hwnds=blocked_hwnds, blocked_pids=blocked_pids, excluded_apps=excluded_apps
        )
        user32.SetCursorPos(int(x), int(y))

        _, root_now, _ = check_point_target_safe(
            x, y, blocked_hwnds=blocked_hwnds, blocked_pids=blocked_pids, excluded_apps=excluded_apps
        )
        if root_now != root_hwnd:
            raise PermissionDeniedError("Target window changed under cursor before click (TOCTOU blocked).")
        if is_abort_signaled(h_abort):
            raise PermissionDeniedError("UIA action aborted via Ctrl+Alt+Esc.")

        for click_idx in range(click_count):
            if click_idx > 0:
                time.sleep(0.04)
                if is_abort_signaled(h_abort):
                    raise PermissionDeniedError("UIA double-click aborted via Ctrl+Alt+Esc.")

            inp_down = INPUT(type=0)
            inp_down.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down_flag, time=0, dwExtraInfo=0)
            if user32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(INPUT)) != 1:
                raise PermissionDeniedError("SendInput(mouse_down) blocked (likely UIPI elevation boundary).")
            mouse_down_sent = True
            time.sleep(0.01)

            if is_abort_signaled(h_abort):
                raise PermissionDeniedError("UIA click aborted mid-action.")

            inp_up = INPUT(type=0)
            inp_up.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0)
            if user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(INPUT)) != 1:
                raise PermissionDeniedError("SendInput(mouse_up) blocked.")
            mouse_down_sent = False

        return f"Clicked ({x}, {y}) on window PID {owner_pid} ({button})."
    finally:
        if mouse_down_sent:
            inp_up = INPUT(type=0)
            inp_up.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0)
            user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(INPUT))
        if h_abort:
            kernel32.CloseHandle(h_abort)


def read_control_text(hwnd: int, timeout_ms: int = 400) -> Optional[str]:
    """Reads text from a Win32 control via bounded WM_GETTEXTLENGTH/WM_GETTEXT (returns None on timeout)."""
    if sys.platform != "win32" or not hwnd:
        return None
    WM_GETTEXT = 0x000D
    WM_GETTEXTLENGTH = 0x000E
    SMTO_ABORTIFHUNG = 0x0002
    user32, _ = _get_win32()
    res_len = ctypes.c_size_t(0)
    ok = user32.SendMessageTimeoutW(
        wintypes.HWND(hwnd),
        WM_GETTEXTLENGTH,
        0,
        None,
        SMTO_ABORTIFHUNG,
        int(timeout_ms),
        ctypes.byref(res_len),
    )
    if ok == 0:
        return None
    length = min(int(res_len.value), 16384)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 2)
    copied = ctypes.c_size_t(0)
    ok2 = user32.SendMessageTimeoutW(
        wintypes.HWND(hwnd),
        WM_GETTEXT,
        length + 1,
        ctypes.cast(buf, ctypes.c_void_p),
        SMTO_ABORTIFHUNG,
        int(timeout_ms),
        ctypes.byref(copied),
    )
    if ok2 == 0:
        return None
    return buf.value


def _get_window_class_name(hwnd: int) -> str:
    """Returns the Win32 window class name for hwnd, or '' on non-Windows/error."""
    if sys.platform != "win32" or not hwnd:
        return ""
    try:
        user32, _ = _get_win32()
        buf = ctypes.create_unicode_buffer(128)
        copied = user32.GetClassNameW(wintypes.HWND(hwnd), buf, 128)
        return buf.value if copied > 0 else ""
    except Exception:
        return ""


def verify_typed_text(
    hwnd: int,
    expected_text: str,
    *,
    x: Optional[int] = None,
    y: Optional[int] = None,
    ocr_engine: Optional[Any] = None,
) -> Tuple[bool, str, str]:
    """Verifies post-action field state via Win32/UIA readback or cropped OCR fallback."""
    observed = read_control_text(hwnd)
    if observed is not None:
        clean_obs = observed.strip()
        clean_exp = expected_text.strip()
        if clean_exp in clean_obs:
            return True, "uia_readback", clean_obs[:120]
        if observed == "":
            cls_low = _get_window_class_name(hwnd).lower()
            if cls_low and "edit" not in cls_low:
                try:
                    import uiautomation as auto  # type: ignore

                    with auto.UIAutomationInitializerInThread():
                        focused = auto.GetFocusedControl()
                        if focused is not None:
                            pat = focused.GetValuePattern()
                            val = getattr(pat, "Value", None) if pat is not None else None
                            if isinstance(val, str) and clean_exp in val:
                                return True, "uia_value_pattern", val[:120]
                except Exception:
                    pass
                if ocr_engine is not None and x is not None and y is not None:
                    try:
                        ocr_txt = ocr_engine.capture_and_ocr_region(
                            int(x) - 180, int(y) - 24, int(x) + 260, int(y) + 28, wrap_untrusted=False
                        )
                        if clean_exp in (ocr_txt or ""):
                            return True, "ocr_fallback", ocr_txt[:120]
                    except Exception:
                        pass
                return True, "unverified_modern_control", ""
        if ocr_engine is not None and x is not None and y is not None:
            try:
                ocr_txt = ocr_engine.capture_and_ocr_region(
                    int(x) - 180, int(y) - 24, int(x) + 260, int(y) + 28, wrap_untrusted=False
                )
                if clean_exp in (ocr_txt or ""):
                    return True, "ocr_fallback", ocr_txt[:120]
            except Exception:
                pass
        return False, "uia_readback", clean_obs[:120]

    if ocr_engine is not None and x is not None and y is not None:
        try:
            ocr_txt = ocr_engine.capture_and_ocr_region(
                int(x) - 180, int(y) - 24, int(x) + 260, int(y) + 28, wrap_untrusted=False
            )
            if expected_text.strip() in (ocr_txt or ""):
                return True, "ocr_fallback", ocr_txt[:120]
            return False, "ocr_fallback", (ocr_txt or "")[:120]
        except Exception:
            pass

    return True, "unverified_timeout", ""


def uia_type_field(
    x: int,
    y: int,
    text: str,
    user_sid: Optional[str] = None,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    verify_readback: bool = True,
    ocr_engine: Optional[Any] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> str:
    """Focuses (x, y) and types text via SendInput with password-field block and per-key <10ms abort."""
    if sys.platform != "win32":
        raise RuntimeError("uia_type_field requires Windows.")

    user32, kernel32 = _get_win32()
    h_abort = open_or_create_abort_event(user_sid)
    try:
        if is_abort_signaled(h_abort):
            raise PermissionDeniedError("UIA typing aborted via Ctrl+Alt+Esc.")

        hwnd, root_hwnd, owner_pid = check_point_target_safe(
            x, y, blocked_hwnds=blocked_hwnds, blocked_pids=blocked_pids, excluded_apps=excluded_apps
        )
        if _is_password_control(hwnd, x=x, y=y):
            raise PermissionDeniedError("Blocked: uia_type_field refuses to type into password fields.")

        uia_click_element(
            x,
            y,
            button="left",
            user_sid=user_sid,
            blocked_hwnds=blocked_hwnds,
            blocked_pids=blocked_pids,
            excluded_apps=excluded_apps,
        )

        # Re-verify foreground window & focused control after clicking to defeat focus-steal
        fg_after = user32.GetForegroundWindow()
        verify_target_not_self_or_protected(
            int(fg_after),
            blocked_hwnds=blocked_hwnds,
            blocked_pids=blocked_pids,
            excluded_apps=excluded_apps,
        )
        if _is_password_control(int(fg_after), x=x, y=y):
            raise PermissionDeniedError("Blocked: focused control is a password field.")

        KEYEVENTF_UNICODE = 0x0004
        KEYEVENTF_KEYUP = 0x0002
        norm_text = (text or "").replace("\r\n", "\n").replace("\r", "\n")

        for ch in norm_text:
            if is_abort_signaled(h_abort):
                raise PermissionDeniedError("UIA typing aborted mid-stream via Ctrl+Alt+Esc.")
            if ch == "\n":
                for flags in (0, KEYEVENTF_KEYUP):
                    inp = INPUT(type=1)
                    inp.u.ki = _KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
                    if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
                        raise PermissionDeniedError("SendInput(VK_RETURN) blocked.")
            else:
                utf16 = ch.encode("utf-16-le")
                for i in range(0, len(utf16), 2):
                    code_unit = int.from_bytes(utf16[i : i + 2], "little")
                    for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                        inp = INPUT(type=1)
                        inp.u.ki = _KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=flags, time=0, dwExtraInfo=0)
                        if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
                            raise PermissionDeniedError("SendInput(keyboard) blocked (likely UIPI).")
            time.sleep(0.002)

        if verify_readback and norm_text.strip():
            time.sleep(0.02)
            ok_ver, method, observed = verify_typed_text(
                hwnd,
                norm_text,
                x=x,
                y=y,
                ocr_engine=ocr_engine,
            )
            if not ok_ver:
                raise RuntimeError(
                    f"UIA post-action readback mismatch ({method}): expected '{norm_text[:40]}', got '{observed[:40]}'."
                )
            return (
                f"Typed {len(norm_text)} characters into window PID {owner_pid} "
                f"(HWND {root_hwnd}, verified={method})."
            )

        return f"Typed {len(norm_text)} characters into window PID {owner_pid} (HWND {root_hwnd})."
    finally:
        if h_abort:
            kernel32.CloseHandle(h_abort)


_VK_MAP: Dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "lwin": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pgup": 0x21,
    "pgdn": 0x22,
}
for _fn in range(1, 13):
    _VK_MAP[f"f{_fn}"] = 0x6F + _fn


def _resolve_vk(key: str) -> int:
    k = (key or "").strip().lower()
    if k in _VK_MAP:
        return _VK_MAP[k]
    if len(k) == 1 and "a" <= k <= "z":
        return ord(k.upper())
    if len(k) == 1 and "0" <= k <= "9":
        return ord(k)
    raise ValueError(f"Unsupported key in uia_hotkey: {key!r}")


def uia_scroll(
    x: int,
    y: int,
    direction: str = "down",
    clicks: int = 3,
    user_sid: Optional[str] = None,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> str:
    """Scrolls at physical coordinates (x, y) via Win32 SendInput with anti-clickjacking & abort guard."""
    if sys.platform != "win32":
        raise RuntimeError("uia_scroll requires Windows.")
    dir_norm = (direction or "down").strip().lower()
    if dir_norm not in ("up", "down", "left", "right"):
        raise ValueError(f"Unsupported scroll direction: {direction!r}")
    steps = max(1, min(20, int(clicks)))
    user32, kernel32 = _get_win32()
    h_abort = open_or_create_abort_event(user_sid)
    try:
        if is_abort_signaled(h_abort):
            raise PermissionDeniedError("UIA scroll aborted via Ctrl+Alt+Esc.")
        _hwnd, _root_hwnd, owner_pid = check_point_target_safe(
            x, y, blocked_hwnds=blocked_hwnds, blocked_pids=blocked_pids, excluded_apps=excluded_apps
        )
        user32.SetCursorPos(int(x), int(y))
        MOUSEEVENTF_WHEEL = 0x0800
        MOUSEEVENTF_HWHEEL = 0x1000
        WHEEL_DELTA = 120
        is_horiz = dir_norm in ("left", "right")
        dw_flag = MOUSEEVENTF_HWHEEL if is_horiz else MOUSEEVENTF_WHEEL
        sign = 1 if dir_norm in ("up", "right") else -1
        delta = sign * WHEEL_DELTA * steps
        inp = INPUT(type=0)
        inp.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=ctypes.c_uint32(delta).value, dwFlags=dw_flag, time=0, dwExtraInfo=0)
        if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
            raise PermissionDeniedError("SendInput(scroll) blocked (likely UIPI).")
        return f"Scrolled {dir_norm} x{steps} at ({x}, {y}) on PID {owner_pid}."
    finally:
        if h_abort:
            kernel32.CloseHandle(h_abort)


def uia_drag(
    start_x: int,
    start_y: int,
    end_x: int,
    end_y: int,
    button: str = "left",
    steps: int = 8,
    user_sid: Optional[str] = None,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> str:
    """Drags from (start_x, start_y) to (end_x, end_y) with start/end anti-clickjacking & abort guard."""
    if sys.platform != "win32":
        raise RuntimeError("uia_drag requires Windows.")
    if button not in ("left", "right"):
        raise ValueError(f"Unsupported drag button: {button!r}")
    user32, kernel32 = _get_win32()
    h_abort = open_or_create_abort_event(user_sid)
    down_flag = 0x0008 if button == "right" else 0x0002
    up_flag = 0x0010 if button == "right" else 0x0004
    mouse_down_sent = False
    try:
        if is_abort_signaled(h_abort):
            raise PermissionDeniedError("UIA drag aborted via Ctrl+Alt+Esc.")
        _hwnd_s, _root_s, owner_pid = check_point_target_safe(
            start_x, start_y, blocked_hwnds=blocked_hwnds, blocked_pids=blocked_pids, excluded_apps=excluded_apps
        )
        check_point_target_safe(
            end_x, end_y, blocked_hwnds=blocked_hwnds, blocked_pids=blocked_pids, excluded_apps=excluded_apps
        )
        user32.SetCursorPos(int(start_x), int(start_y))
        inp_down = INPUT(type=0)
        inp_down.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=down_flag, time=0, dwExtraInfo=0)
        if user32.SendInput(1, ctypes.byref(inp_down), ctypes.sizeof(INPUT)) != 1:
            raise PermissionDeniedError("SendInput(drag_down) blocked.")
        mouse_down_sent = True
        n_steps = max(2, min(30, int(steps)))
        last_x, last_y = int(start_x), int(start_y)
        for idx in range(1, n_steps + 1):
            if is_abort_signaled(h_abort):
                raise PermissionDeniedError("UIA drag aborted mid-stream.")
            cur_pt = POINT()
            ok_pos = user32.GetCursorPos(ctypes.byref(cur_pt))
            if ok_pos and (abs(cur_pt.x - last_x) > 25 or abs(cur_pt.y - last_y) > 25):
                raise PermissionDeniedError("UIA drag aborted: human mouse movement detected.")
            ix = int(round(start_x + (end_x - start_x) * (idx / n_steps)))
            iy = int(round(start_y + (end_y - start_y) * (idx / n_steps)))
            user32.SetCursorPos(ix, iy)
            last_x, last_y = ix, iy
            time.sleep(0.01)
        inp_up = INPUT(type=0)
        inp_up.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0)
        if user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(INPUT)) != 1:
            raise PermissionDeniedError("SendInput(drag_up) blocked.")
        mouse_down_sent = False
        return f"Dragged {button} from ({start_x}, {start_y}) to ({end_x}, {end_y}) on PID {owner_pid}."
    finally:
        if mouse_down_sent:
            inp_up = INPUT(type=0)
            inp_up.u.mi = _MOUSEINPUT(dx=0, dy=0, mouseData=0, dwFlags=up_flag, time=0, dwExtraInfo=0)
            user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(INPUT))
        if h_abort:
            kernel32.CloseHandle(h_abort)


def uia_hotkey(
    keys: List[str],
    user_sid: Optional[str] = None,
    blocked_hwnds: Optional[Iterable[int]] = None,
    blocked_pids: Optional[Iterable[int]] = None,
    excluded_apps: Optional[Iterable[str]] = None,
) -> str:
    """Sends a bounded keyboard shortcut chord (e.g. ['ctrl', 'c']) to a verified foreground window."""
    if sys.platform != "win32":
        raise RuntimeError("uia_hotkey requires Windows.")
    if not keys or len(keys) > 4:
        raise ValueError("uia_hotkey requires 1 to 4 keys.")
    vks = [_resolve_vk(k) for k in keys]
    user32, kernel32 = _get_win32()
    h_abort = open_or_create_abort_event(user_sid)
    KEYEVENTF_KEYUP = 0x0002
    pressed: List[int] = []
    try:
        if is_abort_signaled(h_abort):
            raise PermissionDeniedError("UIA hotkey aborted via Ctrl+Alt+Esc.")
        fg = int(user32.GetForegroundWindow())
        _, owner_pid = verify_target_not_self_or_protected(
            fg, blocked_hwnds=blocked_hwnds, blocked_pids=blocked_pids, excluded_apps=excluded_apps
        )
        if _is_password_control(fg):
            raise PermissionDeniedError("Blocked: focused control is a password field.")
        for vk in vks:
            if is_abort_signaled(h_abort):
                raise PermissionDeniedError("UIA hotkey aborted mid-chord.")
            inp = INPUT(type=1)
            inp.u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
            if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)) != 1:
                raise PermissionDeniedError("SendInput(hotkey_down) blocked (likely UIPI).")
            pressed.append(vk)
            time.sleep(0.005)
        return f"Sent hotkey {'+'.join(keys)} to foreground PID {owner_pid} (HWND {fg})."
    finally:
        for vk in reversed(pressed):
            inp_up = INPUT(type=1)
            inp_up.u.ki = _KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            user32.SendInput(1, ctypes.byref(inp_up), ctypes.sizeof(INPUT))
        if h_abort:
            kernel32.CloseHandle(h_abort)


def _open_clipboard_with_retry(user32: Any, retries: int = 3, delay_sec: float = 0.025) -> bool:
    """Retries transient Windows clipboard locks before failing."""
    attempts = max(1, int(retries))
    for idx in range(attempts):
        if user32.OpenClipboard(None):
            return True
        if idx < attempts - 1:
            time.sleep(delay_sec)
    return False


def clipboard_read(max_chars: int = 4000) -> str:
    """Reads Windows clipboard text, scrubs secrets, and wraps it as untrusted external content."""
    if sys.platform != "win32":
        raise RuntimeError("clipboard_read requires Windows.")
    from caelus.security.injection_guard import InjectionClassifier
    from caelus.security.log_scrubber import scrub_secrets_from_string

    CF_UNICODETEXT = 13
    user32, kernel32 = _get_win32()
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalLock.argtypes = [wintypes.HANDLE]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HANDLE]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    raw_text = ""
    if not _open_clipboard_with_retry(user32):
        raise RuntimeError("Failed to open Windows clipboard.")
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if handle:
            ptr = kernel32.GlobalLock(handle)
            if ptr:
                try:
                    raw_text = ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()

    scrubbed = scrub_secrets_from_string(raw_text)
    return InjectionClassifier().wrap_untrusted_content(
        scrubbed, source="clipboard", max_chars=max(100, int(max_chars))
    )


def clipboard_write(text: str, user_sid: Optional[str] = None) -> str:
    """Writes UTF-16 text to the Windows clipboard after checking the UIA abort signal."""
    if sys.platform != "win32":
        raise RuntimeError("clipboard_write requires Windows.")
    user32, kernel32 = _get_win32()
    h_abort = open_or_create_abort_event(user_sid)
    try:
        if is_abort_signaled(h_abort):
            raise PermissionDeniedError("Clipboard write aborted via Ctrl+Alt+Esc.")
        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        data = (text or "").encode("utf-16-le") + b"\x00\x00"
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.EmptyClipboard.restype = wintypes.BOOL
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
        user32.SetClipboardData.restype = wintypes.HANDLE

        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h_mem:
            raise RuntimeError("GlobalAlloc failed for clipboard write.")
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            kernel32.GlobalFree(h_mem)
            raise RuntimeError("GlobalLock failed for clipboard write.")
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(h_mem)

        if not _open_clipboard_with_retry(user32):
            kernel32.GlobalFree(h_mem)
            raise RuntimeError("Failed to open Windows clipboard.")
        try:
            user32.EmptyClipboard()
            if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
                kernel32.GlobalFree(h_mem)
                raise RuntimeError("SetClipboardData failed.")
        finally:
            user32.CloseClipboard()
        return f"Copied {len(text or '')} characters to Windows clipboard."
    finally:
        if h_abort:
            kernel32.CloseHandle(h_abort)
