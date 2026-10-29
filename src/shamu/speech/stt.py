"""Faster-Whisper Speech-to-Text running on CPU with INT8 quantization."""

import asyncio
from typing import Optional
import numpy as np
from shamu.protocols import SpeechToTextEngine, SpeechProcessingError

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None


class FasterWhisperSTT(SpeechToTextEngine):
    """High-speed local speech transcription offloaded to CPU cores."""

    def __init__(
        self,
        model_size: str = "base.en",
        device: str = "cpu",
        compute_type: str = "int8",
        cpu_threads: int = 4,
    ):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.cpu_threads = cpu_threads
        self._model = None

    def _get_model(self):
        """Lazy-loads WhisperModel into CPU memory."""
        if self._model is None:
            if WhisperModel is None:
                raise SpeechProcessingError(
                    "faster-whisper is not installed. Install via 'pip install faster-whisper'."
                )
            self._model = WhisperModel(
                self.model_size,
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=self.cpu_threads,
            )
        return self._model

    def _sync_transcribe(self, audio_float: np.ndarray) -> str:
        """Runs blocking inference in thread pool."""
        model = self._get_model()
        segments, _ = model.transcribe(
            audio_float,
            beam_size=1,
            language="en",
            vad_filter=True,
        )
        return " ".join(s.text.strip() for s in segments).strip()

    async def transcribe(self, audio_data: bytes, sample_rate: int = 16000) -> str:
        """Transcribes raw 16-bit PCM audio bytes to text asynchronously."""
        if not audio_data or len(audio_data) < 1024:
            return ""

        # Convert 16-bit PCM bytes to float32 in [-1.0, 1.0]
        samples = np.frombuffer(audio_data, dtype=np.int16)
        audio_float = samples.astype(np.float32) / 32768.0

        try:
            return await asyncio.to_thread(self._sync_transcribe, audio_float)
        except Exception as e:
            raise SpeechProcessingError(f"Transcription failed: {e}") from e
