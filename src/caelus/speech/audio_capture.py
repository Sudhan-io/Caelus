"""Push-to-Talk 16kHz audio capture with thread-safe ring buffers and pre-speech buffering."""

import atexit
import asyncio
import collections
import logging
import math
import threading
import weakref
from typing import Any, AsyncIterator, List, Optional
try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]
from caelus.protocols import AudioCapture, AudioDeviceError
from caelus.speech.vad import VoiceActivityDetector, VADState

logger = logging.getLogger(__name__)

# NumPy 2.x hygiene (HYG-P2-01): ensure sounddevice._array uses safe np.reshape instead of deprecated data.shape = -1, channels
try:
    import sounddevice as _sd
    if hasattr(_sd, "_array"):
        def _safe_sd_array(buffer, channels, dtype):
            data = np.frombuffer(buffer, dtype=dtype)
            return data.reshape(-1, channels)
        _sd._array = _safe_sd_array
except Exception:
    pass

_active_captures = weakref.WeakSet()


def _cleanup_all_captures() -> None:
    """Closes all active audio capture streams deterministically upon process exit."""
    for cap in list(_active_captures):
        try:
            cap.close()
        except Exception:
            pass


atexit.register(_cleanup_all_captures)


async def _queue_get_with_timeout(queue: asyncio.Queue, timeout: float) -> Any:
    """Gets next queue item with timeout without swallowing outer task cancellation on Python <3.12."""
    if hasattr(asyncio, "timeout"):
        async with asyncio.timeout(timeout):
            return await queue.get()
    # Python 3.10 fallback: avoid asyncio.wait_for's cancellation-swallowing bug (bpo-42130 / GH-86296).
    get_task = asyncio.create_task(queue.get())
    try:
        done, _ = await asyncio.wait({get_task}, timeout=timeout)
    except BaseException:
        get_task.cancel()
        raise
    if not done:
        get_task.cancel()
        raise asyncio.TimeoutError
    return get_task.result()


