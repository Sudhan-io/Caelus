"""Voice Activity Detection state machine with ONNX Silero VAD and energy fallback."""

import math
from enum import Enum
from pathlib import Path
from typing import Optional, Tuple
import numpy as np


class VADState(str, Enum):
    WAITING = "waiting"       # Waiting for initial speech to begin
    SPEAKING = "speaking"     # User is actively speaking
    FINISHED = "finished"     # Trailing silence detected after speech


class VoiceActivityDetector:
    """Detects speech and trailing silence to automatically bound Push-to-Talk utterances."""

    def __init__(
        self,
        sample_rate: int = 16000,
        trailing_silence_ms: int = 600,
        threshold: float = 0.5,
        model_path: Optional[str] = None,
    ):
        self.sample_rate = sample_rate
        self.trailing_silence_ms = trailing_silence_ms
        self.threshold = threshold
        self.state = VADState.WAITING
        self._silent_frames_count = 0
        self._frame_duration_ms = 32  # 512 samples at 16kHz
        self._required_silent_frames = math.ceil(trailing_silence_ms / self._frame_duration_ms)
        self._session = None

        if model_path and Path(model_path).exists():
            try:
                import onnxruntime as ort
                opts = ort.SessionOptions()
                opts.inter_op_num_threads = 1
                opts.intra_op_num_threads = 1
                self._session = ort.InferenceSession(model_path, sess_options=opts)
            except Exception:
                self._session = None

    def reset(self) -> None:
        """Resets detector state to WAITING."""
        self.state = VADState.WAITING
        self._silent_frames_count = 0

    def _calculate_energy_probability(self, samples: np.ndarray) -> float:
        """Fallback energy-based speech probability estimation."""
        if len(samples) == 0:
            return 0.0
        # Compute RMS (Root Mean Square) energy of 16-bit PCM samples
        rms = np.sqrt(np.mean(samples.astype(np.float32) ** 2))
        # RMS above ~350 indicates speech / voice activity in standard 16-bit audio
        if rms < 200:
            return 0.05
        if rms > 1000:
            return 0.95
        return (rms - 200) / 800.0

    def process_chunk(self, audio_bytes: bytes) -> Tuple[float, VADState]:
        """Processes a 32ms audio chunk (512 samples @ 16kHz int16).
        
        Returns:
            Tuple[float, VADState]: (speech_probability, current_vad_state)
        """
        samples = np.frombuffer(audio_bytes, dtype=np.int16)

        prob = 0.0
        if self._session is not None:
            try:
                # Prepare input tensor for Silero ONNX (1, N) float32 in [-1.0, 1.0]
                audio_float = samples.astype(np.float32) / 32768.0
                inputs = {
                    "input": np.expand_dims(audio_float, axis=0),
                    "sr": np.array(self.sample_rate, dtype=np.int64),
                }
                out = self._session.run(None, inputs)
                prob = float(out[0][0][0])
            except Exception:
                prob = self._calculate_energy_probability(samples)
        else:
            prob = self._calculate_energy_probability(samples)

        is_speech = prob >= self.threshold

        if self.state == VADState.WAITING:
            if is_speech:
                self.state = VADState.SPEAKING
                self._silent_frames_count = 0

        elif self.state == VADState.SPEAKING:
            if not is_speech:
                self._silent_frames_count += 1
                if self._silent_frames_count >= self._required_silent_frames:
                    self.state = VADState.FINISHED
            else:
                self._silent_frames_count = 0

        return prob, self.state
