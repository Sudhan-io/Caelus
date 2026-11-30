"""Adversarial security & contract regression tests for Phase 0 fixes."""

import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.security.process_guard import ProcessResult, WindowsProcessGuard
from caelus.speech.tts import TextToSpeech


@pytest.mark.asyncio
async def test_process_guard_runs_via_sandbox_even_after_init_job_object_and_blocks_env_leaks(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CAELUS_AMBIENT_SECRET_TEST", "SECRET_SHOULD_NEVER_LEAK_XYZ")
    guard = WindowsProcessGuard(workspace_root=tmp_path)
    if sys.platform == "win32":
        guard.init_job_object()

    res = await guard.run_command(
        executable=sys.executable,
        args=["-c", "import os; print(repr(os.environ.get('CAELUS_AMBIENT_SECRET_TEST')))"],
        timeout_sec=5.0,
    )
    assert res.exit_code == 0
    assert "None" in res.stdout
    assert "SECRET_SHOULD_NEVER_LEAK_XYZ" not in res.stdout
    guard.close()


@pytest.mark.asyncio
async def test_tts_close_does_not_close_shared_process_guard(tmp_path: Path):
    shared_guard = WindowsProcessGuard(workspace_root=tmp_path)
    tts = TextToSpeech(process_guard=shared_guard)
    if sys.platform == "win32":
        tts._ensure_job_object()
    tts.close()
    assert not shared_guard.is_closed
    shared_guard.close()


@pytest.mark.asyncio
async def test_tts_sapi_delegates_to_process_guard_with_env_voice_no_interpolation(tmp_path: Path, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("Windows-specific test")

    captured = {}

    class SpyGuard(WindowsProcessGuard):
        async def run_command(self, executable, args, **kwargs):
            captured["executable"] = executable
            captured["args"] = args
            captured["kwargs"] = kwargs
            return ProcessResult(exit_code=0, stdout="", stderr="", duration_ms=1.0)

    guard = SpyGuard(workspace_root=tmp_path)
    tts = TextToSpeech(process_guard=guard, voice="Bad'; Invoke-Expression 'pwned")
    await tts._speak_windows_sapi("Hello")

    assert captured["executable"] == "powershell.exe"
    assert "Invoke-Expression" not in " ".join(captured["args"])
    assert "$env:CAELUS_TTS_VOICE" in " ".join(captured["args"])
    assert captured["kwargs"]["env_override"]["CAELUS_TTS_VOICE"] == "Bad'; Invoke-Expression 'pwned"
    guard.close()
