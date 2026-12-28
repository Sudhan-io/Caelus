"""Pass N1 offline tests: CREATE_NO_WINDOW subprocess flags, PTT stop vs voice stop, and query_memory defaults."""

from __future__ import annotations

import asyncio
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import MagicMock

import pytest

from caelus import __version__
from caelus.config import CaelusConfig
from caelus.core import service as service_mod
from caelus.core.service import CaelusCoreService, _resolve_repo_git_commit, get_user_sid
from caelus.security.process_guard import CREATE_SUSPENDED
from caelus.speech import doctor as doctor_mod
from caelus.speech import tts as tts_mod
from caelus.speech.tts import TextToSpeech
from caelus.tools import ocr as ocr_mod
from caelus.tools.ocr import WindowsOcrEngine
from caelus.types import MemoryRecord

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


class _FakeAsyncProc:
    def __init__(self, stdout: bytes = b"pcm") -> None:
        self._stdout = stdout
        self.returncode: Optional[int] = 0
        self.pid = 4321
        self.stdin = None
        self._transport = None

    async def communicate(self, input: Optional[bytes] = None) -> tuple[bytes, bytes]:
        return (self._stdout, b"")

    def kill(self) -> None:
        self.returncode = -9

    async def wait(self) -> int:
        return 0 if self.returncode is None else self.returncode


def test_resolve_repo_git_commit_no_window_and_frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[tuple[list[str], dict[str, Any]]] = []

    def _fake_check_output(cmd: list[str], **kwargs: Any) -> str:
        calls.append((cmd, kwargs))
        return "abc1234\n"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(service_mod.subprocess, "check_output", _fake_check_output)
    monkeypatch.delattr(sys, "frozen", raising=False)

    assert _resolve_repo_git_commit() == "abc1234"
    assert len(calls) == 1
    assert calls[0][0] == ["git", "rev-parse", "--short", "HEAD"]
    assert calls[0][1]["stdin"] is subprocess.DEVNULL
    assert calls[0][1]["creationflags"] & _CREATE_NO_WINDOW

    calls.clear()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert _resolve_repo_git_commit() == f"v{__version__}"
    assert calls == []


def test_get_user_sid_whoami_fallback_no_window(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[tuple[list[str], dict[str, Any]]] = []

    def _fail_windll(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("forced win32 lookup failure")

    def _fake_check_output(cmd: list[str], **kwargs: Any) -> str:
        calls.append((cmd, kwargs))
        return "USER INFORMATION\n----------------\nHOST\\user S-1-5-21-111-222-333-1001\n"

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(service_mod.ctypes, "WinDLL", _fail_windll)
    monkeypatch.setattr(service_mod.subprocess, "check_output", _fake_check_output)

    sid = get_user_sid()
    assert sid == "S-1-5-21-111-222-333-1001"
    assert len(calls) == 1
    assert calls[0][0] == ["whoami", "/user"]
    assert calls[0][1]["stdin"] is subprocess.DEVNULL
    assert calls[0][1]["creationflags"] & _CREATE_NO_WINDOW


def test_doctor_list_available_voices_powershell_no_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: List[tuple[list[str], dict[str, Any]]] = []

    def _fake_check_output(cmd: list[str], **kwargs: Any) -> str:
        calls.append((cmd, kwargs))
        return '["Microsoft David Desktop"]'

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "pyttsx3", None)
    monkeypatch.setattr(subprocess, "check_output", _fake_check_output)
    monkeypatch.setattr(tts_mod, "_find_kokoro_voices_path", lambda _p=None: None)

    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    info = doctor_mod.list_available_voices_info(cfg)
    assert info["sapi5_voices"] == [
        {"id": "Microsoft David Desktop", "name": "Microsoft David Desktop", "engine": "sapi5"}
    ]
    assert len(calls) == 1
    cmd, kwargs = calls[0]
    assert cmd[0] == "powershell"
    assert "-NoProfile" in cmd
    assert "-NonInteractive" in cmd
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["creationflags"] & _CREATE_NO_WINDOW


def test_ocr_powershell_calls_use_no_window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    img = tmp_path / "sample.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    calls: List[tuple[list[str], dict[str, Any]]] = []

    def _fake_run(cmd: list[str], **kwargs: Any) -> Any:
        calls.append((cmd, kwargs))
        stdout = '[{"text":"hi","left":1,"top":2,"width":10,"height":10}]' if len(calls) == 1 else "hi"
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ocr_mod.subprocess, "run", _fake_run)

    engine = WindowsOcrEngine()
    boxes = engine.extract_boxes_from_image(img)
    assert len(boxes) == 1 and boxes[0]["text"] == "hi"
    text = engine._run_winrt_ocr(img)
    assert text

    assert len(calls) == 2
    for cmd, kwargs in calls:
        assert cmd[0] == "powershell.exe"
        assert kwargs["stdin"] is subprocess.DEVNULL
        assert kwargs["creationflags"] & _CREATE_NO_WINDOW


