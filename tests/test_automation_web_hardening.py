"""Offline unit tests for UIA, SoM grounding, Browser, and http_fetch hardening (Pass #11)."""

from __future__ import annotations

import io
import sys
import time
import types
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from caelus.protocols import CaelusError, PermissionDeniedError
from caelus.tools.browser import BrowserSessionManager
from caelus.tools.http_fetch import http_fetch
from caelus.tools.som_grounding import SomGroundingEngine
from caelus.tools.uia import uia_drag, verify_typed_text


def _make_png(size=(100, 100), color=(30, 40, 50)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def test_uia_verify_typed_text_allows_modern_browser_empty_wm_gettext():
    with (
        patch("caelus.tools.uia.read_control_text", return_value=""),
        patch("caelus.tools.uia._get_window_class_name", return_value="Chrome_RenderWidgetHostHWND"),
    ):
        ok, method, obs = verify_typed_text(1234, "hello")
        assert (ok, method, obs) == (True, "unverified_modern_control", "")

    with (
        patch("caelus.tools.uia.read_control_text", return_value=""),
        patch("caelus.tools.uia._get_window_class_name", return_value="Edit"),
    ):
        ok_edit, method_edit, obs_edit = verify_typed_text(1234, "hello")
        assert (ok_edit, method_edit, obs_edit) == (False, "uia_readback", "")


def test_uia_drag_aborts_on_human_mouse_movement(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    cursor_calls = []
    sent_inputs = []

    class FakeUser32:
        def SetCursorPos(self, x, y):
            return 1

        def GetCursorPos(self, pt_ref):
            cursor_calls.append(1)
            pt = pt_ref._obj
            if len(cursor_calls) == 2:
                pt.x = 110
                pt.y = 110
            else:
                pt.x = 10
                pt.y = 10
            return 1

        def SendInput(self, count, inp_ref, size):
            sent_inputs.append(inp_ref._obj.u.mi.dwFlags)
            return 1

    class FakeKernel32:
        def CloseHandle(self, h):
            return 1

    with (
        patch("caelus.tools.uia._get_win32", return_value=(FakeUser32(), FakeKernel32())),
        patch("caelus.tools.uia.check_point_target_safe", return_value=(1, 1, 999)),
        patch("caelus.tools.uia.open_or_create_abort_event", return_value=123),
        patch("caelus.tools.uia.is_abort_signaled", return_value=False),
    ):
        with pytest.raises(PermissionDeniedError, match="human mouse movement"):
            uia_drag(10, 10, 200, 200, button="left", steps=5)

    # MOUSEEVENTF_LEFTDOWN (0x0002) followed by MOUSEEVENTF_LEFTUP (0x0004) in finally
    assert 0x0002 in sent_inputs
    assert 0x0004 in sent_inputs


def test_som_skips_password_fields_and_expires_stale_marks():
    png = _make_png()
    engine = SomGroundingEngine(mark_ttl_sec=1.0)
    res = engine.annotate(
        png,
        uia_elements=[
            {"name": "Submit", "rect": [10, 10, 60, 40], "is_password": False},
            {"name": "Password", "rect": [10, 50, 80, 80], "is_password": True},
        ],
    )
    assert len(res.marks) == 1
    assert engine.resolve_mark(1)["label"] == "Submit"

    engine._marks_created_at = time.monotonic() - 5.0
    with pytest.raises(ValueError, match="Expired"):
        engine.resolve_mark(1)


@pytest.mark.asyncio
async def test_browser_ensure_context_cleans_up_playwright_on_launch_error(tmp_path: Path, monkeypatch):
    fake_pw = MagicMock()
    fake_pw.chromium.launch_persistent_context = AsyncMock(side_effect=RuntimeError("no browser"))
    fake_pw.stop = AsyncMock()

    class FakeCM:
        async def start(self):
            return fake_pw

    fake_mod = types.ModuleType("playwright.async_api")
    fake_mod.async_playwright = lambda: FakeCM()
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_mod)

    mgr = BrowserSessionManager(profile_dir=tmp_path / "profile")
    with pytest.raises(RuntimeError, match="no browser"):
        await mgr._ensure_context()

    fake_pw.stop.assert_awaited_once()
    assert mgr._playwright is None
    assert mgr._context is None


@pytest.mark.asyncio
async def test_browser_type_text_validates_post_submit_url_async(tmp_path: Path):
    fake_loc = MagicMock()

    async def _eval_side_effect(script):
        if "isContentEditable" in script:
            return False
        return "text"

    fake_loc.evaluate = AsyncMock(side_effect=_eval_side_effect)
    fake_loc.fill = AsyncMock()
    fake_loc.input_value = AsyncMock(return_value="query")

    class FakePage:
        def __init__(self):
            self.url = "https://example.com/search"

        def is_closed(self):
            return False

        def locator(self, _sel):
            wrapper = MagicMock()
            wrapper.first = fake_loc
            return wrapper

        async def wait_for_load_state(self, *args, **kwargs):
            return None

    page = FakePage()

    async def _press(key):
        if key == "Enter":
            page.url = "http://127.0.0.1/admin"

    fake_loc.press = AsyncMock(side_effect=_press)

    mgr = BrowserSessionManager(profile_dir=tmp_path / "profile", allow_local_test=False)
    mgr._pages["tab-1"] = page

    with pytest.raises(PermissionDeniedError):
        await mgr.type_text("#q", "query", submit=True, tab_id="tab-1")


@pytest.mark.asyncio
async def test_http_fetch_blocks_mid_chain_https_downgrade_and_binary_content(monkeypatch):
    class FakeResp:
        def __init__(self, status_code, headers):
            self.status_code = status_code
            self.headers = headers

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_raw(self):
            yield b"%PDF-1.7"

    # Case 1: http -> 302 https -> 302 http (mid-chain downgrade)
    downgrade_responses = {
        "http://example.com": FakeResp(302, {"location": "https://example.com"}),
        "https://example.com": FakeResp(302, {"location": "http://example.com/leak"}),
    }

    class DowngradeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, headers=None, cookies=None):
            return downgrade_responses[url]

    with patch("caelus.tools.http_fetch.httpx.AsyncClient", DowngradeClient):
        with pytest.raises(PermissionDeniedError, match="downgrade"):
            await http_fetch("http://example.com")

    # Case 2: application/pdf binary content blocked
    class BinaryClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, headers=None, cookies=None):
            return FakeResp(200, {"content-type": "application/pdf"})

    with patch("caelus.tools.http_fetch.httpx.AsyncClient", BinaryClient):
        with pytest.raises(CaelusError, match="binary Content-Type"):
            await http_fetch("https://example.com/file.pdf")
