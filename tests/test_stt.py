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
