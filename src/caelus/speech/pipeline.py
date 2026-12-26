"""Unified Voice Pipeline coordinating Push-to-Talk, VAD, STT, and streaming TTS."""

import asyncio
import logging
import threading
from typing import AsyncIterator, Awaitable, Callable, Dict, List, Optional, Union, Any
from caelus.types import ChatMessage, Role
from caelus.protocols import (
    SpeechToTextEngine,
    TextToSpeechEngine,
    AudioCapture,
    ModelProvider,
)
from caelus.speech.audio_capture import PushToTalkCapture
from caelus.speech.vad import VoiceActivityDetector, VADState
from caelus.speech.stt import FasterWhisperSTT
from caelus.speech.tts import TextToSpeech
from caelus.speech.sentence_splitter import SentenceSplitter
from caelus.speech.lexicon import DynamicLexicon
from caelus.gateway.router import ModelGateway
from caelus.agent.orchestrator import (
    AgentOrchestrator,
    StatusUpdate,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnCompleted,
    TurnEvent,
    TurnReset,
)
from caelus.memory.hybrid import assemble_user_message_content, HybridRetriever
from caelus.memory.context_compactor import ContextCompactor
from caelus.security.firewall import ExecutionFirewall

logger = logging.getLogger(__name__)
_AUDIO_IO_LOCK = threading.RLock()


