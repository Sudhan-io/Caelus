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


def test_audio_capture_pre_speech_ring_buffer():
    capture = PushToTalkCapture(sample_rate=16000, block_size=512, pre_buffer_ms=200)
    assert capture.pre_buffer_blocks >= 6

    # Feed 10 dummy blocks while idle/not recording
    for i in range(10):
        data = np.full((512, 1), fill_value=i, dtype=np.int16)
        capture._audio_callback(data, 512, None, None)

    # When start() is called, the last pre_buffer_blocks must be prepended
    capture.start()
    assert len(capture._chunks) == capture.pre_buffer_blocks
    first_block = np.frombuffer(capture._chunks[0], dtype=np.int16)
    expected_val = 10 - capture.pre_buffer_blocks
    assert first_block[0] == expected_val

    audio = capture.stop()
    assert len(audio) == capture.pre_buffer_blocks * 512 * 2


def test_audio_capture_thread_safety():
    """SPCH-06: Ensure concurrent callbacks and start/stop calls do not corrupt internal buffers."""
    import threading

    capture = PushToTalkCapture(sample_rate=16000, block_size=256)
    stop_event = threading.Event()

    def feeder():
        dummy_data = np.zeros((256, 1), dtype=np.int16)
        while not stop_event.is_set():
            capture._audio_callback(dummy_data, 256, None, None)

    thread = threading.Thread(target=feeder, daemon=True)
    thread.start()

    for _ in range(50):
        capture.start()
        capture.stop()

    stop_event.set()
    thread.join(timeout=1.0)
    assert not capture.is_recording()


