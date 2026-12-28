"""Regression tests for Gemini HTTP 400 API_KEY_INVALID classification."""

import json

import pytest

from caelus.gateway.openai_compatible_provider import (
    ChatMessage,
    OpenAICompatibleProvider,
    ProviderAuthError,
)


class _FakeErrorResponse:
    status_code = 400

    def __init__(self, payload: dict) -> None:
        self.text = json.dumps(payload)
        self.headers = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aread(self) -> bytes:
        return self.text.encode("utf-8")


class _FakeClient:
    def __init__(self, payload: dict) -> None:
        self._payload = payload

    def stream(self, method: str, url: str, headers=None, json=None):
        return _FakeErrorResponse(self._payload)

    async def post(self, url: str, headers=None, json=None):
        return _FakeErrorResponse(self._payload)


@pytest.mark.asyncio
async def test_gemini_http_400_api_key_invalid_raises_provider_auth_error() -> None:
    err_payload = {
        "error": {
            "code": 400,
            "message": "API key not valid. Please pass a valid API key.",
            "status": "INVALID_ARGUMENT",
            "details": [{"reason": "API_KEY_INVALID"}],
        }
    }
    prov = OpenAICompatibleProvider(
        provider_id="gemini",
        api_key="bad-key",
        max_retries=0,
        client=_FakeClient(err_payload),
    )

    with pytest.raises(ProviderAuthError) as stream_exc:
        async for _ in prov.stream_chat(messages=[ChatMessage(role="user", content="hi")]):
            pass
    assert stream_exc.value.status_code == 400

    with pytest.raises(ProviderAuthError) as chat_exc:
        await prov.complete_chat(messages=[ChatMessage(role="user", content="hi")])
    assert chat_exc.value.status_code == 400
