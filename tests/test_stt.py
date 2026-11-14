import pytest
import numpy as np
from shamu.speech.stt import (
    STTEngine,
    FasterWhisperSTT,
    SherpaParakeetEngine,
    get_stt_engine,
)
from shamu.protocols import SpeechToTextEngine, SpeechProcessingError


class MockSegment:
    def __init__(self, text):
        self.text = text


class MockWhisperModel:
    def __init__(self, *args, **kwargs):
        assert kwargs.get("device") == "cpu"
        assert kwargs.get("compute_type") == "int8"

    def transcribe(self, audio_array, **kwargs):
        return [MockSegment(" Hello from Faster Whisper")], None


@pytest.mark.asyncio
async def test_stt_transcription_success(monkeypatch):
    monkeypatch.setattr(
        "shamu.speech.stt.WhisperModel",
        MockWhisperModel
    )

    stt = FasterWhisperSTT(model_size="base.en", device="cpu", compute_type="int8")
    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()

    text = await stt.transcribe(dummy_audio)
    assert text == "Hello from Faster Whisper"


@pytest.mark.asyncio
async def test_stt_empty_audio():
    stt = FasterWhisperSTT()
    text = await stt.transcribe(b"")
    assert text == ""


@pytest.mark.asyncio
async def test_stt_transcription_with_initial_prompt(monkeypatch):
    captured_kwargs = {}

    class CapturingWhisperModel:
        def __init__(self, *args, **kwargs):
            captured_kwargs.update(kwargs)

        def transcribe(self, audio_array, **kwargs):
            captured_kwargs.update(kwargs)
            return [MockSegment(" Hello with S.H.A.M.U.")], None

    monkeypatch.setattr("shamu.speech.stt.WhisperModel", CapturingWhisperModel)

    stt = FasterWhisperSTT(model_size="large-v3-turbo", p_cores=[0, 1, 2, 3])
    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()
    prompt = "Technical conversation discussing PySide6 and S.H.A.M.U."

    text = await stt.transcribe(dummy_audio, initial_prompt=prompt)
    assert text == "Hello with S.H.A.M.U."
    assert captured_kwargs.get("initial_prompt") == prompt


def test_stt_affinity_safe_fallback(monkeypatch):
    stt = FasterWhisperSTT(p_cores=[999, 1000])  # Non-existent cores
    # Should not raise exception
    stt._apply_cpu_affinity()


@pytest.mark.asyncio
async def test_stt_no_process_cpu_affinity_called(monkeypatch):
    """ST-01: Verify psutil.Process().cpu_affinity is NEVER called during STT inference.
    Process-wide affinity pins the whole python process including Qt GUI thread and asyncio loop."""
    affinity_called = False

    class MockProcess:
        def cpu_affinity(self, *args, **kwargs):
            nonlocal affinity_called
            affinity_called = True
            raise AssertionError("psutil.Process().cpu_affinity should never be called!")

    import shamu.speech.stt as stt_module
    if stt_module.psutil is not None:
        monkeypatch.setattr(stt_module.psutil, "Process", lambda: MockProcess())

    monkeypatch.setattr("shamu.speech.stt.WhisperModel", MockWhisperModel)

    stt = FasterWhisperSTT(model_size="base.en", p_cores=[0, 1, 2, 3], cpu_threads=4)
    # Explicitly test _apply_cpu_affinity
    stt._apply_cpu_affinity()
    assert not affinity_called

    # Test transcribe
    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()
    res = await stt.transcribe(dummy_audio)
    assert res == "Hello from Faster Whisper"
    assert not affinity_called


def test_stt_ctranslate2_cpu_threads_configuration(monkeypatch):
    """ST-01: Verify CTranslate2 cpu_threads is passed to WhisperModel without whole-process affinity."""
    captured_init_kwargs = {}

    class CapturingModel:
        def __init__(self, model_size, **kwargs):
            captured_init_kwargs.update(kwargs)

    monkeypatch.setattr("shamu.speech.stt.WhisperModel", CapturingModel)

    stt = FasterWhisperSTT(cpu_threads=6)
    model = stt._get_model()
    assert model is not None
    assert captured_init_kwargs.get("cpu_threads") == 6


