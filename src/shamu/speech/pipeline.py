"""Unified Voice Pipeline coordinating Push-to-Talk, VAD, STT, and streaming TTS."""

import asyncio
from typing import AsyncIterator, Callable, List, Optional, Any
from shamu.types import ChatMessage, Role
from shamu.protocols import (
    SpeechToTextEngine,
    TextToSpeechEngine,
    AudioCapture,
    ModelProvider,
)
from shamu.speech.audio_capture import PushToTalkCapture
from shamu.speech.vad import VoiceActivityDetector, VADState
from shamu.speech.stt import FasterWhisperSTT
from shamu.speech.tts import TextToSpeech
from shamu.speech.sentence_splitter import SentenceSplitter
from shamu.speech.lexicon import DynamicLexicon
from shamu.gateway.router import ModelGateway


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
    ):
        self.stt = stt or FasterWhisperSTT()
        self.tts = tts or TextToSpeech()
        self.gateway = gateway or ModelGateway()
        self.capture = capture or PushToTalkCapture()
        self.vad = vad or VoiceActivityDetector()
        self.lexicon = lexicon
        self.on_audio_chunk = on_audio_chunk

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
                arr = np.frombuffer(audio_data, dtype=np.int16)
                sd.play(arr, samplerate=22050)
                sd.wait()

            await loop.run_in_executor(None, _play)
        except Exception:
            pass

    async def listen_and_transcribe(
        self,
        timeout_sec: float = 10.0,
        initial_prompt: Optional[str] = None,
    ) -> str:
        """Captures Push-to-Talk utterance with automatic VAD silence detection."""
        self.vad.reset()
        try:
            audio_data = await self.capture.record_utterance(timeout_sec=timeout_sec)
        except TypeError:
            # Fallback if capture protocol implementation takes no arguments
            audio_data = await self.capture.record_utterance()

        if not audio_data:
            return ""

        prompt = initial_prompt
        if prompt is None and self.lexicon is not None:
            prompt = self.lexicon.build_initial_prompt()

        return await self.stt.transcribe(audio_data, initial_prompt=prompt)

    async def run_voice_turn(
        self,
        prompt: Optional[str] = None,
        history: Optional[List[ChatMessage]] = None,
    ) -> AsyncIterator[str]:
        """Runs a complete conversational voice turn.
        
        Streams text tokens back to the caller while concurrently synthesizing
        sentences and clauses to the TTS audio output for sub-400ms TTFA.
        """
        user_text = prompt
        if not user_text:
            user_text = await self.listen_and_transcribe()

        if not user_text or not user_text.strip():
            return

        conv_history = history if history is not None else []
        conv_history.append(ChatMessage(role=Role.USER, content=user_text))

        splitter = SentenceSplitter(min_clause_words=4)
        full_reply_buffer = []

        async for chunk in self.gateway.stream_chat(conv_history):
            if chunk.text_delta:
                yield chunk.text_delta
                full_reply_buffer.append(chunk.text_delta)

                # Check if a sentence or clause completed
                sentences = splitter.feed(chunk.text_delta)
                for sentence in sentences:
                    # Stream sentence or clause to TTS and play audio
                    async for audio_chunk in self.tts.synthesize_stream(sentence):
                        if audio_chunk:
                            await self._play_audio_chunk(audio_chunk)

        # Flush any remaining text at end of stream
        flushed = splitter.flush()
        for sentence in flushed:
            async for audio_chunk in self.tts.synthesize_stream(sentence):
                if audio_chunk:
                    await self._play_audio_chunk(audio_chunk)

        final_reply = "".join(full_reply_buffer)
        if final_reply:
            conv_history.append(ChatMessage(role=Role.ASSISTANT, content=final_reply))

    async def interrupt(self) -> None:
        """Barge-In: Immediately halts active speech output."""
        await self.tts.stop()
        self.capture.cancel()