class PushToTalkCapture(AudioCapture):
    """Captures 16kHz mono PCM audio using sounddevice with Push-to-Talk control and pre-buffering."""

    def __init__(
        self,
        sample_rate: int = 16000,
        block_size: int = 512,
        pre_buffer_ms: int = 200,
        auto_start_stream: bool = False,
        vad: Optional[VoiceActivityDetector] = None,
        on_level: Optional[Any] = None,
        device: Optional[int] = None,
    ):
        self.sample_rate = sample_rate
        self.block_size = block_size
        self.pre_buffer_ms = pre_buffer_ms
        self.pre_buffer_blocks = max(1, math.ceil((pre_buffer_ms / 1000.0) * sample_rate / block_size))
        self._ring_buffer: collections.deque = collections.deque(maxlen=self.pre_buffer_blocks)
        self._stream = None
        self._recording = False
        self._chunks: List[bytes] = []
        self._lock = threading.RLock()
        self.vad = vad
        self.on_level = on_level
        self.device = device
        self._level_tick = 0
        self._chunk_queue: Optional[asyncio.Queue] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        _active_captures.add(self)

        if auto_start_stream:
            try:
                self._start_stream()
            except Exception as e:
                logger.debug("Initial background audio stream deferred: %s", e)

    def _start_stream(self) -> None:
        """Starts audio input stream for speech capture."""
        if self._stream is not None:
            return
        try:
            import sounddevice as sd
            self._stream = sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                blocksize=self.block_size,
                device=self.device,
                callback=self._audio_callback,
            )
            self._stream.start()
        except Exception as e:
            self._stream = None
            raise AudioDeviceError(f"Failed to start audio recording: {e}") from e

    def _detach_stream_locked(self) -> Optional[Any]:
        """Detaches and returns the active stream handle while holding self._lock."""
        stream = self._stream
        self._stream = None
        return stream

    @staticmethod
    def _close_stream_unlocked(stream: Optional[Any]) -> None:
        """Stops and closes a detached PortAudio stream OUTSIDE self._lock to prevent C-callback deadlock."""
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def _close_stream_locked(self) -> None:
        """Stops and closes the underlying audio input stream while holding self._lock."""
        self._close_stream_unlocked(self._detach_stream_locked())

    def _audio_callback(self, indata, frames, time_info, status):
        """Low-level sounddevice C callback; buffers audio chunks and maintains pre-buffer."""
        data_bytes = indata.tobytes() if hasattr(indata, "tobytes") else bytes(indata)
        with self._lock:
            if self._recording:
                self._chunks.append(data_bytes)
                self._level_tick += 1
                if self.on_level is not None and (self._level_tick % 3 == 0):
                    try:
                        if np is not None:
                            arr = np.frombuffer(data_bytes, dtype=np.int16)
                            rms = float(np.sqrt(np.mean(arr.astype(np.float32) ** 2))) if arr.size else 0.0
                        else:
                            rms = 0.0
                        norm_lvl = min(1.0, rms / 4000.0)
                        self.on_level(norm_lvl)
                    except Exception:
                        pass
                if self._chunk_queue is not None and self._loop is not None:
                    try:
                        if not self._loop.is_closed():
                            try:
                                running = asyncio.get_running_loop()
                            except RuntimeError:
                                running = None
                            if running is self._loop:
                                self._chunk_queue.put_nowait(data_bytes)
                            else:
                                self._loop.call_soon_threadsafe(
                                    self._chunk_queue.put_nowait, data_bytes
                                )
                    except (RuntimeError, asyncio.QueueFull):
                        pass
            else:
                self._ring_buffer.append(data_bytes)

    def start_recording(self) -> None:
        """Opens microphone stream on demand and begins buffering audio for the current utterance."""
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
                    self._recording = False
                    self._chunks.clear()
                    raise

    def start(self) -> None:
        """Alias for start_recording."""
        self.start_recording()

    def stop_recording(self) -> bytes:
        """Stops recording mode, physically closes the microphone stream, purges ring buffer, and returns audio bytes."""
        with self._lock:
            self._recording = False
            q = self._chunk_queue
            loop = self._loop
            self._chunk_queue = None
            self._loop = None
            result = b"".join(self._chunks)
            self._chunks.clear()
            self._ring_buffer.clear()
            stream = self._detach_stream_locked()

        self._close_stream_unlocked(stream)

        if q is not None and loop is not None:
            try:
                if not loop.is_closed():
                    try:
                        running = asyncio.get_running_loop()
                    except RuntimeError:
                        running = None
                    if running is loop:
                        q.put_nowait(None)
                    else:
                        loop.call_soon_threadsafe(q.put_nowait, None)
            except (RuntimeError, asyncio.QueueFull):
                pass

        return result

    def stop(self) -> bytes:
        """Alias for stop_recording."""
        return self.stop_recording()

    def stop_and_flush(self) -> bytes:
        """Stops capture on PTT key-up and returns all buffered PCM audio for transcription."""
        return self.stop_recording()

    def cancel(self) -> None:
        """Aborts recording, closes microphone stream, and purges all audio buffers."""
        with self._lock:
            self._recording = False
            q = self._chunk_queue
            loop = self._loop
            self._chunk_queue = None
            self._loop = None
            self._chunks.clear()
            self._ring_buffer.clear()
            stream = self._detach_stream_locked()

        self._close_stream_unlocked(stream)

        if q is not None and loop is not None:
            try:
                if not loop.is_closed():
                    try:
                        running = asyncio.get_running_loop()
                    except RuntimeError:
                        running = None
                    if running is loop:
                        q.put_nowait(None)
                    else:
                        loop.call_soon_threadsafe(q.put_nowait, None)
            except (RuntimeError, asyncio.QueueFull):
                pass

    def close(self) -> None:
        """Stops and closes the microphone stream, clears buffers, and deregisters capture."""
        with self._lock:
            _active_captures.discard(self)
            self._recording = False
            q = self._chunk_queue
            loop = self._loop
            self._chunk_queue = None
            self._loop = None
            self._chunks.clear()
            self._ring_buffer.clear()
            stream = self._detach_stream_locked()

        self._close_stream_unlocked(stream)

        if q is not None and loop is not None:
            try:
                if not loop.is_closed():
                    try:
                        running = asyncio.get_running_loop()
                    except RuntimeError:
                        running = None
                    if running is loop:
                        q.put_nowait(None)
                    else:
                        loop.call_soon_threadsafe(q.put_nowait, None)
            except (RuntimeError, asyncio.QueueFull):
                pass

    def __enter__(self) -> "PushToTalkCapture":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    async def __aenter__(self) -> "PushToTalkCapture":
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def is_recording(self) -> bool:
        """Returns True if audio capture is active."""
        return self._recording

    async def stream_chunks(self) -> AsyncIterator[bytes]:
        """Streams audio chunks in real-time as an async generator."""
        loop = asyncio.get_running_loop()
        chunk_queue: asyncio.Queue = asyncio.Queue()

        with self._lock:
            self.start()
            for chunk in self._chunks:
                chunk_queue.put_nowait(chunk)
            self._chunk_queue = chunk_queue
            self._loop = loop

        try:
            while self._recording:
                chunk = await chunk_queue.get()
                if chunk is None:
                    break
                yield chunk
        finally:
            with self._lock:
                if self._chunk_queue is chunk_queue:
                    self._chunk_queue = None
                    self._loop = None

    async def record_utterance(
        self,
        timeout_sec: float = 15.0,
        vad: Optional[VoiceActivityDetector] = None,
        max_initial_silence_sec: Optional[float] = 3.0,
    ) -> bytes:
        """Captures utterance until speech ends (trailing silence met) or timeout expires.

        Streams incoming audio chunks to VoiceActivityDetector to detect speech onset
        and trailing silence. Preserves pre-speech frames via ring buffer.
        """
        active_vad = vad or self.vad or VoiceActivityDetector(sample_rate=self.sample_rate)
        active_vad.reset()

        loop = asyncio.get_running_loop()
        chunk_queue: asyncio.Queue = asyncio.Queue()

        with self._lock:
            self.start()
            for chunk in self._chunks:
                chunk_queue.put_nowait(chunk)
            self._chunk_queue = chunk_queue
            self._loop = loop

        start_time = loop.time()
        speech_started = False

        try:
            while True:
                now = loop.time()
                elapsed = now - start_time

                if elapsed >= timeout_sec:
                    logger.debug("record_utterance: upper bound timeout (%.2fs) reached", timeout_sec)
                    break

                if not speech_started and max_initial_silence_sec is not None:
                    if elapsed >= max_initial_silence_sec:
                        logger.debug(
                            "record_utterance: initial silence timeout (%.2fs) reached",
                            max_initial_silence_sec,
                        )
                        break

                remaining = timeout_sec - elapsed
                if not speech_started and max_initial_silence_sec is not None:
                    remaining = min(remaining, max_initial_silence_sec - elapsed)
                remaining = max(0.005, remaining)

                try:
                    chunk = await _queue_get_with_timeout(chunk_queue, remaining)
                except (asyncio.TimeoutError, TimeoutError):
                    break

                if chunk is None:
                    # Cancelled or stopped externally
                    break

                prob, state = active_vad.process_chunk(chunk)
                if state == VADState.SPEAKING:
                    speech_started = True
                elif state == VADState.FINISHED:
                    logger.debug("record_utterance: trailing silence detected, terminating capture")
                    break

            recorded = self.stop()
            if not speech_started and max_initial_silence_sec is not None:
                return b""
            return recorded

        except asyncio.CancelledError:
            self.cancel()
            raise
        except Exception:
            self.cancel()
            raise
        finally:
            with self._lock:
                if self._chunk_queue is chunk_queue:
                    self._chunk_queue = None
                    self._loop = None