def test_stt_modular_engine_abstraction():
    """WP-2.2.2 / STT-P1-01: Verify STTEngine abstract base class and contract."""
    stt = FasterWhisperSTT()
    assert isinstance(stt, STTEngine)
    assert isinstance(stt, SpeechToTextEngine)
    assert stt.engine_name == "faster_whisper"
    assert hasattr(stt, "is_available")
    assert hasattr(stt, "close")


@pytest.mark.asyncio
async def test_stt_multilingual_language_parameter(monkeypatch):
    """WP-2.2.2 / STT-P1-01: Verify multilingual language parameters are forwarded."""
    captured_kwargs = {}

    class CapturingWhisperModel:
        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, audio_array, **kwargs):
            captured_kwargs.update(kwargs)
            return [MockSegment("வணக்கம்")], None

    monkeypatch.setattr("shamu.speech.stt.WhisperModel", CapturingWhisperModel)

    stt = FasterWhisperSTT()
    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()

    # Explicit Tamil transcription
    text = await stt.transcribe(dummy_audio, language="ta")
    assert text == "வணக்கம்"
    assert captured_kwargs.get("language") == "ta"

    # Auto language detection (clear captured kwargs first)
    captured_kwargs.clear()
    await stt.transcribe(dummy_audio, language="auto")
    assert "language" not in captured_kwargs


@pytest.mark.asyncio
async def test_sherpa_parakeet_engine_fallback_when_unavailable(monkeypatch):
    """WP-2.2.2 / STT-P1-01: Verify SherpaParakeetEngine falls back to FasterWhisperSTT."""
    fallback_called = False

    class MockFallbackSTT(STTEngine):
        @property
        def engine_name(self):
            return "mock_fallback"

        @property
        def is_available(self):
            return True

        async def transcribe(self, *args, **kwargs):
            nonlocal fallback_called
            fallback_called = True
            return "Fallback transcription result"

    engine = SherpaParakeetEngine(
        model_dir="/nonexistent/model/path",
        fallback_engine=MockFallbackSTT(),
    )
    assert not engine.is_available
    assert engine.engine_name == "sherpa_parakeet"

    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()
    res = await engine.transcribe(dummy_audio)
    assert fallback_called is True
    assert res == "Fallback transcription result"


@pytest.mark.asyncio
async def test_sherpa_parakeet_engine_mock_execution(monkeypatch, tmp_path):
    """WP-2.2.2 / STT-P1-01: Verify SherpaParakeetEngine transcribes correctly when models present."""
    # Create fake model files
    enc = tmp_path / "encoder.onnx"
    dec = tmp_path / "decoder.onnx"
    join = tmp_path / "joiner.onnx"
    tok = tmp_path / "tokens.txt"
    for f in (enc, dec, join, tok):
        f.write_text("mock")

    class MockResult:
        text = "Hello from NVIDIA Parakeet TDT"

    class MockStream:
        def __init__(self):
            self.result = MockResult()

        def accept_waveform(self, sample_rate, samples):
            pass

    class MockOfflineRecognizer:
        @classmethod
        def from_transducer(cls, *args, **kwargs):
            return cls()

        def create_stream(self):
            return MockStream()

        def decode_stream(self, stream):
            pass

    class MockSherpaModule:
        OfflineRecognizer = MockOfflineRecognizer

    monkeypatch.setattr("shamu.speech.stt.sherpa_onnx", MockSherpaModule)

    engine = SherpaParakeetEngine(
        encoder_path=str(enc),
        decoder_path=str(dec),
        joiner_path=str(join),
        tokens_path=str(tok),
    )
    assert engine.is_available is True

    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()
    text = await engine.transcribe(dummy_audio)
    assert text == "Hello from NVIDIA Parakeet TDT"
    engine.close()


def test_get_stt_engine_factory():
    """WP-2.2.2 / STT-P1-01: Verify STT factory builds appropriate engine instances."""
    whisper_eng = get_stt_engine("faster_whisper")
    assert isinstance(whisper_eng, FasterWhisperSTT)

    parakeet_eng = get_stt_engine("parakeet")
    assert isinstance(parakeet_eng, SherpaParakeetEngine)
    assert parakeet_eng.fallback_engine is not None
    assert isinstance(parakeet_eng.fallback_engine, FasterWhisperSTT)


