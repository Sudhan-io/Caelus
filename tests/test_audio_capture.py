import pytest
import numpy as np
from shamu.protocols import AudioDeviceError
from shamu.speech.audio_capture import PushToTalkCapture


class MockInputStream:
    def __init__(self, callback, *args, **kwargs):
        self.callback = callback
        self.active = False

    def start(self):
        self.active = True
        # Simulate incoming 16kHz audio chunk of 512 samples
        data = np.zeros((512, 1), dtype=np.int16)
        self.callback(data, 512, None, None)

    def stop(self):
        self.active = False

    def close(self):
        self.active = False


def test_audio_capture_start_stop(monkeypatch):
    import sounddevice
    monkeypatch.setattr(sounddevice, "InputStream", MockInputStream)

    capture = PushToTalkCapture(sample_rate=16000)
    assert not capture.is_recording()

    capture.start()
    assert capture.is_recording()

    audio_bytes = capture.stop()
    assert not capture.is_recording()
    assert len(audio_bytes) == 1024  # 512 samples * 2 bytes/sample


def test_audio_capture_device_error(monkeypatch):
    import sounddevice

    class FailingStream:
        def __init__(self, *args, **kwargs):
            raise sounddevice.PortAudioError("No default input device available")

    monkeypatch.setattr(sounddevice, "InputStream", FailingStream)

    capture = PushToTalkCapture()
    with pytest.raises(AudioDeviceError) as exc_info:
        capture.start()
    assert "No default input device" in str(exc_info.value)
