import pytest
import numpy as np
from shamu.speech.stt import FasterWhisperSTT


class MockSegment:
    def __init__(self, text):
        self.text = text


class MockWhisperModel:
    def __init__(self, *args, **kwargs):
        assert kwargs.get("device") == "cpu"
        assert kwargs.get("compute_type") == "int8"

    def transcribe(self, audio_array, **kwargs):
        return [MockSegment(" Hello from Faster Whisper")], None


@pytest.mark.asyncio
async def test_stt_transcription_success(monkeypatch):
    monkeypatch.setattr(
        "shamu.speech.stt.WhisperModel",
        MockWhisperModel
    )

    stt = FasterWhisperSTT(model_size="base.en", device="cpu", compute_type="int8")
    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()

    text = await stt.transcribe(dummy_audio)
    assert text == "Hello from Faster Whisper"


@pytest.mark.asyncio
async def test_stt_empty_audio():
    stt = FasterWhisperSTT()
    text = await stt.transcribe(b"")
    assert text == ""


@pytest.mark.asyncio
async def test_stt_transcription_with_initial_prompt(monkeypatch):
    captured_kwargs = {}

    class CapturingWhisperModel:
        def __init__(self, *args, **kwargs):
            captured_kwargs.update(kwargs)

        def transcribe(self, audio_array, **kwargs):
            captured_kwargs.update(kwargs)
            return [MockSegment(" Hello with S.H.A.M.U.")], None

    monkeypatch.setattr("shamu.speech.stt.WhisperModel", CapturingWhisperModel)

    stt = FasterWhisperSTT(model_size="large-v3-turbo", p_cores=[0, 1, 2, 3])
    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()
    prompt = "Technical conversation discussing PySide6 and S.H.A.M.U."

    text = await stt.transcribe(dummy_audio, initial_prompt=prompt)
    assert text == "Hello with S.H.A.M.U."
    assert captured_kwargs.get("initial_prompt") == prompt


def test_stt_affinity_safe_fallback(monkeypatch):
    stt = FasterWhisperSTT(p_cores=[999, 1000])  # Non-existent cores
    # Should not raise exception
    stt._apply_cpu_affinity()

