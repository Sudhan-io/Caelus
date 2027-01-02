"""Speech-to-Text abstraction and engine implementations (Faster-Whisper & Sherpa-ONNX Parakeet TDT)."""

from __future__ import annotations

from abc import ABC, abstractmethod
import asyncio
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional
try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]
from caelus.protocols import SpeechToTextEngine, SpeechProcessingError

try:
    import psutil
except ImportError:
    psutil = None

try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None

try:
    import sherpa_onnx
except ImportError:
    sherpa_onnx = None

logger = logging.getLogger(__name__)
DEFAULT_HOTWORDS = "Caelus, Satura, Thena, Luna, Orbita"
WHISPER_MODEL_SIZES = ("tiny", "base", "small", "medium", "large-v3-turbo")
WHISPER_DEVICES = ("cpu", "cuda")


def is_whisper_model_cached(model_size: str) -> bool:
    """Checks whether a faster-whisper model is in the local HF cache without downloading it."""
    try:
        from faster_whisper.utils import download_model
        download_model(model_size, local_files_only=True)
        return True
    except Exception:
        return False


def is_cuda_available() -> bool:
    """Reports whether CTranslate2 can see at least one CUDA device."""
    try:
        import ctranslate2
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


class STTEngine(ABC, SpeechToTextEngine):
    """Abstract base class for speech-to-text recognition engines."""

    @property
    @abstractmethod
    def engine_name(self) -> str:
        """Returns the canonical identifier of the STT engine."""
        ...

    @property
    @abstractmethod
    def is_available(self) -> bool:
        """Checks if the required dependencies and model assets are present."""
        ...

    @abstractmethod
    async def transcribe(
        self,
        audio_data: bytes,
        sample_rate: int = 16000,
        initial_prompt: Optional[str] = None,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        **kwargs,
    ) -> str:
        """Transcribes raw 16-bit PCM audio bytes to text asynchronously."""
        ...

    def close(self) -> None:
        """Releases underlying model handles and memory allocations."""
        pass


