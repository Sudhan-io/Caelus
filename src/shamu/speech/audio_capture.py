"""Push-to-Talk 16kHz audio capture with thread-safe ring buffers and pre-speech buffering."""

import asyncio
import collections
import logging
import math
import threading
from typing import List, Optional
import numpy as np
from shamu.protocols import AudioCapture, AudioDeviceError

logger = logging.getLogger(__name__)


class PushToTalkCapture(AudioCapture):
    """Captures 16kHz mono PCM audio using sounddevice with Push-to-Talk control and pre-buffering."""

    def __init__(
        self,
        sample_rate: int = 16000,
        block_size: int = 512,
        pre_buffer_ms: int = 200,
        auto_start_stream: bool = True,
    ):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.pre_buffer_ms = pre_buffer_ms
        self.pre_buffer_blocks = max(1, math.ceil((pre_buffer_ms / 1000.0) * sample_rate / block_size))
        self._ring_buffer: collections.deque = collections.deque(maxlen=self.pre_buffer_blocks)
        self._stream = None
        self._recording = False
        self._chunks: List[bytes] = []
        self._lock = threading.Lock()

        if auto_start_stream:
            try:
                self._start_stream()
            except Exception as e:
                logger.debug("Initial background audio stream deferred: %s", e)

    def _start_stream(self) -> None:
        """Starts persistent audio stream for continuous pre-speech buffering."""
        if self._stream is not None:
            return
        try:
            import sounddevice as sd
            self._stream = sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                blocksize=self.block_size,
                callback=self._audio_callback,
            )
            self._stream.start()
        except Exception as e:
            self._stream = None
            raise AudioDeviceError(f"Failed to start audio recording: {e}") from e

    def _audio_callback(self, indata, frames, time_info, status):
        """Low-level sounddevice C callback; buffers audio chunks and maintains pre-buffer."""
        data_bytes = indata.tobytes() if hasattr(indata, "tobytes") else bytes(indata)
        with self._lock:
            if self._recording:
                self._chunks.append(data_bytes)
            else:
                self._ring_buffer.append(data_bytes)

    def start(self) -> None:
        """Opens microphone stream if needed and begins buffering, prepending pre-speech frames."""
        with self._lock:
            if self._recording:
                return
            # Prepend the pre-speech ring buffer so initial consonants are preserved
            self._chunks = list(self._ring_buffer)
            self._recording = True

        if self._stream is None:
            try:
                self._start_stream()
            except Exception:
                with self._lock:
                    self._recording = False
                raise

    def stop(self) -> bytes:
        """Stops recording mode and returns complete audio bytes while keeping stream open for pre-buffering."""
        with self._lock:
            self._recording = False
            result = b"".join(self._chunks)
            self._chunks.clear()
            self._ring_buffer.clear()
        return result

    def cancel(self) -> None:
        """Aborts recording and discards audio buffers without closing stream."""
        with self._lock:
            self._recording = False
            self._chunks.clear()
            self._ring_buffer.clear()

    def close(self) -> None:
        """Stops and closes the persistent microphone stream."""
        with self._lock:
            self._recording = False
            self._chunks.clear()
            self._ring_buffer.clear()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def is_recording(self) -> bool:
        """Returns True if audio capture is active."""
        return self._recording

    async def record_utterance(self, timeout_sec: float = 15.0) -> bytes:
        """High-level async capture; records for a designated window or until stopped."""
        self.start()
        try:
            await asyncio.sleep(timeout_sec)
        except asyncio.CancelledError:
            pass
        return self.stop()
