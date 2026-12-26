"""Offline tests for Whisper STT fields on the voice settings RPC (no model downloads)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from caelus.config import SpeechConfig
from caelus.core.service import CaelusCoreService
from caelus.speech.stt import FasterWhisperSTT


@pytest.fixture
def service(monkeypatch):
    cached = {"base"}
    monkeypatch.setattr("caelus.speech.stt.is_whisper_model_cached", lambda size: size in cached)
    monkeypatch.setattr("caelus.speech.stt.is_cuda_available", lambda: False)
    svc = CaelusCoreService.__new__(CaelusCoreService)
    svc.cfg = SimpleNamespace(speech=SpeechConfig(stt_model_size="base"))
    svc.saves = 0

    def _save():
        svc.saves += 1

    svc._save_config = _save
    return svc


def test_get_voice_settings_exposes_whisper_fields(service):
    res = service.get_voice_settings()
    assert res["stt_model_size"] == "base"
    assert res["stt_device"] == "cpu"
    assert res["stt_model_cached"] is True
    assert res["cuda_available"] is False
    assert "large-v3-turbo" in res["stt_model_sizes"]
    assert res["stt_devices"] == ["cpu", "cuda"]


def test_update_voice_settings_persists_and_reports_uncached(service):
    res = service.update_voice_settings({"stt_model_size": "small", "stt_device": "CUDA"})
    assert service.saves == 1
    assert service.cfg.speech.stt_model_size == "small"
    assert service.cfg.speech.stt_device == "cuda"
    assert res["stt_model_cached"] is False


def test_update_voice_settings_rejects_unknown_device(service):
    before = service.cfg.speech.stt_model_size
    with pytest.raises(ValueError, match="stt_device"):
        service.update_voice_settings({"stt_model_size": "tiny", "stt_device": "tpu"})
    assert service.saves == 0
    assert service.cfg.speech.stt_model_size == before


def test_update_voice_settings_resets_live_whisper_for_next_load(service):
    stt = FasterWhisperSTT(model_size="base", device="cpu")
    stt._model = object()
    service._voice_pipeline = SimpleNamespace(capture=None, tts=None, stt=stt)

    service.update_voice_settings({"stt_model_size": "tiny", "stt_device": "cuda"})

    assert stt.model_size == "tiny"
    assert stt.device == "cuda"
    assert stt._model is None