class FasterWhisperSTT(STTEngine):
    """High-speed local speech transcription offloaded to CPU cores."""

    def __init__(
        self,
        model_size: str = "large-v3-turbo",
        device: str = "cpu",
        compute_type: str = "int8",
        cpu_threads: int = 4,
        p_cores: Optional[List[int]] = None,
        beam_size: int = 1,
        default_language: str = "en",
        local_files_only: bool = False,
    ):
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self.cpu_threads = cpu_threads
        self.p_cores = p_cores if p_cores is not None else [0, 1, 2, 3]
        self.beam_size = beam_size
        self.default_language = default_language
        self.local_files_only = bool(local_files_only)
        self._model = None

    @property
    def engine_name(self) -> str:
        return "faster_whisper"

    @property
    def is_available(self) -> bool:
        return WhisperModel is not None

    def _apply_cpu_affinity(self) -> None:
        """Deprecated/No-op: Whole-process CPU affinity was removed (ST-01) to avoid
        pinning the entire Python process (Qt GUI thread and asyncio event loop) to a subset
        of cores, which starved GUI responsiveness during Whisper inference.
        CTranslate2's cpu_threads parameter is used instead to control CPU parallelism.
        """
        pass

    def _get_model(self):
        """Lazy-loads WhisperModel, falling back to CPU if CUDA is unusable."""
        if self._model is None:
            if WhisperModel is None:
                raise SpeechProcessingError(
                    "faster-whisper is not installed. Install via 'pip install faster-whisper'."
                )
            if self.device == "cuda" and not is_cuda_available():
                logger.warning("CUDA requested for Whisper but not available; falling back to CPU (int8).")
                self._fall_back_to_cpu()
            try:
                self._load_model()
            except Exception as err:
                if self.device != "cuda":
                    raise
                logger.warning("Loading Whisper on CUDA failed (%s); falling back to CPU (int8).", err)
                self._fall_back_to_cpu()
                self._load_model()
        return self._model

    def _fall_back_to_cpu(self) -> None:
        self.device = "cpu"
        self.compute_type = "int8"
        self._model = None

    def _load_model(self) -> None:
        if self._model is None:
            try:
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    cpu_threads=self.cpu_threads,
                    local_files_only=True,
                )
            except TypeError:
                # Compatibility with lightweight mocks or older wrappers without local_files_only
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    cpu_threads=self.cpu_threads,
                )
            except Exception as cache_err:
                if self.local_files_only:
                    raise SpeechProcessingError(
                        f"Whisper model '{self.model_size}' is not cached locally and local_files_only=True: {cache_err}"
                    ) from cache_err
                logger.info(
                    "Whisper model '%s' not found in local cache; downloading once from Hub.",
                    self.model_size,
                )
                self._model = WhisperModel(
                    self.model_size,
                    device=self.device,
                    compute_type=self.compute_type,
                    cpu_threads=self.cpu_threads,
                    local_files_only=False,
                )

    def _sync_transcribe(
        self,
        audio_float: np.ndarray,
        initial_prompt: Optional[str] = None,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        **kwargs,
    ) -> str:
        """Runs blocking inference in thread pool with dynamic prompt."""
        model = self._get_model()

        target_lang = language or self.default_language
        transcribe_kwargs: Dict[str, Any] = {
            "beam_size": beam_size or self.beam_size,
            "vad_filter": True,
        }
        if target_lang and target_lang.lower() != "auto":
            transcribe_kwargs["language"] = target_lang

        if initial_prompt:
            transcribe_kwargs["initial_prompt"] = initial_prompt

        if "hotwords" not in kwargs:
            transcribe_kwargs["hotwords"] = DEFAULT_HOTWORDS

        transcribe_kwargs.update(kwargs)

        try:
            segments, _ = model.transcribe(audio_float, **transcribe_kwargs)
        except TypeError as exc:
            if "hotwords" in str(exc):
                transcribe_kwargs.pop("hotwords", None)
                segments, _ = model.transcribe(audio_float, **transcribe_kwargs)
            else:
                raise
        return " ".join(s.text.strip() for s in segments).strip()

    async def transcribe(
        self,
        audio_data: bytes,
        sample_rate: int = 16000,
        initial_prompt: Optional[str] = None,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        **kwargs,
    ) -> str:
        """Transcribes raw 16-bit PCM audio bytes to text asynchronously."""
        if not audio_data:
            return ""
        if len(audio_data) % 2 != 0:
            audio_data = audio_data[:-1]
        if len(audio_data) < 1024:
            return ""
        if np is None:
            raise SpeechProcessingError("numpy is required for speech transcription.")

        # Convert 16-bit PCM bytes to float32 in [-1.0, 1.0]
        samples = np.frombuffer(audio_data, dtype=np.int16)
        audio_float = samples.astype(np.float32) / 32768.0
        if sample_rate <= 0:
            raise SpeechProcessingError(f"Invalid sample rate: {sample_rate}")
        if sample_rate != 16000 and audio_float.size:
            new_size = max(1, int(round(audio_float.size * 16000 / sample_rate)))
            old_indices = np.arange(audio_float.size)
            new_indices = np.linspace(0, audio_float.size - 1, new_size)
            audio_float = np.interp(new_indices, old_indices, audio_float).astype(np.float32)

        try:
            return await asyncio.to_thread(
                self._sync_transcribe,
                audio_float,
                initial_prompt=initial_prompt,
                language=language,
                beam_size=beam_size,
                **kwargs,
            )
        except Exception as e:
            raise SpeechProcessingError(f"Transcription failed: {e}") from e

    def close(self) -> None:
        self._model = None


