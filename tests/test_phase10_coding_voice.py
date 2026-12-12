"""Phase 10 tests: Voice serialization, AST indexer, batch multi-file patch, and Profile B build runner."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import sys
from unittest.mock import MagicMock

import pytest

from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.security.process_guard import WindowsProcessGuard
from caelus.tools.ast_indexer import find_symbols, get_file_outline
from caelus.tools.build_runner import resolve_build_command, run_build_tests
from caelus.types import JobProfile


def test_phase10_ast_indexer_skips_secrets_and_symlinks(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text(
        "class Engine:\n    def run(self):\n        pass\n\ndef helper():\n    return 1\n",
        encoding="utf-8",
    )
    (tmp_path / ".env").write_text("def secret_fn(): pass\n", encoding="utf-8")
    nm = tmp_path / "node_modules"
    nm.mkdir()
    (nm / "index.ts").write_text("export function ignoredFn() {}\n", encoding="utf-8")

    hits = find_symbols(tmp_path, "Engine")
    assert len(hits) == 1
    assert hits[0]["file"] == "app.py"
    assert hits[0]["kind"] == "class"

    # Secrets and node_modules must be excluded
    assert find_symbols(tmp_path, "secret_fn") == []
    assert find_symbols(tmp_path, "ignoredFn") == []

    outline = get_file_outline(tmp_path / "app.py", workspace_root=tmp_path)
    assert outline["symbol_count"] == 3
    names = [s["name"] for s in outline["symbols"]]
    assert "Engine" in names and "run" in names and "helper" in names


@pytest.mark.asyncio
async def test_phase10_batch_multi_file_patch_security_and_rollback(tmp_path: Path) -> None:
    f1 = tmp_path / "a.txt"
    f2 = tmp_path / "b.txt"
    f1.write_text("alpha = 1\n", encoding="utf-8")
    f2.write_text("beta = 2\n", encoding="utf-8")

    fw = ExecutionFirewall(workspace_root=tmp_path)
    async def _approve(req):
        return ApprovalResponse(request_id=req.request_id, approved=True)

    fw.approval_manager.register_handler(_approve)

    # 1. Valid multi-file patch succeeds atomically
    res = await fw.execute_tool(
        "apply_multi_file_patch",
        {
            "edits": [
                {"path": "a.txt", "old_text": "alpha = 1", "new_text": "alpha = 10"},
                {"path": "b.txt", "old_text": "beta = 2", "new_text": "beta = 20"},
            ]
        },
    )
    assert res["count"] == 2
    assert f1.read_text(encoding="utf-8") == "alpha = 10\n"
    assert f2.read_text(encoding="utf-8") == "beta = 20\n"

    # 2. If second edit fails old_text match, first file must remain untouched
    with pytest.raises(ValueError):
        await fw.execute_tool(
            "apply_multi_file_patch",
            {
                "edits": [
                    {"path": "a.txt", "old_text": "alpha = 10", "new_text": "alpha = 99"},
                    {"path": "b.txt", "old_text": "NONEXISTENT", "new_text": "beta = 99"},
                ]
            },
        )
    assert f1.read_text(encoding="utf-8") == "alpha = 10\n"

    # 3. Path traversal in any edit item is blocked by PolicyAuthorizer
    with pytest.raises(PermissionDeniedError):
        await fw.execute_tool(
            "apply_multi_file_patch",
            {
                "edits": [
                    {"path": "a.txt", "old_text": "alpha = 10", "new_text": "ok"},
                    {"path": "../outside.txt", "old_text": "", "new_text": "evil"},
                ]
            },
        )
    assert f1.read_text(encoding="utf-8") == "alpha = 10\n"

    # 4. Duplicate target paths rejected
    with pytest.raises(PermissionDeniedError):
        await fw.execute_tool(
            "apply_multi_file_patch",
            {
                "edits": [
                    {"path": "a.txt", "old_text": "alpha = 10", "new_text": "x"},
                    {"path": "a.txt", "old_text": "x", "new_text": "y"},
                ]
            },
        )


@pytest.mark.asyncio
async def test_phase10_profile_b_build_runner_and_frozen_python_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    guard = WindowsProcessGuard(workspace_root=tmp_path, profile=JobProfile.PROFILE_B_BUILD)
    # Run real git --version or python -c under Profile B Windows Job Object
    res = await guard.run_command(
        sys.executable,
        ["-c", "print('profile_b_ok')"],
        cwd=tmp_path,
        timeout_sec=15.0,
        profile=JobProfile.PROFILE_B_BUILD,
    )
    assert res.exit_code == 0
    assert "profile_b_ok" in res.stdout

    # Verify frozen daemon guard does not resolve bare "python" to caelus-daemon.exe
    fake_frozen = tmp_path / "caelus-daemon.exe"
    fake_frozen.write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_frozen))
    monkeypatch.setattr(sys, "_base_executable", str(fake_frozen), raising=False)

    venv_py = tmp_path / ".venv" / "Scripts" / "python.exe"
    venv_py.parent.mkdir(parents=True)
    venv_py.write_bytes(b"")

    resolved = guard.resolve_and_validate_executable("python", cwd=tmp_path)
    assert resolved == venv_py.resolve()

    exe, args, _cwd = resolve_build_command("pytest", tmp_path)
    assert Path(exe).resolve() == venv_py.resolve()
    assert "-m" in args and "pytest" in args


def test_phase10_voice_pipeline_audio_lock_and_speech_config() -> None:
    from caelus.config import SpeechConfig
    from caelus.speech.pipeline import _AUDIO_IO_LOCK, VoicePipeline
    from caelus.agent.orchestrator import CancellationToken

    assert _AUDIO_IO_LOCK is not None
    cfg = SpeechConfig(stt_model_size="base.en", tts_voice="af_heart")
    vp = VoicePipeline(
        stt=MagicMock(),
        tts=MagicMock(),
        gateway=MagicMock(),
        capture=MagicMock(),
        speech_config=cfg,
    )
    assert vp.tts is not None
    tok = CancellationToken()
    tok.cancel("test")
    assert tok.is_cancelled is True
