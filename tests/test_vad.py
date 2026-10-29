import numpy as np
import pytest
from shamu.speech.vad import VoiceActivityDetector, VADState


def test_vad_silence_and_speech_detection():
    vad = VoiceActivityDetector(sample_rate=16000, trailing_silence_ms=600)

    # Silent 32ms frame (512 samples)
    silent_chunk = np.zeros(512, dtype=np.int16).tobytes()
    prob, state = vad.process_chunk(silent_chunk)
    assert prob < 0.2
    assert state == VADState.WAITING

    # Loud synthesized speech-like frame (sine wave)
    t = np.linspace(0, 0.032, 512, endpoint=False)
    loud_samples = (np.sin(2 * np.pi * 440 * t) * 15000).astype(np.int16)
    loud_chunk = loud_samples.tobytes()

    prob, state = vad.process_chunk(loud_chunk)
    assert prob > 0.5
    assert state == VADState.SPEAKING


def test_vad_state_trailing_silence_trigger():
    # 600 ms of 32 ms frames is ~19 consecutive silent frames
    vad = VoiceActivityDetector(sample_rate=16000, trailing_silence_ms=600)

    # 1. Trigger speech
    t = np.linspace(0, 0.032, 512, endpoint=False)
    loud_samples = (np.sin(2 * np.pi * 440 * t) * 15000).astype(np.int16).tobytes()
    vad.process_chunk(loud_samples)
    assert vad.state == VADState.SPEAKING

    # 2. Feed consecutive silent frames
    silent_chunk = np.zeros(512, dtype=np.int16).tobytes()
    state = vad.state
    for _ in range(18):
        _, state = vad.process_chunk(silent_chunk)
        assert state == VADState.SPEAKING  # Still within trailing window

    # 19th frame reaches >= 600 ms silence -> FINISHED
    _, state = vad.process_chunk(silent_chunk)
    assert state == VADState.FINISHED
