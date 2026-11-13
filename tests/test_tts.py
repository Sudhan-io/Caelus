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


@pytest.mark.asyncio
async def test_windows_sapi_safety_and_no_shell_injection(monkeypatch):
    """SEC-08 & NEW-SEC-02: Verify SAPI5 uses stdin piping, no injection in args, and scrubs env."""
    import asyncio

    captured_cmd = None
    captured_stdin = None
    captured_env = None

    class MockSapiProcess:
        def __init__(self, *args, **kwargs):
            nonlocal captured_cmd, captured_env
            captured_cmd = args
            captured_env = kwargs.get("env")
            self.returncode = 0

        async def communicate(self, input=None):
            nonlocal captured_stdin
            captured_stdin = input
            return b"", b""

        def terminate(self):
            pass

        async def wait(self):
            return 0

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-secret-token-12345")
    monkeypatch.setenv("SHAMU_SECRET", "super-secret-password")

    async def mock_exec(*args, **kwargs):
        return MockSapiProcess(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_exec)

    tts = TextToSpeech(piper_binary_path="nonexistent_piper.exe")
    malicious_text = "Testing speech injection $(calc.exe) ' ` ; Start-Process notepad.exe"

    await tts._speak_windows_sapi(malicious_text)

    # 1. Verify text was passed via stdin, not injected into cmdline args
    assert captured_stdin == malicious_text.encode("utf-8")
    for arg in captured_cmd:
        assert "$(calc.exe)" not in str(arg)
        assert "notepad.exe" not in str(arg)

    # 2. Verify sensitive environment variables were stripped (NEW-SEC-02)
    assert captured_env is not None
    assert "OPENROUTER_API_KEY" not in captured_env
    assert "SHAMU_SECRET" not in captured_env
    # Safe system keys should be retained
    assert any(k in captured_env for k in ("SYSTEMROOT", "SystemRoot", "PATH", "Path"))


@pytest.mark.asyncio
async def test_windows_sapi_timeout_handling(monkeypatch):
    """NEW-SEC-03: Verify SAPI5 execution has a timeout and terminates hung process."""
    import asyncio

    terminated = False

    class HangingSapiProcess:
        def __init__(self, *args, **kwargs):
            self.returncode = None

        async def communicate(self, input=None):
            await asyncio.sleep(10.0)
            return b"", b""

        def terminate(self):
            nonlocal terminated
            terminated = True

        async def wait(self):
            return -15

    async def mock_exec(*args, **kwargs):
        return HangingSapiProcess(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_exec)

    tts = TextToSpeech(piper_binary_path="nonexistent_piper.exe")
    # Call with a very short timeout
    await tts._speak_windows_sapi("Hanging test", timeout=0.05)

    assert terminated is True

