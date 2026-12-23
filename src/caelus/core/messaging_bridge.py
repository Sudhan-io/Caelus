"""Optional fail-closed Telegram messaging bridge with DPAPI keyring token and HMAC callback approvals."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import secrets
import time
from typing import Any, Callable, Dict, Optional, Set

import httpx

from caelus.config import MessagingBridgeConfig
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.log_scrubber import scrub_secrets_from_string

logger = logging.getLogger(__name__)


def load_telegram_bot_token() -> Optional[str]:
    """Loads Telegram bot token exclusively from OS credential store (Windows DPAPI keyring)."""
    try:
        import keyring
        from caelus.config import SERVICE_NAME

        for service_name in (SERVICE_NAME, "caelus"):
            tok = keyring.get_password(service_name, "telegram_bot")
            if tok and tok.strip():
                return tok.strip()
        return None
    except Exception:
        return None


class TelegramBridge:
    """Fail-closed Telegram Bot API bridge scoped to explicit integer chat/user allowlists."""

    def __init__(
        self,
        core_service: Any,
        config: MessagingBridgeConfig,
        *,
        token_loader: Optional[Callable[[], Optional[str]]] = None,
    ) -> None:
        self.core_service = core_service
        self.config = config
        self._token_loader = token_loader or load_telegram_bot_token
        self._hmac_key: bytes = secrets.token_bytes(32)
        self._pending_approvals: Dict[str, asyncio.Future[ApprovalResponse]] = {}
        self._pending_meta: Dict[str, Dict[str, Any]] = {}
        self._task: Optional[asyncio.Task[None]] = None
        self._dispatch_tasks: Set[asyncio.Task[Any]] = set()
        self._dispatch_sem: asyncio.Semaphore = asyncio.Semaphore(8)
        self._running: bool = False
        self._offset: int = 0
        self._client: Optional[httpx.AsyncClient] = None
        self._base_url: str = ""

    def get_allowed_ids(self) -> Set[int]:
        ids: Set[int] = set()
        for raw in getattr(self.config, "allowed_chat_ids", []) or []:
            if type(raw) is int and raw > 0:
                ids.add(raw)
        return ids

    def is_authorized_sender(self, chat_id: Any, from_id: Any) -> bool:
        """Fail-closed: requires non-empty integer allowlist AND both chat_id and from_id in allowlist."""
        allowed = self.get_allowed_ids()
        if not allowed:
            return False
        if type(chat_id) is not int or type(from_id) is not int:
            return False
        return chat_id in allowed and from_id in allowed

    def sign_callback(self, action: str, request_id: str) -> str:
        msg = f"{action}:{request_id}".encode("utf-8")
        sig = hmac.new(self._hmac_key, msg, hashlib.sha256).hexdigest()[:24]
        return f"{action}:{request_id}:{sig}"

    def verify_callback(self, data: str) -> Optional[tuple[str, str]]:
        parts = (data or "").split(":", 2)
        if len(parts) != 3:
            return None
        action, req_id, sig = parts
        if action not in ("approve", "deny") or not req_id:
            return None
        expected = hmac.new(self._hmac_key, f"{action}:{req_id}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
        if not hmac.compare_digest(sig, expected):
            return None
        return (action, req_id)

    def resolve_callback_query(self, callback_query: Dict[str, Any]) -> bool:
        """Handles an inline-button approval callback after strict sender + HMAC verification."""
        msg = callback_query.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        from_id = (callback_query.get("from") or {}).get("id")
        if not self.is_authorized_sender(chat_id, from_id):
            return False
        parsed = self.verify_callback(str(callback_query.get("data") or ""))
        if parsed is None:
            return False
        action, req_id = parsed
        fut = self._pending_approvals.pop(req_id, None)
        meta = self._pending_meta.pop(req_id, {})
        if fut is None or fut.done():
            return False
        approved = action == "approve"
        tier3 = bool(meta.get("requires_double_confirmation", False))
        fut.set_result(
            ApprovalResponse(
                request_id=req_id,
                approved=approved,
                double_confirmed=approved and tier3,
            )
        )
        return True

    async def request_approval(self, req: ApprovalRequest) -> ApprovalResponse:
        """Sends an inline Approve/Deny prompt to the Telegram chat and awaits the signed callback."""
        raw_sid = getattr(req, "session_id", None)
        if not raw_sid and hasattr(self.core_service, "get_current_turn_session_id"):
            raw_sid = self.core_service.get_current_turn_session_id()
        session_id = str(raw_sid or "")
        if not session_id.startswith("telegram:"):
            return ApprovalResponse(
                request_id=req.request_id,
                approved=False,
                double_confirmed=False,
                reason="Invalid Telegram session for approval.",
            )
        try:
            chat_id = int(session_id.split(":", 1)[1])
        except (ValueError, IndexError):
            return ApprovalResponse(
                request_id=req.request_id,
                approved=False,
                double_confirmed=False,
                reason="Invalid Telegram chat_id for approval.",
            )
        if chat_id not in self.get_allowed_ids():
            return ApprovalResponse(
                request_id=req.request_id,
                approved=False,
                double_confirmed=False,
                reason="Unauthorized Telegram chat_id for approval.",
            )

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[ApprovalResponse] = loop.create_future()
        self._pending_approvals[req.request_id] = fut
        self._pending_meta[req.request_id] = {
            "requires_double_confirmation": bool(getattr(req, "requires_double_confirmation", False)),
        }

        safe_tool = scrub_secrets_from_string(str(req.tool_name or "tool"))
        safe_reason = scrub_secrets_from_string(str(req.reason or "Interactive approval required."))
        text = f"Approval required for `{safe_tool}`:\n{safe_reason}"[:3800]
        reply_markup = {
            "inline_keyboard": [
                [
                    {"text": "Approve", "callback_data": self.sign_callback("approve", req.request_id)},
                    {"text": "Deny", "callback_data": self.sign_callback("deny", req.request_id)},
                ]
            ]
        }
        payload = {
            "chat_id": chat_id,
            "text": text,
            "reply_markup": reply_markup,
        }

        try:
            if self._client is not None and self._base_url:
                await self._client.post(f"{self._base_url}/sendMessage", json=payload)
            else:
                token = self._token_loader()
                if not token:
                    return ApprovalResponse(
                        request_id=req.request_id,
                        approved=False,
                        double_confirmed=False,
                        reason="Telegram bot token unavailable.",
                    )
                async with httpx.AsyncClient(timeout=15.0, trust_env=False) as client:
                    await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)

            expires_at = float(getattr(req, "expires_at", 0.0) or 0.0)
            timeout_sec = max(5.0, (expires_at - time.time()) if expires_at > 0.0 else 60.0)
            return await asyncio.wait_for(fut, timeout=timeout_sec)
        except asyncio.TimeoutError:
            return ApprovalResponse(
                request_id=req.request_id,
                approved=False,
                double_confirmed=False,
                reason="Telegram approval timed out.",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("TelegramBridge request_approval error: %s", scrub_secrets_from_string(str(exc)))
            return ApprovalResponse(
                request_id=req.request_id,
                approved=False,
                double_confirmed=False,
                reason="Failed to deliver Telegram approval prompt.",
            )
        finally:
            self._pending_approvals.pop(req.request_id, None)
            self._pending_meta.pop(req.request_id, None)

    async def handle_update(self, update: Dict[str, Any], *, client: Optional[httpx.AsyncClient] = None, base_url: str = "") -> Optional[str]:
        """Processes a single Telegram update (message or callback_query) with fail-closed checks."""
        if "callback_query" in update:
            cb = update["callback_query"]
            resolved = self.resolve_callback_query(cb)
            if client and base_url and isinstance(cb, dict) and cb.get("id"):
                try:
                    await client.post(
                        f"{base_url}/answerCallbackQuery",
                        json={
                            "callback_query_id": cb["id"],
                            "text": "Recorded." if resolved else "Expired or unauthorized.",
                        },
                    )
                except Exception:
                    pass
            return None

        msg = update.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        from_id = (msg.get("from") or {}).get("id")
        text = str(msg.get("text") or "").strip()
        if not text:
            return None
        if not self.is_authorized_sender(chat_id, from_id):
            logger.warning("TelegramBridge dropped unauthorized message (chat=%r, from=%r)", chat_id, from_id)
            return None
        if getattr(self.core_service, "quarantine_mode", False):
            reply = "CAELUS Core Quarantine Mode is active; remote Telegram turns are blocked."
            if client and base_url:
                await client.post(f"{base_url}/sendMessage", json={"chat_id": chat_id, "text": reply})
            return reply

        session_id = f"telegram:{chat_id}"
        reply_parts: list[str] = []
        error_msg: Optional[str] = None
        cancelled_msg: Optional[str] = None
        async for evt in self.core_service.dispatch_turn(
            prompt=text,
            session_id=session_id,
            role_id="companion",
        ):
            evt_type = type(evt).__name__
            if evt_type == "TurnReset":
                reply_parts.clear()
                continue
            chunk = getattr(evt, "text", None) or getattr(evt, "delta", None) or ""
            if chunk:
                reply_parts.append(str(chunk))
            elif getattr(evt, "final_text", None):
                reply_parts = [str(evt.final_text)]
            elif evt_type == "TurnError" or hasattr(evt, "error"):
                err_txt = str(getattr(evt, "error", "") or "Unknown error").strip()
                error_msg = f"Error: {err_txt}"
            elif evt_type == "TurnCancelled" or (hasattr(evt, "reason") and not chunk and not getattr(evt, "final_text", None)):
                reason_txt = str(getattr(evt, "reason", "") or "cancelled").strip()
                cancelled_msg = f"Cancelled: {reason_txt}"

        raw_reply = "".join(reply_parts).strip()
        if not raw_reply:
            if error_msg:
                raw_reply = error_msg
            elif cancelled_msg:
                raw_reply = cancelled_msg
            else:
                raw_reply = "(Done)"
        reply = scrub_secrets_from_string(raw_reply)[:3800]
        if client and base_url:
            await client.post(f"{base_url}/sendMessage", json={"chat_id": chat_id, "text": reply})
        return reply

    async def _poll_loop(self, token: str) -> None:
        base_url = f"https://api.telegram.org/bot{token}"
        async with httpx.AsyncClient(timeout=35.0, trust_env=False) as client:
            self._client = client
            self._base_url = base_url
            try:
                while self._running:
                    try:
                        resp = await client.get(
                            f"{base_url}/getUpdates",
                            params={"offset": self._offset, "timeout": 25},
                        )
                        if resp.status_code != 200:
                            logger.warning(
                                "TelegramBridge getUpdates returned HTTP %s; backing off.",
                                resp.status_code,
                            )
                            await asyncio.sleep(5.0)
                            continue
                        data = resp.json()
                        for upd in data.get("result") or []:
                            upd_id = int(upd.get("update_id", 0))
                            self._offset = max(self._offset, upd_id + 1)

                            async def _run_update(update: Dict[str, Any]) -> None:
                                try:
                                    if "callback_query" in update:
                                        await self.handle_update(update, client=client, base_url=base_url)
                                    else:
                                        async with self._dispatch_sem:
                                            await self.handle_update(update, client=client, base_url=base_url)
                                except asyncio.CancelledError:
                                    raise
                                except Exception as exc:
                                    logger.debug(
                                        "TelegramBridge update error: %s",
                                        scrub_secrets_from_string(str(exc)),
                                    )

                            task = asyncio.create_task(_run_update(upd))
                            self._dispatch_tasks.add(task)
                            task.add_done_callback(self._dispatch_tasks.discard)
                    except asyncio.CancelledError:
                        break
                    except Exception as exc:
                        logger.debug("TelegramBridge poll error: %s", scrub_secrets_from_string(str(exc)))
                        await asyncio.sleep(3.0)
            finally:
                self._client = None
                self._base_url = ""

    def start(self) -> bool:
        if not getattr(self.config, "telegram_enabled", False):
            return False
        if not self.get_allowed_ids():
            logger.warning("TelegramBridge disabled: allowed_chat_ids is empty (fail-closed).")
            return False
        token = self._token_loader()
        if not token:
            logger.warning("TelegramBridge disabled: missing 'telegram_bot' token in OS keyring.")
            return False
        if self._running:
            return True
        self._running = True
        self._task = asyncio.create_task(self._poll_loop(token))
        return True

    async def stop(self) -> None:
        self._running = False
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None
        for task in list(self._dispatch_tasks):
            if not task.done():
                task.cancel()
        for task in list(self._dispatch_tasks):
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
        self._dispatch_tasks.clear()
        for req_id, fut in list(self._pending_approvals.items()):
            if not fut.done():
                fut.set_result(ApprovalResponse(request_id=req_id, approved=False, double_confirmed=False))
        self._pending_approvals.clear()
        self._pending_meta.clear()
