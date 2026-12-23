"""Playwright-backed BrowserSessionManager with SSRF protection, tab limits, and injection guards."""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from caelus.protocols import PermissionDeniedError
from caelus.security.injection_guard import InjectionClassifier
from caelus.tools.http_fetch import validate_http_url, validate_public_ip

logger = logging.getLogger(__name__)

MAX_BROWSER_TABS = 3
DEFAULT_BROWSER_IDLE_TIMEOUT_S = 300.0


class BrowserSessionManager:
    """Lazy-spawned single Chromium session with <=3 tabs, idle auto-close, SSRF checks, and DOM/a11y extraction."""

    def __init__(
        self,
        profile_dir: Optional[Path] = None,
        max_tabs: int = MAX_BROWSER_TABS,
        idle_timeout_s: float = DEFAULT_BROWSER_IDLE_TIMEOUT_S,
        allowed_domains: Optional[List[str]] = None,
        headless: bool = True,
        allow_local_test: bool = False,
    ) -> None:
        self.profile_dir = Path(profile_dir) if profile_dir else (Path.home() / ".caelus" / "browser_profiles" / "default")
        self.max_tabs = max(1, min(int(max_tabs), MAX_BROWSER_TABS))
        self.idle_timeout_s = max(10.0, float(idle_timeout_s))
        self.allowed_domains = allowed_domains
        self.headless = bool(headless)
        self._allow_local_test = bool(allow_local_test)

        self._lock = asyncio.Lock()
        self._playwright: Any = None
        self._context: Any = None
        self._pages: OrderedDict[str, Any] = OrderedDict()
        self._last_used_at: float = 0.0
        self._classifier = InjectionClassifier()

    @property
    def active_tab_count(self) -> int:
        return len(self._pages)

    @property
    def is_running(self) -> bool:
        return self._context is not None

    def validate_navigation_url(self, url: str) -> str:
        """Validates URL syntax and enforces SSRF/public-IP blocking unless allow_local_test=True."""
        if self._allow_local_test:
            parsed = urlparse((url or "").strip())
            if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
                raise PermissionDeniedError("Invalid URL for browser navigation.")
            return url.strip()

        validate_http_url(url, allowed_domains=self.allowed_domains)
        parsed = urlparse(url.strip())
        host = (parsed.hostname or "").rstrip(".")
        port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

        try:
            validate_public_ip(host)
            return url.strip()
        except ValueError:
            pass

        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise PermissionDeniedError(f"DNS resolution failed for '{host}': {exc}") from exc

        if not infos:
            raise PermissionDeniedError(f"DNS returned no addresses for '{host}'.")
        for info in infos:
            validate_public_ip(info[4][0])
        return url.strip()

    async def _validate_navigation_url_async(self, url: str) -> str:
        """Runs SSRF DNS validation off the asyncio event loop."""
        return await asyncio.to_thread(self.validate_navigation_url, url)

    async def _ensure_context(self) -> Any:
        if self._context is not None:
            self._last_used_at = time.monotonic()
            return self._context

        from playwright.async_api import async_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            self._playwright = await async_playwright().start()
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=self.headless,
                accept_downloads=False,
            )
            if not self._allow_local_test:
                async def _ssrf_route(route: Any) -> None:
                    req_url = route.request.url
                    if req_url.startswith(("http://", "https://")):
                        try:
                            await self._validate_navigation_url_async(req_url)
                        except PermissionDeniedError:
                            await route.abort("blockedbyclient")
                            return
                    elif not req_url.startswith(("about:", "data:", "blob:")):
                        await route.abort("blockedbyclient")
                        return
                    await route.continue_()

                await self._context.route("**/*", _ssrf_route)
        except Exception:
            if self._context is not None:
                try:
                    await self._context.close()
                except Exception:
                    pass
                self._context = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
            raise

        self._last_used_at = time.monotonic()
        return self._context

    async def _get_or_open_page(self, tab_id: str = "tab-1") -> Any:
        await self._ensure_context()
        clean_id = (tab_id or "tab-1").strip() or "tab-1"
        if clean_id in self._pages:
            page = self._pages[clean_id]
            if not page.is_closed():
                self._pages.move_to_end(clean_id)
                self._last_used_at = time.monotonic()
                return page
            self._pages.pop(clean_id, None)

        while len(self._pages) >= self.max_tabs:
            old_id, old_page = self._pages.popitem(last=False)
            try:
                if not old_page.is_closed():
                    await old_page.close()
            except Exception:
                pass
            logger.debug("Evicted oldest browser tab '%s' to preserve <=%d tab cap.", old_id, self.max_tabs)

        page = await self._context.new_page()
        self._pages[clean_id] = page
        self._last_used_at = time.monotonic()
        return page

    async def close_if_idle(self) -> bool:
        """Closes Chromium if idle longer than idle_timeout_s. Returns True if closed."""
        if self._context is None:
            return False
        if (time.monotonic() - self._last_used_at) >= self.idle_timeout_s:
            await self.close()
            return True
        return False

    async def close(self) -> str:
        """Closes all open tabs, browser context, and Playwright driver."""
        async with self._lock:
            for p in list(self._pages.values()):
                try:
                    if not p.is_closed():
                        await p.close()
                except Exception:
                    pass
            self._pages.clear()
            if self._context is not None:
                try:
                    await self._context.close()
                except Exception:
                    pass
                self._context = None
            if self._playwright is not None:
                try:
                    await self._playwright.stop()
                except Exception:
                    pass
                self._playwright = None
        return "Browser session closed."

    async def navigate(self, url: str, tab_id: str = "tab-1", timeout_ms: int = 20000) -> str:
        """Navigates tab_id to url after SSRF validation and returns wrapped page summary."""
        safe_url = await self._validate_navigation_url_async(url)
        async with self._lock:
            page = await self._get_or_open_page(tab_id)
            await page.goto(safe_url, wait_until="domcontentloaded", timeout=max(1000, int(timeout_ms)))
            final_url = page.url
            if final_url.startswith(("http://", "https://")):
                await self._validate_navigation_url_async(final_url)
            title = await page.title()
            text = await page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
            self._last_used_at = time.monotonic()

        wrapped = self._classifier.wrap_untrusted_content(text or "", source="browser_dom", source_url=final_url, max_chars=8000)
        return json.dumps({
            "tab_id": tab_id,
            "url": final_url,
            "title": title,
            "content": wrapped,
        }, ensure_ascii=False)

    async def inspect_page(self, tab_id: str = "tab-1", max_elements: int = 40) -> str:
        """Inspects interactive DOM/accessibility elements on tab_id (masking password values)."""
        async with self._lock:
            if tab_id not in self._pages or self._pages[tab_id].is_closed():
                raise PermissionDeniedError(f"Browser tab '{tab_id}' is not open. Call browser_navigate first.")
            page = self._pages[tab_id]
            title = await page.title()
            url = page.url
            elements = await page.evaluate(
                """(limit) => {
                    const esc = (s) => (window.CSS && CSS.escape)
                        ? CSS.escape(String(s))
                        : String(s).replace(/([^a-zA-Z0-9_-])/g, '\\\\$1');
                    const nthOfType = (el) => {
                        let idx = 1;
                        let sib = el.previousElementSibling;
                        while (sib) {
                            if (sib.tagName === el.tagName) idx++;
                            sib = sib.previousElementSibling;
                        }
                        return idx;
                    };
                    const els = Array.from(document.querySelectorAll('a, button, input, textarea, select, [role]'))
                        .filter((el) => {
                            const r = el.getBoundingClientRect();
                            return r.width > 0 && r.height > 0;
                        });
                    return els.slice(0, limit).map((el) => {
                        const tag = el.tagName.toLowerCase();
                        const type = (el.getAttribute('type') || '').toLowerCase();
                        const isPwd = tag === 'input' && type === 'password';
                        const nameVal = el.getAttribute('name');
                        const aria = el.getAttribute('aria-label');
                        let selector = '';
                        if (el.id) {
                            selector = '#' + esc(el.id);
                        } else if (nameVal) {
                            selector = `${tag}[name="${String(nameVal).replace(/"/g, '\\\\"')}"]`;
                        } else if (aria) {
                            selector = `${tag}[aria-label="${String(aria).replace(/"/g, '\\\\"')}"]`;
                        } else {
                            selector = `${tag}:nth-of-type(${nthOfType(el)})`;
                        }
                        return {
                            tag,
                            role: el.getAttribute('role') || tag,
                            selector,
                            text: (el.innerText || aria || '').trim().slice(0, 80),
                            type,
                            value: isPwd ? '[MASKED]' : (el.value !== undefined ? String(el.value).slice(0, 120) : ''),
                        };
                    });
                }""",
                max(1, min(int(max_elements), 100)),
            )
            self._last_used_at = time.monotonic()

        raw_json = json.dumps({"title": title, "elements": elements}, ensure_ascii=False)
        wrapped = self._classifier.wrap_untrusted_content(raw_json, source="browser_a11y", source_url=url, max_chars=12000)
        return json.dumps({"tab_id": tab_id, "url": url, "snapshot": wrapped}, ensure_ascii=False)

    async def click(self, selector: str, tab_id: str = "tab-1", timeout_ms: int = 10000) -> str:
        """Clicks an element on tab_id and returns updated URL/title/status."""
        clean_sel = (selector or "").strip()
        if not clean_sel:
            raise PermissionDeniedError("Selector must be non-empty.")
        async with self._lock:
            if tab_id not in self._pages or self._pages[tab_id].is_closed():
                raise PermissionDeniedError(f"Browser tab '{tab_id}' is not open.")
            page = self._pages[tab_id]
            await page.locator(clean_sel).first.click(timeout=max(1000, int(timeout_ms)))
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=3000)
            except Exception:
                pass
            final_url = page.url
            if final_url.startswith(("http://", "https://")):
                await self._validate_navigation_url_async(final_url)
            title = await page.title()
            body_text = await page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
            self._last_used_at = time.monotonic()

        wrapped = self._classifier.wrap_untrusted_content(body_text or "", source="browser_dom", source_url=final_url, max_chars=4000)
        return json.dumps({
            "tab_id": tab_id,
            "clicked": clean_sel,
            "url": final_url,
            "title": title,
            "content": wrapped,
        }, ensure_ascii=False)

    async def type_text(
        self,
        selector: str,
        text: str,
        submit: bool = False,
        tab_id: str = "tab-1",
        timeout_ms: int = 10000,
    ) -> str:
        """Fills text into a non-password field, verifies input_value() readback, and optionally submits."""
        clean_sel = (selector or "").strip()
        if not clean_sel:
            raise PermissionDeniedError("Selector must be non-empty.")
        async with self._lock:
            if tab_id not in self._pages or self._pages[tab_id].is_closed():
                raise PermissionDeniedError(f"Browser tab '{tab_id}' is not open.")
            page = self._pages[tab_id]
            loc = page.locator(clean_sel).first
            input_type = await loc.evaluate("el => (el.getAttribute('type') || '').toLowerCase()")
            if input_type == "password":
                raise PermissionDeniedError("Blocked: browser_type refuses to type into password fields.")

            is_contenteditable = await loc.evaluate("el => Boolean(el.isContentEditable)")
            eff_timeout = max(1000, int(timeout_ms))
            if is_contenteditable:
                await loc.click(timeout=eff_timeout)
                try:
                    await loc.fill(text, timeout=eff_timeout)
                except Exception:
                    await page.keyboard.type(text)
                readback = await loc.inner_text(timeout=3000)
                verified = text.strip() in (readback or "")
            else:
                await loc.fill(text, timeout=eff_timeout)
                readback = await loc.input_value(timeout=3000)
                verified = readback == text
            if not verified:
                raise RuntimeError(f"Browser input verification failed: expected '{text[:40]}', got '{readback[:40]}'.")

            if submit:
                await loc.press("Enter")
                try:
                    await page.wait_for_load_state("domcontentloaded", timeout=3000)
                except Exception:
                    pass

            final_url = page.url
            if submit and final_url.startswith(("http://", "https://")):
                await self._validate_navigation_url_async(final_url)
            title = await page.title()
            body_text = await page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
            self._last_used_at = time.monotonic()

        wrapped = self._classifier.wrap_untrusted_content(body_text or "", source="browser_dom", source_url=final_url, max_chars=4000)
        return json.dumps({
            "tab_id": tab_id,
            "selector": clean_sel,
            "verified": verified,
            "submitted": bool(submit),
            "url": final_url,
            "title": title,
            "content": wrapped,
        }, ensure_ascii=False)

    async def extract_content(self, tab_id: str = "tab-1", max_chars: int = 12000) -> str:
        """Extracts readable text from tab_id wrapped in InjectionClassifier <retrieved_context>."""
        async with self._lock:
            if tab_id not in self._pages or self._pages[tab_id].is_closed():
                raise PermissionDeniedError(f"Browser tab '{tab_id}' is not open.")
            page = self._pages[tab_id]
            url = page.url
            title = await page.title()
            text = await page.evaluate("() => (document.body && document.body.innerText) ? document.body.innerText : ''")
            self._last_used_at = time.monotonic()

        wrapped = self._classifier.wrap_untrusted_content(text or "", source="browser_dom", source_url=url, max_chars=max_chars)
        return json.dumps({"tab_id": tab_id, "url": url, "title": title, "content": wrapped}, ensure_ascii=False)
