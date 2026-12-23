"""Offline unit tests for TelegramBridge hardening (Pass #13)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from caelus.agent.orchestrator import TokenChunk, TurnReset
from caelus.config import MessagingBridgeConfig
from caelus.core.messaging_bridge import TelegramBridge, load_telegram_bot_token
from caelus.security.approval_manager import ApprovalResponse


def test_load_telegram_bot_token_checks_service_name_then_legacy_caelus():
    def _primary_only(service, key):
        if service == "caelus_assistant" and key == "telegram_bot":
            return "tok-primary"
        return None

    with patch("keyring.get_password", side_effect=_primary_only):
        assert load_telegram_bot_token() == "tok-primary"

    def _legacy_only(service, key):
        if service == "caelus" and key == "telegram_bot":
            return "tok-legacy"
        return None

    with patch("keyring.get_password", side_effect=_legacy_only):
        assert load_telegram_bot_token() == "tok-legacy"


@pytest.mark.asyncio
async def test_handle_update_clears_partial_text_on_turn_reset():
    class FakeService:
        quarantine_mode = False

        async def dispatch_turn(self, prompt: str, session_id: str, role_id: str = "companion"):
            yield TokenChunk(text="partial ")
            yield TurnReset()
            yield TokenChunk(text="final answer")

    bridge = TelegramBridge(
        FakeService(),
        MessagingBridgeConfig(telegram_enabled=True, allowed_chat_ids=[42]),
        token_loader=lambda: "123:abc",
    )
    reply = await bridge.handle_update(
        {"message": {"chat": {"id": 42}, "from": {"id": 42}, "text": "hello"}}
    )
    assert reply == "final answer"


@pytest.mark.asyncio
async def test_handle_update_answers_callback_query():
    bridge = TelegramBridge(
        MagicMock(quarantine_mode=False),
        MessagingBridgeConfig(telegram_enabled=True, allowed_chat_ids=[77]),
        token_loader=lambda: "123:abc",
    )
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[ApprovalResponse] = loop.create_future()
    bridge._pending_approvals["req-9"] = fut
    bridge._pending_meta["req-9"] = {"requires_double_confirmation": False}
    signed = bridge.sign_callback("approve", "req-9")

    mock_client = MagicMock()
    mock_client.post = AsyncMock()

    await bridge.handle_update(
        {
            "callback_query": {
                "id": "cbq-1",
                "from": {"id": 77},
                "message": {"chat": {"id": 77}},
                "data": signed,
            }
        },
        client=mock_client,
        base_url="https://api.telegram.org/botTEST",
    )

    assert fut.done()
    assert (await fut).approved is True
    mock_client.post.assert_awaited_once()
    call_url = mock_client.post.await_args.args[0]
    call_json = mock_client.post.await_args.kwargs["json"]
    assert call_url.endswith("/answerCallbackQuery")
    assert call_json["callback_query_id"] == "cbq-1"


@pytest.mark.asyncio
async def test_poll_loop_backs_off_on_http_error_status():
    bridge = TelegramBridge(
        MagicMock(quarantine_mode=False),
        MessagingBridgeConfig(telegram_enabled=True, allowed_chat_ids=[55]),
        token_loader=lambda: "123:abc",
    )
    bridge._running = True
    seen_trust_env = []
    seen_sleeps = []

    class FakeResp:
        status_code = 401

        def json(self):
            return {}

    class FakeAsyncClient:
        def __init__(self, *args, trust_env=True, **kwargs):
            seen_trust_env.append(trust_env)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, *args, **kwargs):
            return FakeResp()

    async def fake_sleep(secs: float):
        seen_sleeps.append(secs)
        bridge._running = False

    with (
        patch("caelus.core.messaging_bridge.httpx.AsyncClient", FakeAsyncClient),
        patch("caelus.core.messaging_bridge.asyncio.sleep", side_effect=fake_sleep),
    ):
        await bridge._poll_loop("123:abc")

    assert seen_trust_env == [False]
    assert seen_sleeps == [5.0]
