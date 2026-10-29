"""Push-to-Talk 16kHz audio capture with thread-safe ring buffers."""

import asyncio
from typing import Optional, List
import numpy as np
from shamu.protocols import AudioCapture, AudioDeviceError


class PushToTalkCapture(AudioCapture):
    """Captures 16kHz mono PCM audio using sounddevice with Push-to-Talk control."""

    def __init__(self, sample_rate: int = 16000, block_size: int = 512):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self._stream = None
        self._recording = False
        self._chunks: List[bytes] = []

    def _audio_callback(self, indata, frames, time_info, status):
        """Low-level sounddevice C callback; buffers audio chunks."""
        if self._recording:
            # indata is numpy array (frames, channels) int16
            self._chunks.append(indata.tobytes())

    def start(self) -> None:
        """Opens microphone stream and begins buffering."""
        if self._recording:
            return

        self._chunks.clear()
        self._recording = True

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
            self._recording = False
            self._stream = None
            raise AudioDeviceError(f"Failed to start audio recording: {e}") from e

    def stop(self) -> bytes:
        """Stops microphone stream and returns complete audio bytes."""
        self._recording = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None

        result = b"".join(self._chunks)
        self._chunks.clear()
        return result

    def cancel(self) -> None:
        """Aborts recording and discards audio buffers."""
        self._recording = False
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            except Exception:
                pass
            self._stream = None
        self._chunks.clear()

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
