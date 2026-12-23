"""Offline unit tests for voice pipeline hardening (Pass #9)."""

from __future__ import annotations

import logging
import sys
import threading
import types
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import numpy as np
import pytest

from caelus.protocols import SpeechProcessingError
from caelus.speech.audio_capture import PushToTalkCapture
from caelus.speech.pipeline import VoicePipeline
from caelus.speech.stt import FasterWhisperSTT
from caelus.speech.tts import TextToSpeech


def test_faster_whisper_uses_local_cache_first_without_hub_call(monkeypatch):
    calls = []

    class SpyWhisperModel:
        def __init__(self, model_size, **kwargs):
            calls.append((model_size, dict(kwargs)))

    monkeypatch.setattr("caelus.speech.stt.WhisperModel", SpyWhisperModel)

    stt = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8", cpu_threads=4)
    model = stt._get_model()

    assert model is not None
    assert len(calls) == 1
    assert calls[0][0] == "base"
    assert calls[0][1].get("local_files_only") is True


def test_faster_whisper_strict_local_only_raises_when_uncached(monkeypatch):
    calls = []

    class UncachedWhisperModel:
        def __init__(self, model_size, **kwargs):
            calls.append((model_size, dict(kwargs)))
            raise FileNotFoundError("not cached")

    monkeypatch.setattr("caelus.speech.stt.WhisperModel", UncachedWhisperModel)

    stt = FasterWhisperSTT(model_size="base", local_files_only=True)
    with pytest.raises(SpeechProcessingError, match="local_files_only=True"):
        stt._get_model()

    assert len(calls) == 1
    assert calls[0][1].get("local_files_only") is True


@pytest.mark.asyncio
async def test_faster_whisper_trims_odd_pcm_bytes(monkeypatch):
    received_shapes = []

    def fake_sync_transcribe(audio_float, **kwargs):
        received_shapes.append(audio_float.shape)
        return "trimmed ok"

    stt = FasterWhisperSTT(model_size="base")
    monkeypatch.setattr(stt, "_sync_transcribe", fake_sync_transcribe)

    odd_pcm = b"\x01\x02" * 600 + b"\x03"  # 1201 bytes
    result = await stt.transcribe(odd_pcm)

    assert result == "trimmed ok"
    assert received_shapes == [(600,)]


@pytest.mark.parametrize("method_name", ["stop_recording", "cancel", "close"])
def test_audio_capture_closes_stream_outside_lock(method_name):
    cap = PushToTalkCapture(sample_rate=16000, auto_start_stream=False)
    lock_free_during_stop = []
    lock_free_during_close = []

    def check_lock_from_other_thread(target_list):
        acquired = cap._lock.acquire(blocking=False)
        try:
            target_list.append(acquired)
        finally:
            if acquired:
                cap._lock.release()

    class LockProbeStream:
        def stop(self):
            t = threading.Thread(target=check_lock_from_other_thread, args=(lock_free_during_stop,))
            t.start()
            t.join(timeout=2.0)

        def close(self):
            t = threading.Thread(target=check_lock_from_other_thread, args=(lock_free_during_close,))
            t.start()
            t.join(timeout=2.0)

    cap._stream = LockProbeStream()
    cap._recording = True

    getattr(cap, method_name)()

    assert lock_free_during_stop == [True], f"_lock was held during stream.stop() in {method_name}()"
    assert lock_free_during_close == [True], f"_lock was held during stream.close() in {method_name}()"
    assert cap._stream is None


@pytest.mark.asyncio
async def test_tts_passes_lang_for_non_us_voice_and_silences_phonemizer(monkeypatch, tmp_path: Path):
    model_file = tmp_path / "kokoro.onnx"
    voices_file = tmp_path / "voices.bin"
    model_file.write_bytes(b"mock")
    voices_file.write_bytes(b"mock")

    recorded_calls = []

    class FakeKokoro:
        def __init__(self, m_path, v_path):
            self.m_path = m_path
            self.v_path = v_path

        async def create_stream(self, text, **kwargs):
            recorded_calls.append((text, dict(kwargs)))
            yield np.array([0.1, -0.1], dtype=np.float32), 24000

    fake_mod = types.ModuleType("kokoro_onnx")
    fake_mod.Kokoro = FakeKokoro
    monkeypatch.setitem(sys.modules, "kokoro_onnx", fake_mod)

    phonemizer_logger = logging.getLogger("phonemizer")
    orig_level = phonemizer_logger.level
    phonemizer_logger.setLevel(logging.WARNING)
    try:
        tts_gb = TextToSpeech(
            engine="kokoro",
            model_path=str(model_file),
            voices_path=str(voices_file),
            voice="bf_emma",
            speed=1.0,
        )
        assert tts_gb._get_kokoro() is not None
        assert phonemizer_logger.level == logging.ERROR

        chunks_gb = [c async for c in tts_gb.synthesize_stream("Hello Britain.")]
        assert len(chunks_gb) == 1
        assert recorded_calls[-1] == (
            "Hello Britain.",
            {"voice": "bf_emma", "speed": 1.0, "lang": "en-gb"},
        )
        tts_gb.close()

        tts_us = TextToSpeech(
            engine="kokoro",
            model_path=str(model_file),
            voices_path=str(voices_file),
            voice="af_heart",
            speed=1.0,
        )
        chunks_us = [c async for c in tts_us.synthesize_stream("Hello America.")]
        assert len(chunks_us) == 1
        assert recorded_calls[-1] == (
            "Hello America.",
            {"voice": "af_heart", "speed": 1.0},
        )
        assert "lang" not in recorded_calls[-1][1]
        tts_us.close()
    finally:
        phonemizer_logger.setLevel(orig_level)


def test_voice_pipeline_wires_configured_input_and_output_devices(monkeypatch):
    speech_cfg = SimpleNamespace(
        stt_engine="faster_whisper",
        stt_model_size="base",
        stt_cpu_threads=2,
        tts_voice="af_heart",
        tts_speed=1.0,
        tts_sample_rate=24000,
        tts_model_path=None,
        tts_voices_path=None,
        vad_trailing_silence_ms=400,
        vad_model_path=None,
        input_device=2,
        output_device=5,
        wake_words=["hey caelus"],
        wake_word_enabled=False,
    )

    pipeline = VoicePipeline(
        tts=MagicMock(),
        gateway=MagicMock(),
        vad=MagicMock(),
        speech_config=speech_cfg,
    )

    assert pipeline.capture.device == 2
    assert pipeline.output_device == 5
    pipeline.capture.close()
