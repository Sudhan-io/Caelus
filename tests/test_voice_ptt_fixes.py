"""Regression tests for voice PTT audio preservation, non-error silence, and single-send chat sync."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService


class _FakeCapture:
    def __init__(self, pcm: bytes) -> None:
        self._pcm = pcm
        self._chunks: list[bytes] = []
        self.device = None
        self.on_level = None
        self.sample_rate = 16000
        self.stop_and_flush_calls = 0

    def start_recording(self) -> None:
        self._chunks = [self._pcm]

    def stop_recording(self) -> bytes:
        data = b"".join(self._chunks)
        self._chunks.clear()
        return data

    def stop_and_flush(self) -> bytes:
        self.stop_and_flush_calls += 1
        return self.stop_recording()


@pytest.mark.asyncio
async def test_voice_ptt_stop_preserves_recorded_audio_for_stt(tmp_path: Path) -> None:
    """Issue 2: voice_ptt_stop() called capture.stop_and_flush() and discarded PCM before _run_ptt_capture read it."""
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)

    fake_pcm = b"\x01\x02" * 4000
    seen_pcm: list[bytes] = []
    emitted: list[tuple[str, dict]] = []
    svc.register_event_sink(lambda name, data: emitted.append((name, data)))

    class _FakeSTT:
        async def transcribe(self, pcm_bytes: bytes, sample_rate: int = 16000) -> str:
            seen_pcm.append(pcm_bytes)
            return "hello satura" if pcm_bytes else ""

    class _FakeVP:
        def __init__(self) -> None:
            self.capture = _FakeCapture(fake_pcm)
            self.stt = _FakeSTT()
            self._interrupted = False

        async def stop_playback(self) -> None:
            pass

        async def speak(self, text: str) -> None:
            pass

    svc._voice_pipeline = _FakeVP()
    dispatch_calls: list[tuple[str, str]] = []

    async def _fake_dispatch_turn(session_id: str, prompt: str):
        dispatch_calls.append((session_id, prompt))
        yield SimpleNamespace(text="Hello back!")

    with (
        patch.object(svc, "dispatch_turn", side_effect=_fake_dispatch_turn),
        patch("caelus.speech.voice_commands.VoiceCommandRouter.try_execute", return_value=None),
    ):
        await svc.voice_ptt_start(session_id="voice-ptt")
        await asyncio.sleep(0.05)  # allow _run_ptt_capture to call start_recording()
        await svc.voice_ptt_stop()

    assert seen_pcm == [fake_pcm], f"STT received discarded/empty audio: {[len(x) for x in seen_pcm]}"
    assert dispatch_calls == [("voice-ptt:satura", "hello satura")]

    transcripts = [d for n, d in emitted if n == "voice_transcript"]
    assert len(transcripts) == 1
    assert transcripts[0].get("transcript") == "hello satura"
    assert transcripts[0].get("auto_sent") is True

    replies = [d for n, d in emitted if n == "voice_reply"]
    assert len(replies) == 1
    assert replies[0].get("session_id") == "voice-ptt"
    assert replies[0].get("transcript") == "hello satura"
    assert replies[0].get("reply") == "Hello back!"


@pytest.mark.asyncio
async def test_voice_ptt_silence_emits_idle_not_error(tmp_path: Path) -> None:
    """Issue 2: empty transcript / silence should return orb to idle instead of flashing red error."""
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    emitted: list[tuple[str, dict]] = []
    svc.register_event_sink(lambda name, data: emitted.append((name, data)))

    class _SilentSTT:
        async def transcribe(self, pcm_bytes: bytes, sample_rate: int = 16000) -> str:
            return ""

    class _SilentVP:
        def __init__(self) -> None:
            self.capture = _FakeCapture(b"\x00\x00" * 1000)
            self.stt = _SilentSTT()
            self._interrupted = False

        async def stop_playback(self) -> None:
            pass

    svc._voice_pipeline = _SilentVP()
    await svc.voice_ptt_start(session_id="voice-ptt")
    await asyncio.sleep(0.05)
    await svc.voice_ptt_stop()

    error_states = [d for n, d in emitted if n == "voice_state" and d.get("state") == "error"]
    assert not error_states, f"Silence should not emit error state, got: {error_states}"
    assert emitted[-1] == ("voice_state", {"state": "idle", "session_id": "voice-ptt"}) or any(
        n == "voice_state" and d.get("state") == "idle" for n, d in emitted
    )