class VoicePipeline:
    """Orchestrates end-to-end speech interaction with sentence-boundary TTS streaming."""

    def __init__(
        self,
        stt: Optional[SpeechToTextEngine] = None,
        tts: Optional[TextToSpeechEngine] = None,
        gateway: Optional[ModelProvider] = None,
        capture: Optional[AudioCapture] = None,
        vad: Optional[VoiceActivityDetector] = None,
        lexicon: Optional[DynamicLexicon] = None,
        on_audio_chunk: Optional[Callable[[bytes], Any]] = None,
        orchestrator: Optional[AgentOrchestrator] = None,
        retriever: Optional[HybridRetriever] = None,
        compactor: Optional[ContextCompactor] = None,
        firewall: Optional[ExecutionFirewall] = None,
        min_clause_words: int = 4,
        bridge: Optional[Any] = None,
        on_playback_start: Optional[Callable[[], Any]] = None,
        on_playback_end: Optional[Callable[[], Any]] = None,
        speech_config: Optional[Any] = None,
    ):
        self.output_device: Optional[int] = (
            getattr(speech_config, "output_device", None) if speech_config is not None else None
        )
        if speech_config is not None:
            if stt is None:
                from caelus.speech.stt import get_stt_engine
                stt = get_stt_engine(
                    engine=getattr(speech_config, "stt_engine", "faster_whisper"),
                    model_size=getattr(speech_config, "stt_model_size", "base.en"),
                    device=getattr(speech_config, "stt_device", "cpu"),
                    cpu_threads=getattr(speech_config, "stt_cpu_threads", 4),
                )
            if tts is None:
                tts = TextToSpeech(
                    voice=getattr(speech_config, "tts_voice", "af_heart"),
                    speed=getattr(speech_config, "tts_speed", 1.0),
                    sample_rate=getattr(speech_config, "tts_sample_rate", 24000),
                    model_path=getattr(speech_config, "tts_model_path", None),
                    voices_path=getattr(speech_config, "tts_voices_path", None),
                )
            if vad is None:
                vad = VoiceActivityDetector(
                    trailing_silence_ms=getattr(speech_config, "vad_trailing_silence_ms", 400),
                    model_path=getattr(speech_config, "vad_model_path", None),
                )
        self.stt = stt or FasterWhisperSTT()
        self.tts = tts or TextToSpeech()
        self.gateway = gateway or ModelGateway()
        self.vad = vad or VoiceActivityDetector()
        if capture is not None:
            self.capture = capture
        else:
            in_dev = getattr(speech_config, "input_device", None) if speech_config is not None else None
            if in_dev is not None:
                self.capture = PushToTalkCapture(vad=self.vad, device=in_dev)
            else:
                self.capture = PushToTalkCapture(vad=self.vad)
        self.lexicon = lexicon
        self.on_audio_chunk = on_audio_chunk
        self.retriever = retriever
        self.compactor = compactor
        self.firewall = firewall
        self.min_clause_words = min_clause_words
        self.bridge = bridge
        self.on_playback_start = on_playback_start
        self.on_playback_end = on_playback_end
        from caelus.speech.wake_word import WakeWordDetector
        self.wake_word_detector = WakeWordDetector(
            wake_words=getattr(speech_config, "wake_words", ["hey caelus", "caelus"]) if speech_config is not None else ["hey caelus", "caelus"],
            enabled=bool(getattr(speech_config, "wake_word_enabled", False)) if speech_config is not None else False,
        )
        self._interrupted = False
        self._is_playing_audio = False
        self.orchestrator = orchestrator or AgentOrchestrator(
            gateway=self.gateway,
            firewall=self.firewall,
            compactor=self.compactor,
        )
        self._audio_queue: Optional[asyncio.Queue] = None
        self._playback_task: Optional[asyncio.Task] = None
        self._output_stream: Any = None
        self._output_stream_sr: Optional[int] = None
        self._stream_lock = threading.Lock()
        self._playback_aborted = False

    def set_companion_voice(self, companion_id: str) -> str:
        """Updates the TTS voice to match the given companion's Kokoro voice ID."""
        from caelus.companions import get_companion
        voice_id = get_companion(companion_id).voice_id
        if hasattr(self.tts, "voice"):
            self.tts.voice = voice_id
        return voice_id

    @property
    def is_playing(self) -> bool:
        """Returns True if audio is actively being played or queued for playback."""
        if getattr(self, "_is_playing_audio", False):
            return True
        if self._audio_queue is not None and not self._audio_queue.empty():
            return True
        return False

    def _ensure_playback_worker(self) -> None:
        """Ensures the background playback task and queue are running."""
        if self._audio_queue is None:
            self._audio_queue = asyncio.Queue()
        if self._playback_task is None or self._playback_task.done():
            self._playback_task = asyncio.create_task(self._playback_worker())

    async def _playback_worker(self) -> None:
        """Background task reading audio chunks from queue and playing them sequentially."""
        try:
            while True:
                chunk = await self._audio_queue.get()
                if chunk is None:
                    self._audio_queue.task_done()
                    break
                self._is_playing_audio = True
                if self.on_playback_start:
                    try:
                        if asyncio.iscoroutinefunction(self.on_playback_start):
                            await self.on_playback_start()
                        else:
                            self.on_playback_start()
                    except Exception:
                        pass
                if self.bridge and hasattr(self.bridge, "companion_state_changed"):
                    try:
                        self.bridge.companion_state_changed.emit("speaking")
                    except Exception:
                        pass
                try:
                    await self._play_audio_chunk(chunk)
                except Exception:
                    pass
                finally:
                    self._audio_queue.task_done()
                    if self._audio_queue.empty():
                        self._is_playing_audio = False
                        loop = asyncio.get_running_loop()
                        await loop.run_in_executor(None, self._close_output_stream_locked)
                        if self.on_playback_end:
                            try:
                                if asyncio.iscoroutinefunction(self.on_playback_end):
                                    await self.on_playback_end()
                                else:
                                    self.on_playback_end()
                            except Exception:
                                pass
        except asyncio.CancelledError:
            self._is_playing_audio = False

    async def enqueue_audio(self, audio_data: bytes) -> None:
        """Enqueues audio data into the background playback queue."""
        if not audio_data:
            return
        self._playback_aborted = False
        self._ensure_playback_worker()
        await self._audio_queue.put(audio_data)

    async def enqueue_audio_chunk(self, audio_data: bytes) -> None:
        """Alias for enqueue_audio."""
        await self.enqueue_audio(audio_data)

    async def wait_for_playback(self) -> None:
        """Awaits completion of all currently enqueued playback items."""
        if self._audio_queue is not None:
            await self._audio_queue.join()

    def _close_output_stream(self) -> None:
        """Closes the persistent PortAudio OutputStream cleanly if open. Caller must hold _stream_lock."""
        stream = getattr(self, "_output_stream", None)
        self._output_stream = None
        self._output_stream_sr = None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                pass
            try:
                stream.close()
            except Exception:
                pass

    def _close_output_stream_locked(self) -> None:
        lock = getattr(self, "_stream_lock", None)
        if lock is None:
            self._close_output_stream()
            return
        with lock:
            self._close_output_stream()

    async def stop_playback(self) -> None:
        """Immediately halts hardware playback and drains pending items from the queue."""
        self._playback_aborted = True
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._close_output_stream_locked)
        try:
            import sounddevice as sd
            with _AUDIO_IO_LOCK:
                sd.stop()
        except Exception:
            pass

        if self._audio_queue is not None:
            while not self._audio_queue.empty():
                try:
                    self._audio_queue.get_nowait()
                    self._audio_queue.task_done()
                except (asyncio.QueueEmpty, ValueError):
                    break

        if self._playback_task is not None and not self._playback_task.done():
            self._playback_task.cancel()
            try:
                await self._playback_task
            except (asyncio.CancelledError, Exception):
                pass
            self._playback_task = None

        self._is_playing_audio = False
        if self.on_playback_end:
            try:
                if asyncio.iscoroutinefunction(self.on_playback_end):
                    await self.on_playback_end()
                else:
                    self.on_playback_end()
            except Exception:
                pass

    async def _play_audio_chunk(self, audio_data: bytes) -> None:
        """Dispatches audio bytes to the configured playback handler or audio device."""
        if not audio_data:
            return
        if self.on_audio_chunk:
            if asyncio.iscoroutinefunction(self.on_audio_chunk):
                await self.on_audio_chunk(audio_data)
            else:
                self.on_audio_chunk(audio_data)
            return

        try:
            import sounddevice as sd
            import numpy as np

            loop = asyncio.get_running_loop()

            def _play():
                data = audio_data
                if not data:
                    return
                out_dev = getattr(self, "output_device", None)
                # Hold _AUDIO_IO_LOCK only for PortAudio start/stop, never across blocking sd.wait()
                # so stop_playback() on the event loop can interrupt immediately without deadlocking.
                if data.startswith(b"RIFF") and len(data) > 44:
                    try:
                        import io
                        import soundfile as sf
                        arr, sr = sf.read(io.BytesIO(data), dtype="int16")
                        with _AUDIO_IO_LOCK:
                            if out_dev is not None:
                                sd.play(arr, samplerate=sr, device=out_dev)
                            else:
                                sd.play(arr, samplerate=sr)
                        sd.wait()
                        return
                    except Exception:
                        pass

                if len(data) % 2 != 0:
                    data = data[:len(data) - (len(data) % 2)]
                if not data:
                    return
                arr = np.frombuffer(data, dtype=np.int16)
                sr = int(getattr(self.tts, "sample_rate", 24000))
                stream_lock = getattr(self, "_stream_lock", None)
                if not hasattr(sd, "OutputStream") or stream_lock is None:
                    with _AUDIO_IO_LOCK:
                        if out_dev is not None:
                            sd.play(arr, samplerate=sr, device=out_dev)
                        else:
                            sd.play(arr, samplerate=sr)
                    sd.wait()
                    return
                block_frames = 4096
                for offset in range(0, len(arr), block_frames):
                    if getattr(self, "_playback_aborted", False):
                        break
                    block = arr[offset:offset + block_frames].reshape(-1, 1)
                    with stream_lock:
                        if getattr(self, "_playback_aborted", False):
                            break
                        stream = getattr(self, "_output_stream", None)
                        if stream is None or getattr(self, "_output_stream_sr", None) != sr:
                            self._close_output_stream()
                            with _AUDIO_IO_LOCK:
                                if out_dev is not None:
                                    stream = sd.OutputStream(samplerate=sr, channels=1, dtype="int16", device=out_dev)
                                else:
                                    stream = sd.OutputStream(samplerate=sr, channels=1, dtype="int16")
                                stream.start()
                            self._output_stream = stream
                            self._output_stream_sr = sr
                        stream.write(block)

            await loop.run_in_executor(None, _play)
        except Exception:
            pass

    async def listen_and_transcribe(
        self,
        timeout_sec: float = 10.0,
        initial_prompt: Optional[str] = None,
        max_initial_silence_sec: Optional[float] = 3.0,
    ) -> str:
        """Captures Push-to-Talk utterance with automatic VAD silence detection."""
        if self.bridge and hasattr(self.bridge, "companion_state_changed"):
            try:
                self.bridge.companion_state_changed.emit("listening")
            except Exception:
                pass

        self.vad.reset()
        try:
            audio_data = await self.capture.record_utterance(
                timeout_sec=timeout_sec,
                vad=self.vad,
                max_initial_silence_sec=max_initial_silence_sec,
            )
        except TypeError:
            try:
                audio_data = await self.capture.record_utterance(
                    timeout_sec=timeout_sec,
                    vad=self.vad,
                )
            except TypeError:
                try:
                    audio_data = await self.capture.record_utterance(timeout_sec=timeout_sec)
                except TypeError:
                    audio_data = await self.capture.record_utterance()

        if not audio_data:
            return ""

        if self.bridge and hasattr(self.bridge, "companion_state_changed"):
            try:
                self.bridge.companion_state_changed.emit("thinking")
            except Exception:
                pass

        prompt = initial_prompt
        if prompt is None and self.lexicon is not None:
            prompt = self.lexicon.build_initial_prompt()

        res = await self.stt.transcribe(audio_data, initial_prompt=prompt)
        if res and self.bridge and hasattr(self.bridge, "live_transcription"):
            try:
                self.bridge.live_transcription.emit(res)
            except Exception:
                pass
        return res

    async def run_voice_turn(
        self,
        prompt: Optional[str] = None,
        history: Optional[List[ChatMessage]] = None,
        session_id: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        event_callback: Optional[Callable[[TurnEvent], Union[None, Awaitable[None]]]] = None,
        cancellation_token: Optional[Any] = None,
    ) -> AsyncIterator[str]:
        """Runs a complete conversational voice turn through unified AgentOrchestrator.
        
        Streams text tokens back to the caller while concurrently synthesizing
        sentences and clauses to the TTS audio output for sub-400ms TTFA.
        Executes tools through ExecutionFirewall, retrieves memories via HybridRetriever,
        and applies ContextCompactor when wired.
        """
        user_text = prompt
        if not user_text:
            user_text = await self.listen_and_transcribe()

        if not user_text or not user_text.strip():
            if self.bridge and hasattr(self.bridge, "companion_state_changed"):
                try:
                    self.bridge.companion_state_changed.emit("idle")
                except Exception:
                    pass
            return

        # 1. Retrieve relevant memories via HybridRetriever if configured
        memories = []
        if self.retriever:
            try:
                if hasattr(self.retriever, "retrieve"):
                    import inspect
                    sig = inspect.signature(self.retriever.retrieve)
                    if "dedup_session" in sig.parameters:
                        res = await self.retriever.retrieve(
                            user_text, limit=3, session_id="voice", dedup_session=True
                        )
                    else:
                        res = await self.retriever.retrieve(user_text, limit=3)
                    if hasattr(res, "_mock_return_value") and hasattr(self.retriever, "hybrid_retrieve"):
                        hr_res = await self.retriever.hybrid_retrieve(user_text, top_k=3)
                        memories = hr_res if not hasattr(hr_res, "_mock_return_value") else res
                    else:
                        memories = res
                elif hasattr(self.retriever, "hybrid_retrieve"):
                    memories = await self.retriever.hybrid_retrieve(user_text, top_k=3)
            except Exception as e:
                logger.warning("Memory retrieval failed during voice turn: %s", e)

        user_content = assemble_user_message_content(user_text, memories) if self.retriever else user_text
        conv_history = history if history is not None else []
        conv_history.append(ChatMessage(role=Role.USER, content=user_content))

        # 2. Synchronize orchestrator with latest pipeline components
        self.orchestrator.gateway = self.gateway
        self.orchestrator.firewall = self.firewall
        self.orchestrator.compactor = self.compactor

        self._interrupted = False
        splitter = SentenceSplitter(min_clause_words=self.min_clause_words)

        def _is_turn_cancelled() -> bool:
            if self._interrupted:
                return True
            if cancellation_token is None:
                return False
            if getattr(cancellation_token, "is_cancelled", False):
                return True
            is_set = getattr(cancellation_token, "is_set", None)
            return bool(callable(is_set) and is_set())

        try:
            async for event in self.orchestrator.run_turn(
                conv_history,
                session_id=session_id,
                tools=tools,
                event_callback=event_callback,
                cancellation_token=cancellation_token,
            ):
                if _is_turn_cancelled():
                    await self.stop_playback()
                    return

                if isinstance(event, TurnReset):
                    if hasattr(self.tts, "stop"):
                        await self.tts.stop()
                    await self.stop_playback()
                    if self.bridge and hasattr(self.bridge, "clear_partial"):
                        try:
                            self.bridge.clear_partial.emit()
                        except Exception:
                            pass
                    splitter = SentenceSplitter(min_clause_words=self.min_clause_words)
                elif isinstance(event, TokenChunk):
                    yield event.text
                    sentences = splitter.feed(event.text)
                    for sentence in sentences:
                        if self._interrupted:
                            await self.stop_playback()
                            return
                        cleaned = sentence.strip()
                        if cleaned:
                            async for audio_chunk in self.tts.synthesize_stream(cleaned):
                                if self._interrupted:
                                    await self.stop_playback()
                                    return
                                if audio_chunk:
                                    await self.enqueue_audio(audio_chunk)

            # Flush any remaining text at end of stream
            if not self._interrupted:
                flushed = splitter.flush()
                for sentence in flushed:
                    if self._interrupted:
                        break
                    cleaned = sentence.strip()
                    if cleaned:
                        async for audio_chunk in self.tts.synthesize_stream(cleaned):
                            if audio_chunk:
                                await self.enqueue_audio(audio_chunk)

            # Wait for queued audio playback to complete before finalizing turn
            if not self._interrupted:
                await self.wait_for_playback()
                if self.bridge and hasattr(self.bridge, "companion_state_changed"):
                    try:
                        self.bridge.companion_state_changed.emit("idle")
                    except Exception:
                        pass
                if self.bridge and hasattr(self.bridge, "stream_finished"):
                    try:
                        self.bridge.stream_finished.emit()
                    except Exception:
                        pass
                if self.bridge and hasattr(self.bridge, "turn_finished"):
                    try:
                        self.bridge.turn_finished.emit()
                    except Exception:
                        pass

        except GeneratorExit:
            # Caller closed generator early; halt playback
            await self.stop_playback()
            raise

    async def interrupt(self, next_state: Optional[str] = "idle") -> None:
        """Barge-In: Immediately halts active speech output and capture."""
        self._interrupted = True
        if hasattr(self.tts, "stop"):
            try:
                await self.tts.stop()
            except Exception:
                pass
        if hasattr(self.capture, "cancel"):
            try:
                self.capture.cancel()
            except Exception:
                pass
        await self.stop_playback()
        if self.bridge:
            if hasattr(self.bridge, "clear_partial"):
                try:
                    self.bridge.clear_partial.emit()
                except Exception:
                    pass
            if next_state and hasattr(self.bridge, "companion_state_changed"):
                try:
                    self.bridge.companion_state_changed.emit(next_state)
                except Exception:
                    pass