@pytest.mark.asyncio
@pytest.mark.parametrize("with_job", [False, True])
async def test_tts_subprocess_creationflags_always_include_no_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_job: bool
) -> None:
    seen_flags: List[int] = []

    async def _fake_exec(*_args: Any, **kwargs: Any) -> _FakeAsyncProc:
        seen_flags.append(int(kwargs.get("creationflags", 0)))
        return _FakeAsyncProc(stdout=b"audio")

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(asyncio, "create_subprocess_exec", _fake_exec)
    monkeypatch.setattr(tts_mod, "_find_piper_binary_path", lambda _p=None: tmp_path / "piper.exe")

    tts = TextToSpeech(piper_binary_path=str(tmp_path / "piper.exe"), model_path=str(tmp_path / "m.onnx"))
    monkeypatch.setattr(tts, "_ensure_job_object", lambda: 12345 if with_job else None)
    monkeypatch.setattr(tts, "_attach_process_to_job", lambda _p, _j: True)
    monkeypatch.setattr(tts, "_resume_process", lambda _p: True)

    out_piper = await tts._synthesize_piper("hello", timeout=2.0)
    assert out_piper == b"audio"
    await tts._speak_windows_sapi("hello", timeout=2.0)

    expected = _CREATE_NO_WINDOW | (CREATE_SUSPENDED if with_job else 0)
    assert seen_flags == [expected, expected]


class _FakeCapture:
    def __init__(self, pcm: bytes = b"\x01\x02" * 100) -> None:
        self._pcm = pcm
        self.device = None
        self.on_level = None
        self.sample_rate = 16000
        self.flush_calls = 0

    def start_recording(self) -> None:
        pass

    def stop_recording(self) -> bytes:
        return self._pcm

    def stop_and_flush(self) -> bytes:
        self.flush_calls += 1
        return b""


class _FakeVP:
    def __init__(self) -> None:
        self.capture = _FakeCapture()
        self.stt = SimpleNamespace(transcribe=self._transcribe)
        self._interrupted = False
        self.interrupt_calls = 0
        self.stop_playback_calls = 0

    async def _transcribe(self, _pcm: bytes, sample_rate: int = 16000) -> str:
        return "hello satura"

    def interrupt(self) -> None:
        self._interrupted = True
        self.interrupt_calls += 1

    async def stop_playback(self) -> None:
        self.stop_playback_calls += 1

    async def speak(self, _text: str) -> None:
        pass


