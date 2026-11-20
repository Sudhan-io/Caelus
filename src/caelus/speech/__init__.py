"""CAELUS Speech and Voice Subsystem (CPU Offloaded)."""

from caelus.speech.audio_capture import PushToTalkCapture
from caelus.speech.vad import VoiceActivityDetector, VADState
from caelus.speech.stt import (
    STTEngine,
    FasterWhisperSTT,
    SherpaParakeetEngine,
    get_stt_engine,
)
from caelus.speech.tts import TextToSpeech
from caelus.speech.sentence_splitter import SentenceSplitter
from caelus.speech.lexicon import DynamicLexicon
from caelus.speech.pipeline import VoicePipeline

__all__ = [
    "PushToTalkCapture",
    "VoiceActivityDetector",
    "VADState",
    "STTEngine",
    "FasterWhisperSTT",
    "SherpaParakeetEngine",
    "get_stt_engine",
    "TextToSpeech",
    "SentenceSplitter",
    "DynamicLexicon",
    "VoicePipeline",
]
