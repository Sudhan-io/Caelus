"""DPI-aware screen capture and coordinate transforms for CAELUS Phase 5."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import struct
import sys
import zlib
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from caelus.protocols import PermissionDeniedError


def normalize_excluded_apps(excluded_apps: Optional[Iterable[str]]) -> Set[str]:
    """Normalizes excluded process names to lowercase (including stem and .exe variants)."""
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


def get_foreground_process_name() -> Optional[str]:
    """Returns the executable name of the active foreground window on Windows, or None."""
    if sys.platform != "win32":
        return None
    try:
        import psutil

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return None
        return psutil.Process(int(pid.value)).name()
    except Exception:
        return None


def assert_foreground_not_excluded(excluded_apps: Optional[Iterable[str]]) -> None:
    """Raises PermissionDeniedError if the active foreground process is in excluded_apps."""
    excl = normalize_excluded_apps(excluded_apps)
    if not excl:
        return
    pname = get_foreground_process_name()
    if not pname:
        return
    low = pname.strip().lower()
    if low in excl or (low.endswith(".exe") and low[:-4] in excl):
        raise PermissionDeniedError(
            f"Blocked: foreground application '{pname}' is in desktop_control.excluded_apps."
        )


@dataclass(frozen=True)
class DisplayCoordinateTransform:
    """Converts between physical pixels (Per-Monitor V2), logical CSS pixels, and [0..1000] VLM coords."""

    origin_x: int = 0
    origin_y: int = 0
    width_phys: int = 1920
    height_phys: int = 1080
    scale_factor: float = 1.0

    def physical_to_logical(self, x_phys: int, y_phys: int) -> Tuple[float, float]:
        sf = self.scale_factor if self.scale_factor > 0 else 1.0
        return (
            round((x_phys - self.origin_x) / sf, 2),
            round((y_phys - self.origin_y) / sf, 2),
        )

    def logical_to_physical(self, x_log: float, y_log: float) -> Tuple[int, int]:
        sf = self.scale_factor if self.scale_factor > 0 else 1.0
        return (
            int(round(self.origin_x + x_log * sf)),
            int(round(self.origin_y + y_log * sf)),
        )

    def physical_to_vlm_normalized(self, x_phys: int, y_phys: int) -> Tuple[int, int]:
        w = max(1, self.width_phys)
        h = max(1, self.height_phys)
        nx = max(0, min(1000, int(round(((x_phys - self.origin_x) / w) * 1000.0))))
        ny = max(0, min(1000, int(round(((y_phys - self.origin_y) / h) * 1000.0))))
        return (nx, ny)

    def vlm_normalized_to_physical(self, x_norm: float, y_norm: float) -> Tuple[int, int]:
        cx = max(0.0, min(1000.0, float(x_norm)))
        cy = max(0.0, min(1000.0, float(y_norm)))
        max_x = self.origin_x + max(0, self.width_phys - 1)
        max_y = self.origin_y + max(0, self.height_phys - 1)
        px = min(max_x, int(round(self.origin_x + (cx / 1000.0) * self.width_phys)))
        py = min(max_y, int(round(self.origin_y + (cy / 1000.0) * self.height_phys)))
        return (px, py)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def encode_bgra_to_png(bgra_bytes: bytes, width: int, height: int) -> bytes:
    """Vectorized pure-Python PNG encoder for top-down 32-bit BGRA bitmaps."""
    if width <= 0 or height <= 0:
        raise ValueError("Invalid image dimensions for PNG encoding")
    stride = width * 4
    expected_len = stride * height
    if len(bgra_bytes) < expected_len:
        raise ValueError(f"BGRA buffer too small: got {len(bgra_bytes)}, expected {expected_len}")

    # Convert BGRA -> RGBA using slice assignment (orders of magnitude faster than per-pixel loops)
    rgba = bytearray(expected_len)
    rgba[0::4] = bgra_bytes[2:expected_len:4]
    rgba[1::4] = bgra_bytes[1:expected_len:4]
    rgba[2::4] = bgra_bytes[0:expected_len:4]
    rgba[3::4] = b"\xff" * (width * height)

    row_len = stride + 1
    raw_rows = bytearray(row_len * height)
    mv_rgba = memoryview(rgba)
    for y in range(height):
        dst_start = y * row_len
        raw_rows[dst_start] = 0  # filter type 0
        raw_rows[dst_start + 1 : dst_start + row_len] = mv_rgba[y * stride : (y + 1) * stride]

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _init_capture_win32():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.GetSystemMetrics.restype = ctypes.c_int

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.BitBlt.argtypes = [
        wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [
        wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT,
    ]
    gdi32.GetDIBits.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
    return user32, gdi32


def _get_monitor_rects() -> List[Tuple[int, int, int, int]]:
    """Returns physical (left, top, width, height) sorted with primary monitor first."""
    if sys.platform != "win32":
        return [(0, 0, 1920, 1080)]
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    monitors: List[Tuple[bool, Tuple[int, int, int, int]]] = []

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL

    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HMONITOR,
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.LPARAM,
    )
    user32.EnumDisplayMonitors.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), MONITORENUMPROC, wintypes.LPARAM]
    user32.EnumDisplayMonitors.restype = wintypes.BOOL

    def _cb(hmon, _hdc, lprc, _lparam):
        r = lprc.contents
        mi = MONITORINFO()
        mi.cbSize = ctypes.sizeof(MONITORINFO)
        is_primary = False
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            is_primary = bool(mi.dwFlags & 1)
        monitors.append((is_primary, (r.left, r.top, r.right - r.left, r.bottom - r.top)))
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    if not monitors:
        w = user32.GetSystemMetrics(0) or 1920
        h = user32.GetSystemMetrics(1) or 1080
        return [(0, 0, w, h)]
    monitors.sort(key=lambda item: (not item[0], item[1][0], item[1][1]))
    return [rect for _, rect in monitors]


def capture_screen(
    monitor_index: int = 0,
    excluded_apps: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    """Captures the requested monitor via Win32 BitBlt (respects WDA_EXCLUDEFROMCAPTURE)."""
    if sys.platform != "win32":
        raise RuntimeError("screen_capture requires Windows.")
    if excluded_apps:
        assert_foreground_not_excluded(excluded_apps)

    rects = _get_monitor_rects()
    if monitor_index < 0 or monitor_index >= len(rects):
        monitor_index = 0
    ox, oy, width, height = rects[monitor_index]

    user32, gdi32 = _init_capture_win32()

    SRCCOPY = 0x00CC0020
    CAPTUREBLT = 0x40000000
    BI_RGB = 0
    DIB_RGB_COLORS = 0

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", wintypes.LONG),
            ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", wintypes.LONG),
            ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    hdc_screen = user32.GetDC(None)
    if not hdc_screen:
        raise RuntimeError("GetDC(NULL) failed")
    hdc_mem = None
    h_bmp = None
    old_obj = None
    try:
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        if not hdc_mem:
            raise RuntimeError("CreateCompatibleDC failed")
        h_bmp = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        if not h_bmp:
            raise RuntimeError("CreateCompatibleBitmap failed")
        old_obj = gdi32.SelectObject(hdc_mem, h_bmp)
        if not gdi32.BitBlt(hdc_mem, 0, 0, width, height, hdc_screen, ox, oy, SRCCOPY | CAPTUREBLT):
            raise RuntimeError(f"BitBlt failed with error {ctypes.get_last_error()}")

        bmi = BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.biWidth = width
        bmi.biHeight = -height  # top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = BI_RGB

        buf_size = width * height * 4
        buf = (ctypes.c_ubyte * buf_size)()
        lines = gdi32.GetDIBits(hdc_mem, h_bmp, 0, height, buf, ctypes.byref(bmi), DIB_RGB_COLORS)
        if lines == 0:
            raise RuntimeError(f"GetDIBits failed with error {ctypes.get_last_error()}")
        png_bytes = encode_bgra_to_png(bytes(buf), width, height)
    finally:
        if old_obj and hdc_mem:
            gdi32.SelectObject(hdc_mem, old_obj)
        if h_bmp:
            gdi32.DeleteObject(h_bmp)
        if hdc_mem:
            gdi32.DeleteDC(hdc_mem)
        user32.ReleaseDC(None, hdc_screen)

    b64 = base64.b64encode(png_bytes).decode("ascii")
    return {
        "summary": f"Captured monitor {monitor_index} ({width}x{height} at {ox},{oy})",
        "monitor_index": monitor_index,
        "width": width,
        "height": height,
        "origin_x": ox,
        "origin_y": oy,
        "image_base64": b64,
        "transform": {"origin_x": ox, "origin_y": oy, "width": width, "height": height},
        "_multimodal_image_url": f"data:image/png;base64,{b64}",
    }
