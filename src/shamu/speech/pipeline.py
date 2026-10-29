"""Unified Voice Pipeline coordinating Push-to-Talk, VAD, STT, and streaming TTS."""

import asyncio
from typing import AsyncIterator, List, Optional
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
    ):
        self.stt = stt or FasterWhisperSTT()
        self.tts = tts or TextToSpeech()
        self.gateway = gateway or ModelGateway()
        self.capture = capture or PushToTalkCapture()
        self.vad = vad or VoiceActivityDetector()

    async def listen_and_transcribe(self, timeout_sec: float = 10.0) -> str:
        """Captures Push-to-Talk utterance with automatic VAD silence detection."""
        self.vad.reset()
        audio_data = await self.capture.record_utterance(timeout_sec=timeout_sec)
        if not audio_data:
            return ""
        return await self.stt.transcribe(audio_data)

    async def run_voice_turn(
        self,
        prompt: Optional[str] = None,
        history: Optional[List[ChatMessage]] = None,
    ) -> AsyncIterator[str]:
        """Runs a complete conversational voice turn.
        
        Streams text tokens back to the caller while concurrently synthesizing
        sentences to the TTS audio output.
        """
        user_text = prompt
        if not user_text:
            user_text = await self.listen_and_transcribe()

        if not user_text or not user_text.strip():
            return

        conv_history = history if history is not None else []
        conv_history.append(ChatMessage(role=Role.USER, content=user_text))

        splitter = SentenceSplitter()
        full_reply_buffer = []

        async for chunk in self.gateway.stream_chat(conv_history):
            if chunk.text_delta:
                yield chunk.text_delta
                full_reply_buffer.append(chunk.text_delta)

                # Check if a sentence completed
                sentences = splitter.feed(chunk.text_delta)
                for sentence in sentences:
                    # Stream sentence to TTS
                    async for _ in self.tts.synthesize_stream(sentence):
                        pass

        # Flush any remaining text at end of stream
        flushed = splitter.flush()
        for sentence in flushed:
            async for _ in self.tts.synthesize_stream(sentence):
                pass

        final_reply = "".join(full_reply_buffer)
        if final_reply:
            conv_history.append(ChatMessage(role=Role.ASSISTANT, content=final_reply))

    async def interrupt(self) -> None:
        """Barge-In: Immediately halts active speech output."""
        await self.tts.stop()
        self.capture.cancel()
