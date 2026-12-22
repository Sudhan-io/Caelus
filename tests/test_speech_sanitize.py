"""Fail-first regression tests for TTS speech text sanitization."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from caelus.speech.tts import TextToSpeech, sanitize_for_speech


def test_sanitize_removes_markdown_emojis_and_internal_tags() -> None:
    raw = (
        "## Heading **Bold** and *italic* with `code()` 😊🚀\n"
        "- First item [user_explicit]\n"
        "- Second item [inferred]\n"
        "1. Third item, right?"
    )
    cleaned = sanitize_for_speech(raw)
    for forbidden in ("##", "**", "*", "`", "😊", "🚀", "[user_explicit]", "[inferred]"):
        assert forbidden not in cleaned, f"Found {forbidden!r} in {cleaned!r}"
    assert "Heading" in cleaned
    assert "Bold" in cleaned
    assert "italic" in cleaned
    assert "code()" in cleaned
    assert "First item" in cleaned
    assert "Second item" in cleaned
    assert "Third item, right?" in cleaned
    assert not cleaned.startswith("-")


def test_sanitize_preserves_words_pauses_and_links() -> None:
    raw = "Check [the docs](https://example.com) — it's **fast**, clean, and ready!"
    cleaned = sanitize_for_speech(raw)
    assert "the docs" in cleaned
    assert "https://example.com" not in cleaned
    assert "fast, clean, and ready!" in cleaned
    assert "**" not in cleaned


def test_sanitize_empty_when_only_symbols_or_emojis() -> None:
    assert sanitize_for_speech("**   ** 😊 [user_explicit]") == ""


@pytest.mark.asyncio
async def test_synthesize_stream_passes_only_sanitized_copy_to_kokoro() -> None:
    seen_texts: list[str] = []

    class _FakeKokoro:
        async def create_stream(self, text: str, voice: str, speed: float):
            seen_texts.append(text)
            import numpy as np

            yield np.zeros(16, dtype=np.float32), 24000

    tts = TextToSpeech(voice="af_heart")
    tts.active_engine = "kokoro"
    tts._get_kokoro = lambda: _FakeKokoro()  # type: ignore[method-assign]

    raw = "Hello **Boss** 😊 [user_explicit]!\n- `done`"
    chunks = [c async for c in tts.synthesize_stream(raw)]
    assert chunks, "Expected audio chunk from fake Kokoro"
    assert len(seen_texts) == 1
    spoken = seen_texts[0]
    assert "**" not in spoken
    assert "`" not in spoken
    assert "😊" not in spoken
    assert "[user_explicit]" not in spoken
    assert "Hello Boss" in spoken
    assert "done" in spoken


@pytest.mark.asyncio
async def test_synthesize_stream_skips_kokoro_when_sanitized_is_empty() -> None:
    called = False

    class _FakeKokoro:
        async def create_stream(self, text: str, voice: str, speed: float):
            nonlocal called
            called = True
            import numpy as np

            yield np.zeros(16, dtype=np.float32), 24000

    tts = TextToSpeech(voice="af_heart")
    tts.active_engine = "kokoro"
    tts._get_kokoro = lambda: _FakeKokoro()  # type: ignore[method-assign]

    chunks = [c async for c in tts.synthesize_stream("😊 [user_explicit] ** **")]
    assert chunks == []
    assert not called