@pytest.mark.asyncio
async def test_voice_ptt_stop_leaves_slow_turn_running_and_returns_processing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    vp = _FakeVP()
    svc._voice_pipeline = vp

    release_llm = asyncio.Event()
    llm_started = asyncio.Event()
    cancelled = False
    completed = False
    emitted: List[tuple[str, dict[str, Any]]] = []
    svc.register_event_sink(lambda name, data: emitted.append((name, data)))

    async def _slow_dispatch_turn(session_id: str, prompt: str):
        nonlocal cancelled, completed
        llm_started.set()
        try:
            await release_llm.wait()
            completed = True
            yield SimpleNamespace(text="Slow reply finished!")
        except asyncio.CancelledError:
            cancelled = True
            raise

    monkeypatch.setattr(service_mod, "_PTT_STOP_GRACE_SEC", 0.05)
    monkeypatch.setattr(svc, "dispatch_turn", _slow_dispatch_turn)
    monkeypatch.setattr("caelus.speech.voice_commands.VoiceCommandRouter.try_execute", _async_none)

    await svc.voice_ptt_start(session_id="voice-ptt")
    res = await svc.voice_ptt_stop()
    assert res == {"status": "processing"}
    await asyncio.wait_for(llm_started.wait(), timeout=1.0)
    assert svc._ptt_task is not None and not svc._ptt_task.done()
    assert cancelled is False
    assert vp.interrupt_calls == 0

    task = svc._ptt_task
    release_llm.set()
    await asyncio.wait_for(task, timeout=2.0)
    await asyncio.sleep(0)  # allow done callback to run
    assert completed is True
    assert cancelled is False
    assert svc._ptt_task is None
    assert any(n == "voice_reply" and d.get("reply") == "Slow reply finished!" for n, d in emitted)


@pytest.mark.asyncio
async def test_voice_ptt_stop_fast_turn_returns_idle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    svc._voice_pipeline = _FakeVP()

    async def _fast_dispatch_turn(session_id: str, prompt: str):
        yield SimpleNamespace(text="Quick reply")

    monkeypatch.setattr(svc, "dispatch_turn", _fast_dispatch_turn)
    monkeypatch.setattr("caelus.speech.voice_commands.VoiceCommandRouter.try_execute", _async_none)

    await svc.voice_ptt_start(session_id="voice-ptt")
    await asyncio.sleep(0.05)
    res = await svc.voice_ptt_stop()
    assert res == {"status": "idle"}
    assert svc._ptt_task is None


@pytest.mark.asyncio
async def test_voice_stop_cancels_active_ptt_task_and_interrupts_pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    vp = _FakeVP()
    svc._voice_pipeline = vp

    cancel_calls: List[tuple[str, str]] = []
    emitted: List[tuple[str, dict[str, Any]]] = []
    svc.register_event_sink(lambda name, data: emitted.append((name, data)))

    orig_cancel = svc.cancel_active_turn

    def _spy_cancel(session_id: str, reason: str = "Turn cancelled by user") -> bool:
        cancel_calls.append((session_id, reason))
        return orig_cancel(session_id, reason=reason)

    started = asyncio.Event()
    was_cancelled = False

    async def _hung_dispatch_turn(session_id: str, prompt: str):
        nonlocal was_cancelled
        started.set()
        try:
            await asyncio.sleep(30.0)
            yield SimpleNamespace(text="never")
        except asyncio.CancelledError:
            was_cancelled = True
            raise

    monkeypatch.setattr(service_mod, "_PTT_STOP_GRACE_SEC", 0.05)
    monkeypatch.setattr(svc, "cancel_active_turn", _spy_cancel)
    monkeypatch.setattr(svc, "dispatch_turn", _hung_dispatch_turn)
    monkeypatch.setattr("caelus.speech.voice_commands.VoiceCommandRouter.try_execute", _async_none)

    await svc.voice_ptt_start(session_id="voice-ptt")
    assert await svc.voice_ptt_stop() == {"status": "processing"}
    await asyncio.wait_for(started.wait(), timeout=1.0)
    res = await svc.voice_stop()
    assert res == {"status": "idle"}
    assert was_cancelled is True
    assert svc._ptt_task is None
    assert vp.interrupt_calls == 1
    assert vp.stop_playback_calls >= 1
    assert cancel_calls and cancel_calls[0][0] == f"voice-ptt:{svc.active_companion_id}"
    assert emitted[-1] == ("voice_state", {"state": "idle"})


