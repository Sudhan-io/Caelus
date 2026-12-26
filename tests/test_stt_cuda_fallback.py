"""Offline tests for FasterWhisperSTT CUDA -> CPU fallback (WhisperModel is mocked; no downloads)."""

from __future__ import annotations

import pytest

from caelus.speech.stt import FasterWhisperSTT


class _FakeWhisperModel:
    calls: list = []

    def __init__(self, model_size, device="cpu", compute_type="int8", cpu_threads=4, local_files_only=False):
        type(self).calls.append((device, compute_type))
        if device == "cuda":
            raise RuntimeError("CUDA driver not found")
        self.device = device
        self.compute_type = compute_type


@pytest.fixture(autouse=True)
def fake_model(monkeypatch):
    _FakeWhisperModel.calls = []
    monkeypatch.setattr("caelus.speech.stt.WhisperModel", _FakeWhisperModel)
    return _FakeWhisperModel


def test_falls_back_to_cpu_when_cuda_load_fails(monkeypatch, fake_model):
    monkeypatch.setattr("caelus.speech.stt.is_cuda_available", lambda: True)
    stt = FasterWhisperSTT(model_size="base", device="cuda", compute_type="float16")

    model = stt._get_model()

    assert model.device == "cpu" and model.compute_type == "int8"
    assert stt.device == "cpu" and stt.compute_type == "int8"
    assert fake_model.calls[0][0] == "cuda"
    assert fake_model.calls[-1] == ("cpu", "int8")


def test_skips_cuda_when_not_available(monkeypatch, fake_model):
    monkeypatch.setattr("caelus.speech.stt.is_cuda_available", lambda: False)
    stt = FasterWhisperSTT(model_size="base", device="cuda", compute_type="float16")

    model = stt._get_model()

    assert model.device == "cpu"
    assert stt.device == "cpu"
    assert all(device == "cpu" for device, _ in fake_model.calls)
