"""Offline tests verifying NSIS packaging metadata, caelus.spec, and build_release.ps1."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = REPO_ROOT / "caelus.spec"
BUILD_SCRIPT = REPO_ROOT / "scripts" / "build_release.ps1"
TAURI_CONF = REPO_ROOT / "desktop" / "src-tauri" / "tauri.conf.json"
NSIS_HOOKS = REPO_ROOT / "desktop" / "src-tauri" / "nsis" / "installerHooks.nsi"
CONFLICT_MARKERS = ("<<<<<<<", "=======", ">>>>>>>")


def _assigned_calls(tree: ast.Module) -> dict[str, ast.Call]:
    calls: dict[str, ast.Call] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    calls[target.id] = node.value
    return calls


def _kwarg_literal(call: ast.Call, name: str):
    for kw in call.keywords:
        if kw.arg == name:
            return ast.literal_eval(kw.value)
    return None


def _call_name(call: ast.Call) -> str | None:
    return call.func.id if isinstance(call.func, ast.Name) else None


def test_caelus_spec_prunes_legacy_gui_and_defines_cli_and_daemon() -> None:
    source = SPEC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SPEC_PATH))

    assert "src/caelus/app.py" not in source
    assert "caelus.app" not in source
    assert "Caelus.exe" not in source

    calls = _assigned_calls(tree)
    assert "a_gui" not in calls
    assert "pyz_gui" not in calls
    assert "exe_gui" not in calls

    assert _call_name(calls["a_cli"]) == "Analysis"
    assert ast.literal_eval(calls["a_cli"].args[0]) == ["src/caelus/cli.py"]
    assert _call_name(calls["exe_cli"]) == "EXE"
    assert _kwarg_literal(calls["exe_cli"], "name") == "caelus"
    assert _kwarg_literal(calls["exe_cli"], "console") is True
    assert _kwarg_literal(calls["exe_cli"], "exclude_binaries") is None

    assert _call_name(calls["a_daemon"]) == "Analysis"
    assert ast.literal_eval(calls["a_daemon"].args[0]) == ["scripts/daemon_entry.py"]
    assert _call_name(calls["exe_daemon"]) == "EXE"
    assert _kwarg_literal(calls["exe_daemon"], "name") == "caelus-daemon"
    assert _kwarg_literal(calls["exe_daemon"], "console") is False
    assert _kwarg_literal(calls["exe_daemon"], "exclude_binaries") is True
    assert _call_name(calls["coll_daemon"]) == "COLLECT"
    assert _kwarg_literal(calls["coll_daemon"], "name") == "caelus-daemon"


def _extract_string_literals(node: ast.AST) -> set[str]:
    return {
        n.value
        for n in ast.walk(node)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }


def _assigned_exprs(tree: ast.Module) -> dict[str, ast.AST]:
    exprs: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    exprs[target.id] = node.value
    return exprs


def test_caelus_spec_excludes_bloat_from_cli_and_daemon() -> None:
    source = SPEC_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(SPEC_PATH))
    calls = _assigned_calls(tree)
    exprs = _assigned_exprs(tree)

    common_excludes = _extract_string_literals(exprs["COMMON_EXCLUDES"])
    cli_excludes = _extract_string_literals(exprs["CLI_EXCLUDES"]) | common_excludes

    for pkg in ("torch", "tensorflow", "numba", "llvmlite", "scipy", "cv2", "playwright", "pytest", "matplotlib"):
        assert pkg in common_excludes, f"{pkg} missing from COMMON_EXCLUDES"

    for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "kokoro_onnx", "sounddevice", "soundfile", "numpy", "av"):
        assert pkg in cli_excludes, f"{pkg} missing from CLI_EXCLUDES"
        assert pkg not in common_excludes, f"daemon runtime dep {pkg} must not be excluded from COMMON_EXCLUDES"

    cli_kw = {kw.arg: kw.value for kw in calls["a_cli"].keywords}
    assert isinstance(cli_kw["excludes"], ast.Name) and cli_kw["excludes"].id == "CLI_EXCLUDES"
    assert isinstance(cli_kw["binaries"], ast.List) and cli_kw["binaries"].elts == []
    assert isinstance(cli_kw["datas"], ast.Name) and cli_kw["datas"].id == "project_datas"

    daemon_kw = {kw.arg: kw.value for kw in calls["a_daemon"].keywords}
    assert isinstance(daemon_kw["excludes"], ast.Name) and daemon_kw["excludes"].id == "COMMON_EXCLUDES"


def test_build_release_script_has_no_conflicts_and_stages_both_resources() -> None:
    script = BUILD_SCRIPT.read_text(encoding="utf-8")
    for marker in CONFLICT_MARKERS:
        assert marker not in script

    assert r".venv\Scripts\python.exe" in script
    assert "-m PyInstaller --clean --noconfirm" in script
    assert "py -3 -m PyInstaller" not in script
    assert "\n        python -m PyInstaller" not in script
    assert "Get-Command pyinstaller" not in script
    assert r"dist\caelus-daemon" in script
    assert r"desktop\src-tauri\caelus-daemon" in script
    assert r"dist\caelus.exe" in script
    assert r"desktop\src-tauri\caelus.exe" in script
    assert "Test-BundleArtifacts -Paths $ExpectedArtifacts" in script
    assert "--config $TauriOverride" in script
    assert '"caelus-daemon":"caelus-daemon"' in script
    assert '"caelus.exe":"caelus.exe"' in script


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell required")
def test_build_release_dry_run_lists_all_four_artifacts() -> None:
    proc = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-File",
            str(BUILD_SCRIPT),
            "-DryRun",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"
    out = proc.stdout
    for expected in (
        "rg-x86_64-pc-windows-msvc.exe",
        "caelus-sandbox-x86_64-pc-windows-msvc.exe",
        r"caelus-daemon\caelus-daemon.exe",
        r"desktop\src-tauri\caelus.exe",
    ):
        assert expected in out


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell required")
def test_get_expected_bundle_artifacts_skips_null_external_bin(tmp_path: Path) -> None:
    conf_dir = tmp_path / "desktop" / "src-tauri"
    conf_dir.mkdir(parents=True)
    (conf_dir / "tauri.conf.json").write_text(json.dumps({"bundle": {}}), encoding="utf-8")

    # Extract only the function definition so we can test it without running the build script.
    ps_cmd = (
        f"$tokens = $null; $errors = $null; "
        f"$ast = [System.Management.Automation.Language.Parser]::ParseFile('{BUILD_SCRIPT}', [ref]$tokens, [ref]$errors); "
        f"if ($errors.Count -gt 0) {{ throw ($errors -join '; ') }}; "
        f"$fn = $ast.Find({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Get-ExpectedBundleArtifacts' }}, $true); "
        f"Invoke-Expression $fn.Extent.Text; "
        f"Get-ExpectedBundleArtifacts -Root '{tmp_path}' | ConvertTo-Json -Compress"
    )
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}"
    paths = json.loads(proc.stdout)
    assert isinstance(paths, list)
    assert len(paths) == 2
    assert all("x86_64-pc-windows-msvc" not in p for p in paths)
    assert paths[0].endswith(r"caelus-daemon\caelus-daemon.exe")
    assert paths[1].endswith(r"desktop\src-tauri\caelus.exe")


def test_tauri_conf_and_nsis_hooks_match_bundle_targets() -> None:
    conf = json.loads(TAURI_CONF.read_text(encoding="utf-8"))
    assert conf["bundle"]["targets"] == ["nsis"]

    hooks = NSIS_HOOKS.read_text(encoding="utf-8")
    assert "caelus-daemon.exe" in hooks
    assert "caelus.exe" in hooks
