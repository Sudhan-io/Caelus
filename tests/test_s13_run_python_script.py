"""Unit tests for S13 run_python_script structured build runner action."""

from __future__ import annotations

from pathlib import Path

import pytest

from caelus.protocols import PermissionDeniedError
from caelus.security.process_guard import WindowsProcessGuard
from caelus.tools.build_runner import resolve_build_command, run_build_tests


def test_run_python_script_rejects_path_escape_and_non_py(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("print('escaped')\n", encoding="utf-8")
    txt = ws / "note.txt"
    txt.write_text("hello\n", encoding="utf-8")

    with pytest.raises(PermissionDeniedError):
        resolve_build_command("run_python_script", ws, target="../outside.py")

    with pytest.raises(PermissionDeniedError):
        resolve_build_command("run_python_script", ws, target=str(outside))

    with pytest.raises(PermissionDeniedError):
        resolve_build_command("run_python_script", ws, target="note.txt")

    with pytest.raises(PermissionDeniedError):
        resolve_build_command("run_python_script", ws, target="calc.py; whoami")


def test_run_python_script_requires_existing_target(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    with pytest.raises(ValueError):
        resolve_build_command("run_python_script", ws, target="")

    with pytest.raises(FileNotFoundError):
        resolve_build_command("run_python_script", ws, target="missing.py")


@pytest.mark.asyncio
async def test_run_python_script_executes_workspace_script(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    script = ws / "calc_sum.py"
    script.write_text("print(sum([1, 2, 3, 4]))\n", encoding="utf-8")

    guard = WindowsProcessGuard(workspace_root=ws)
    res = await run_build_tests(
        action="run_python_script",
        process_guard=guard,
        workspace_root=ws,
        target="calc_sum.py",
        timeout_seconds=15.0,
    )
    assert res["exit_code"] == 0
    assert res["timed_out"] is False
    assert "10" in res["stdout"]