@pytest.mark.asyncio
async def test_voice_ptt_start_barges_in_over_prior_processing_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    svc._voice_pipeline = _FakeVP()

    first_started = asyncio.Event()
    first_cancelled = False
    call_idx = 0

    async def _dispatch_turn(session_id: str, prompt: str):
        nonlocal first_cancelled, call_idx
        call_idx += 1
        if call_idx == 1:
            first_started.set()
            try:
                await asyncio.sleep(30.0)
                yield SimpleNamespace(text="old")
            except asyncio.CancelledError:
                first_cancelled = True
                raise
        yield SimpleNamespace(text="new")

    monkeypatch.setattr(service_mod, "_PTT_STOP_GRACE_SEC", 0.05)
    monkeypatch.setattr(svc, "dispatch_turn", _dispatch_turn)
    monkeypatch.setattr("caelus.speech.voice_commands.VoiceCommandRouter.try_execute", _async_none)

    await svc.voice_ptt_start(session_id="voice-ptt")
    assert await svc.voice_ptt_stop() == {"status": "processing"}
    await asyncio.wait_for(first_started.wait(), timeout=1.0)

    second = await svc.voice_ptt_start(session_id="voice-ptt")
    assert second["status"] == "listening"
    assert first_cancelled is True
    assert svc._ptt_active is True
    assert await svc.voice_stop() == {"status": "idle"}


@pytest.mark.asyncio
async def test_query_memory_excludes_conversation_history_by_default(tmp_path: Path) -> None:
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    svc.memory_store = MagicMock()
    svc.quarantine_mode = False

    rec = MemoryRecord(id="m1", content="real fact", category="fact", source="user")
    seen_kwargs: List[Dict[str, Any]] = []

    async def _modern_list(
        category: Optional[str] = None,
        limit: int = 50,
        exclude_categories: Optional[List[str]] = None,
        offset: int = 0,
    ) -> List[MemoryRecord]:
        seen_kwargs.append(
            {"category": category, "limit": limit, "exclude_categories": exclude_categories, "offset": offset}
        )
        return [rec]

    svc.memory_store.async_list_recent_memories = _modern_list
    out_default = await svc.query_memory(query="", category=None, limit=15)
    assert [r["id"] for r in out_default] == ["m1"]
    assert seen_kwargs[-1]["exclude_categories"] == ["conversation_history"]

    await svc.query_memory(query="", category="conversation_history", limit=15)
    assert seen_kwargs[-1]["category"] == "conversation_history"
    assert seen_kwargs[-1]["exclude_categories"] is None

    legacy_calls: List[Dict[str, Any]] = []

    async def _legacy_list(category: Optional[str] = None, limit: int = 50) -> List[MemoryRecord]:
        legacy_calls.append({"category": category, "limit": limit})
        return [rec]

    svc.memory_store.async_list_recent_memories = _legacy_list
    out_legacy = await svc.query_memory(query="", category=None, limit=10)
    assert [r["id"] for r in out_legacy] == ["m1"]
    assert legacy_calls == [{"category": None, "limit": 10}]


async def _async_none(*_args: Any, **_kwargs: Any) -> None:
    return None


@pytest.mark.asyncio
async def test_doctor_vad_check_counts_speech_frames(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import numpy as np

    from caelus.speech import stt as stt_mod

    # Ten loud 32 ms frames, then twenty silent ones, which is longer than the trailing silence.
    audio = np.concatenate(
        [np.full(10 * 512, 5000, dtype=np.int16), np.zeros(20 * 512, dtype=np.int16)]
    )

    def _unavailable(*_a: Any, **_k: Any) -> Any:
        raise RuntimeError("not needed in this test")

    monkeypatch.setitem(sys.modules, "sounddevice", SimpleNamespace(rec=lambda *_a, **_k: audio))
    monkeypatch.setattr(doctor_mod, "list_audio_devices_info", lambda: {"passed": True})
    monkeypatch.setattr(doctor_mod, "list_available_voices_info", lambda _cfg=None: {})
    monkeypatch.setattr(stt_mod, "FasterWhisperSTT", _unavailable)
    monkeypatch.setattr(tts_mod, "TextToSpeech", _unavailable)

    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    cfg.speech.vad_model_path = None
    cfg.speech.vad_trailing_silence_ms = 320
    vad = (await doctor_mod.run_voice_doctor(cfg))["vad"]

    assert vad["backend"] == "energy_fallback"
    assert vad["frames_processed"] == 30
    # The ten loud frames, and the nine silent ones before the detector reports the end.
    assert vad["speech_frames"] == 19
