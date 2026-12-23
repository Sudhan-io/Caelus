"""Regression tests for UTF-8 BOM config loading and Ollama 404 fallback to installed model."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from caelus.config import CaelusConfig
from caelus.gateway.ollama_provider import OllamaProvider
from caelus.types import ChatMessage, Role


def test_load_from_file_accepts_utf8_bom(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.json"
    raw = json.dumps({"local_model": "qwen3.5:4b", "gateway_policy": "local_only", "user_name": "Boss"})
    cfg_path.write_bytes(b"\xef\xbb\xbf" + raw.encode("utf-8"))

    loaded = CaelusConfig.load_from_file(cfg_path)
    assert loaded.local_model == "qwen3.5:4b"
    assert loaded.gateway_policy == "local_only"
    assert loaded.user_name == "Boss"
    assert not (tmp_path / "config.json.corrupted").exists()


@pytest.mark.asyncio
async def test_stream_chat_404_auto_falls_back_to_installed_model() -> None:
    provider = OllamaProvider(base_url="http://localhost:11434", model="llama3.2:3b", auto_start=False)
    seen_models: list[str] = []

    class _FakeResp:
        def __init__(self, status_code: int, body: bytes = b"", lines: list[str] | None = None):
            self.status_code = status_code
            self._body = body
            self._lines = lines or []

        async def aread(self) -> bytes:
            return self._body

        async def aiter_lines(self):
            for ln in self._lines:
                yield ln

    @asynccontextmanager
    async def _fake_stream(method, url, **kwargs):
        model = kwargs["json"]["model"]
        seen_models.append(model)
        if model == "llama3.2:3b":
            yield _FakeResp(404, b'{"error":"model \'llama3.2:3b\' not found"}')
        else:
            yield _FakeResp(
                200,
                lines=[
                    json.dumps({"model": model, "message": {"role": "assistant", "content": "Hello!"}, "done": False}),
                    json.dumps({"model": model, "message": {"role": "assistant", "content": ""}, "done": True}),
                ],
            )

    fake_client = MagicMock()
    fake_client.stream = _fake_stream

    with (
        patch.object(provider, "_get_client", return_value=fake_client),
        patch("caelus.gateway.ollama_provider.get_installed_ollama_models", return_value=["qwen3.5:4b"]),
    ):
        chunks = [c async for c in provider.stream_chat([ChatMessage(role=Role.USER, content="hi")])]

    assert seen_models == ["llama3.2:3b", "qwen3.5:4b"]
    assert provider.model == "qwen3.5:4b"
    assert "".join(c.text_delta for c in chunks if c.text_delta) == "Hello!"