class SherpaParakeetEngine(STTEngine):
    """NVIDIA Parakeet TDT 0.6B v3 local ASR engine using Sherpa-ONNX runtime."""

    def __init__(
        self,
        model_dir: Optional[str] = None,
        encoder_path: Optional[str] = None,
        decoder_path: Optional[str] = None,
        joiner_path: Optional[str] = None,
        tokens_path: Optional[str] = None,
        cpu_threads: int = 4,
        fallback_engine: Optional[STTEngine] = None,
    ):
        self.model_dir = model_dir
        self.encoder_path = encoder_path
        self.decoder_path = decoder_path
        self.joiner_path = joiner_path
        self.tokens_path = tokens_path
        self.cpu_threads = cpu_threads
        self.fallback_engine = fallback_engine
        self._recognizer = None
        self._resolve_paths()

    def _resolve_paths(self) -> None:
        """Locates Parakeet ONNX model files from explicit paths, model_dir, or ~/.caelus."""
        candidates = []
        if self.model_dir:
            candidates.append(Path(self.model_dir))
        candidates.extend([
            Path.home() / ".caelus" / "models" / "parakeet-tdt",
            Path.home() / ".caelus" / "models" / "sherpa-onnx-parakeet",
            Path("models/parakeet-tdt"),
        ])

        for base in candidates:
            if base.is_dir():
                enc = base / "encoder.int8.onnx" if (base / "encoder.int8.onnx").is_file() else base / "encoder.onnx"
                dec = base / "decoder.int8.onnx" if (base / "decoder.int8.onnx").is_file() else base / "decoder.onnx"
                join = base / "joiner.int8.onnx" if (base / "joiner.int8.onnx").is_file() else base / "joiner.onnx"
                tok = base / "tokens.txt"

                if enc.is_file() and dec.is_file() and join.is_file() and tok.is_file():
                    self.encoder_path = self.encoder_path or str(enc.resolve())
                    self.decoder_path = self.decoder_path or str(dec.resolve())
                    self.joiner_path = self.joiner_path or str(join.resolve())
                    self.tokens_path = self.tokens_path or str(tok.resolve())
                    break

    @property
    def engine_name(self) -> str:
        return "sherpa_parakeet"

    @property
    def is_available(self) -> bool:
        if sherpa_onnx is None:
            return False
        return bool(
            self.encoder_path and Path(self.encoder_path).is_file()
            and self.decoder_path and Path(self.decoder_path).is_file()
            and self.joiner_path and Path(self.joiner_path).is_file()
            and self.tokens_path and Path(self.tokens_path).is_file()
        )

    def _get_recognizer(self):
        """Lazy-loads sherpa_onnx OfflineRecognizer."""
        if self._recognizer is not None:
            return self._recognizer

        if not self.is_available:
            raise SpeechProcessingError(
                "Sherpa-ONNX Parakeet TDT is not available. Ensure 'sherpa-onnx' is installed "
                "and ONNX models exist in ~/.caelus/models/parakeet-tdt/."
            )

        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=self.encoder_path,
            decoder=self.decoder_path,
            joiner=self.joiner_path,
            tokens=self.tokens_path,
            num_threads=self.cpu_threads,
            sample_rate=16000,
            feature_dim=80,
            decoding_method="greedy_search",
        )
        return self._recognizer

    def _sync_transcribe(self, audio_float: np.ndarray, sample_rate: int = 16000) -> str:
        recognizer = self._get_recognizer()
        stream = recognizer.create_stream()
        stream.accept_waveform(sample_rate, audio_float)
        recognizer.decode_stream(stream)
        return stream.result.text.strip()

    async def transcribe(
        self,
        audio_data: bytes,
        sample_rate: int = 16000,
        initial_prompt: Optional[str] = None,
        language: Optional[str] = None,
        beam_size: Optional[int] = None,
        **kwargs,
    ) -> str:
        """Transcribes audio using Parakeet TDT with automatic fallback to Whisper if unavailable."""
        if not audio_data:
            return ""
        if len(audio_data) % 2 != 0:
            audio_data = audio_data[:-1]
        if len(audio_data) < 1024:
            return ""

        if not self.is_available:
            if self.fallback_engine:
                logger.info(
                    "SherpaParakeetEngine unavailable; delegating to fallback engine %s",
                    self.fallback_engine.engine_name,
                )
                return await self.fallback_engine.transcribe(
                    audio_data,
                    sample_rate=sample_rate,
                    initial_prompt=initial_prompt,
                    language=language,
                    beam_size=beam_size,
                    **kwargs,
                )
            raise SpeechProcessingError(
                "Sherpa-ONNX Parakeet TDT engine is unavailable and no fallback STT engine is configured."
            )

        if np is None:
            raise SpeechProcessingError("numpy is required for speech transcription.")
        samples = np.frombuffer(audio_data, dtype=np.int16)
        audio_float = samples.astype(np.float32) / 32768.0

        try:
            return await asyncio.to_thread(self._sync_transcribe, audio_float, sample_rate)
        except Exception as e:
            if self.fallback_engine:
                logger.warning("Parakeet transcription failed (%s); trying fallback engine", e)
                return await self.fallback_engine.transcribe(
                    audio_data,
                    sample_rate=sample_rate,
                    initial_prompt=initial_prompt,
                    language=language,
                    beam_size=beam_size,
                    **kwargs,
                )
            raise SpeechProcessingError(f"Sherpa-Parakeet transcription failed: {e}") from e

    def close(self) -> None:
        self._recognizer = None
        if self.fallback_engine:
            self.fallback_engine.close()


def get_stt_engine(
    engine: str = "faster_whisper",
    model_size: str = "large-v3-turbo",
    cpu_threads: int = 4,
    fallback_to_whisper: bool = True,
    device: str = "cpu",
    compute_type: str = "int8",
    **kwargs,
) -> STTEngine:
    """Factory creating the appropriate STT engine based on configuration."""
    canonical = (engine or "faster_whisper").lower().strip()
    if canonical in ("parakeet", "sherpa", "sherpa_parakeet", "sherpa-onnx"):
        fallback = (
            FasterWhisperSTT(model_size=model_size, device=device, compute_type=compute_type, cpu_threads=cpu_threads)
            if fallback_to_whisper
            else None
        )
        return SherpaParakeetEngine(
            cpu_threads=cpu_threads,
            fallback_engine=fallback,
            **kwargs,
        )
    return FasterWhisperSTT(
        model_size=model_size, device=device, compute_type=compute_type, cpu_threads=cpu_threads, **kwargs
    )
