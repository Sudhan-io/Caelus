"""End-to-end automated voice pipeline test using a generated 16kHz WAV file."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List

import numpy as np
import pytest

from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig, SpeechConfig
from caelus.core.service import CaelusCoreService
from caelus.security.audit_ledger import AuditLedger
from caelus.speech.stt import FasterWhisperSTT
from caelus.speech.tts import TextToSpeech
from caelus.types import ChatChunk, ChatMessage


class _FakeWavCapture:
    def __init__(self, pcm_16k: bytes) -> None:
        self._pcm = pcm_16k
        self.sample_rate = 16000
        self.device = None
        self.on_level = None

    def start_recording(self) -> None:
        if self.on_level:
            self.on_level(0.35)

    def stop_recording(self) -> bytes:
        return self._pcm


class _TwoSentenceGateway:
    provider_id = "ollama"
    model = "stub"

    async def stream_chat(self, messages: List[ChatMessage], **kwargs: Any) -> AsyncIterator[ChatChunk]:
        yield ChatChunk(text_delta="Two plus two is four. ")
        yield ChatChunk(text_delta="Let me know if you need anything else.")
        yield ChatChunk(is_finished=True, finish_reason="stop")


def _resample_24k_to_16k(pcm_24k: bytes) -> bytes:
    arr = np.frombuffer(pcm_24k, dtype=np.int16).astype(np.float32)
    if arr.size == 0:
        return b""
    new_len = max(1, int(round(arr.size * 16000.0 / 24000.0)))
    x_old = np.linspace(0.0, 1.0, num=arr.size, endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=new_len, endpoint=False)
    res = np.interp(x_new, x_old, arr)
    return np.clip(res, -32768, 32767).astype(np.int16).tobytes()


@pytest.mark.asyncio
async def test_voice_pipeline_end_to_end_with_wav(tmp_path: Path) -> None:
    # 1. Generate a real spoken WAV via Kokoro TTS
    tts = TextToSpeech(voice="af_heart", speed=1.0, sample_rate=24000)
    raw_chunks = [c async for c in tts.synthesize_stream("Hello Caelus, what is two plus two?")]
    pcm_24k = b"".join(raw_chunks)
    assert len(pcm_24k) > 0, "Kokoro TTS must synthesize non-empty PCM for E2E WAV test"

    pcm_16k = _resample_24k_to_16k(pcm_24k)
    wav_path = tmp_path / "utterance_16k.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(pcm_16k)

    with wave.open(str(wav_path), "rb") as wf:
        loaded_pcm = wf.readframes(wf.getnframes())

    ws = tmp_path / "ws"
    dd = tmp_path / "data"
    ws.mkdir()
    dd.mkdir()
    cfg = CaelusConfig(
        workspace_root=ws,
        data_dir=dd,
        gateway_policy="local_only",
        memory=MemoryConfig(db_path=str(dd / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
        speech=SpeechConfig(stt_model_size="base", stt_cpu_threads=4),
    )
    ledger = AuditLedger(
        log_path=tmp_path / "voice_audit.jsonl",
        checkpoint_path=tmp_path / "voice_cp.db",
        master_key=b"V" * 32,
    )
    svc = CaelusCoreService(
        cfg=cfg,
        gateway=_TwoSentenceGateway(),
        audit_ledger=ledger,
        user_sid="voice-e2e",
        enforce_mutex=False,
    )
    await svc.start()
    try:
        events: List[Dict[str, Any]] = []
        orig_emit = svc._emit_event

        def _spy_emit(event_name: str, data: Dict[str, Any]) -> None:
            events.append({"event": event_name, "data": dict(data)})
            orig_emit(event_name, data)

        svc._emit_event = _spy_emit  # type: ignore[method-assign]

        # Pre-load & warm Whisper base so STT timing reflects steady-state PTT release -> transcript
        stt = FasterWhisperSTT(model_size="base", cpu_threads=4)
        stt._get_model()
        await stt.transcribe(b"\x00\x00" * 3200, sample_rate=16000)

        enqueued_audio: List[bytes] = []

        class _StubPipeline:
            def __init__(self) -> None:
                self.capture = _FakeWavCapture(loaded_pcm)
                self.stt = stt
                self.tts = tts

            async def enqueue_audio(self, chunk: bytes) -> None:
                enqueued_audio.append(chunk)

            async def wait_for_playback(self) -> None:
                return None

        svc._voice_pipeline = _StubPipeline()
        svc._ptt_active = False

        await svc._run_ptt_capture(session_id="voice-e2e")

        states = [e["data"].get("state") for e in events if e["event"] == "voice_state"]
        transcripts = [e["data"].get("transcript") for e in events if e["event"] == "voice_transcript"]

        assert "listening" in states
        assert "transcribing" in states
        assert "thinking" in states
        assert "speaking" in states
        assert states[-1] == "idle"
        assert len(transcripts) == 1 and len(transcripts[0]) > 0
        assert len(enqueued_audio) >= 2
        assert svc._last_voice_timings["stt_ms"] < 1500.0
    finally:
        await svc.stop()
