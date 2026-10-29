import pytest
from shamu.speech.sentence_splitter import SentenceSplitter
from shamu.speech.tts import TextToSpeech


def test_sentence_splitter_basic():
    splitter = SentenceSplitter()
    sentences = splitter.feed("Hello world. How are you?")
    assert len(sentences) == 2
    assert sentences[0] == "Hello world."
    assert sentences[1] == "How are you?"

    # Remaining text without punctuation
    sentences2 = splitter.feed(" This is ongoing")
    assert len(sentences2) == 0

    # Flush remaining
    flushed = splitter.flush()
    assert len(flushed) == 1
    assert flushed[0] == "This is ongoing"


def test_sentence_splitter_abbreviations():
    splitter = SentenceSplitter()
    # "Dr. Smith arrived. He is ready."
    sentences = splitter.feed("Dr. Smith arrived. He is ready.")
    assert len(sentences) == 2
    assert sentences[0] == "Dr. Smith arrived."
    assert sentences[1] == "He is ready."


@pytest.mark.asyncio
async def test_tts_synthesize_stream(monkeypatch):
    class MockPiperProcess:
        def __init__(self):
            self.returncode = 0
        async def communicate(self, input):
            return b"WAV_AUDIO_DATA", b""

    tts = TextToSpeech(piper_binary_path="mock_piper.exe")

    async def mock_subprocess(*args, **kwargs):
        return MockPiperProcess()

    import asyncio
    monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_subprocess)

    chunks = []
    async for chunk in tts.synthesize_stream("Hello world."):
        chunks.append(chunk)

    assert len(chunks) == 1
    assert chunks[0] == b"WAV_AUDIO_DATA"
