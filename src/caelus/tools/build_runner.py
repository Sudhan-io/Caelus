"""Atomic Multi-File Patch (PR-COD-02) & Profile B Build Runner (PR-COD-03) for Caelus."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Dict, List, Optional, Tuple

from caelus.protocols import PermissionDeniedError
from caelus.types import JobProfile

ALLOWED_BUILD_ACTIONS = frozenset({
    "pytest",
    "cargo_test",
    "npm_test",
    "npm_build",
    "git_status",
    "git_diff",
    "run_python_script",
})


def _resolve_node_and_npm_cli() -> Tuple[str, str]:
    """Resolves node.exe + npm-cli.js directly to avoid Win32 CreateProcessW npm.cmd errors."""
    node_exe = shutil.which("node.exe") or shutil.which("node")
    if not node_exe:
        raise FileNotFoundError("node.exe could not be located on PATH.")
    node_path = Path(node_exe).resolve()
    candidates = [
        node_path.parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
        node_path.parent.parent / "node_modules" / "npm" / "bin" / "npm-cli.js",
    ]
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "npm" / "node_modules" / "npm" / "bin" / "npm-cli.js")
    for cand in candidates:
        if cand.is_file():
            return str(node_path), str(cand.resolve())
    raise FileNotFoundError("npm-cli.js could not be located alongside node.exe.")


def _resolve_workspace_python(workspace_root: Path) -> str:
    """Resolves a safe Python interpreter without falling into a frozen PyInstaller executable."""
    venv_py = workspace_root / ".venv" / "Scripts" / "python.exe"
    if venv_py.is_file() and not venv_py.is_symlink():
        return str(venv_py.resolve())
    if not getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve())
    for cand_name in ("python.exe", "python"):
        found = shutil.which(cand_name)
        if found:
            p = Path(found).resolve()
            if p.is_file():
                return str(p)
    raise FileNotFoundError("No standalone Python interpreter found for frozen daemon build runner.")


def resolve_build_command(action: str, workspace_root: Path, target: Optional[str] = None) -> Tuple[str, List[str], Path]:
    """Maps a structured build/test action enum to (executable, args, cwd)."""
    act = (action or "").strip().lower()
    if act not in ALLOWED_BUILD_ACTIONS:
        raise ValueError(
            f"Unsupported build action '{action}'. Allowed: {', '.join(sorted(ALLOWED_BUILD_ACTIONS))}"
        )

    ws = workspace_root.resolve()
    clean_target = (target or "").strip()
    if clean_target and any(ch in clean_target for ch in ("&", "|", ";", "`", "$", "\n", "\r")):
        raise PermissionDeniedError("Build target contains forbidden shell metacharacters.")

    if act == "pytest":
        py_exe = _resolve_workspace_python(ws)
        args = ["-m", "pytest", "-q"]
        if clean_target:
            args.append(clean_target)
        return py_exe, args, ws

    if act == "cargo_test":
        tauri_dir = ws / "desktop" / "src-tauri"
        cwd = tauri_dir if (tauri_dir / "Cargo.toml").is_file() and not (ws / "Cargo.toml").is_file() else ws
        args = ["test", "--workspace"]
        if clean_target:
            args.extend(["--", clean_target])
        return "cargo", args, cwd

    if act in ("npm_test", "npm_build"):
        desktop_dir = ws / "desktop"
        cwd = desktop_dir if (desktop_dir / "package.json").is_file() else ws
        node_exe, npm_cli = _resolve_node_and_npm_cli()
        sub = ["run", "build"] if act == "npm_build" else ["test"]
        return node_exe, [npm_cli, *sub], cwd

    if act == "run_python_script":
        if not clean_target:
            raise ValueError("run_python_script requires a workspace-relative .py file path in 'target'.")
        raw_target = Path(clean_target)
        candidate = (raw_target if raw_target.is_absolute() else (ws / raw_target)).resolve()
        try:
            candidate.relative_to(ws)
        except ValueError as exc:
            raise PermissionDeniedError(
                f"Script target escapes workspace root: '{clean_target}'"
            ) from exc
        if candidate.suffix.lower() != ".py":
            raise PermissionDeniedError(
                f"run_python_script only allows .py files: '{clean_target}'"
            )
        if not candidate.is_file():
            raise FileNotFoundError(f"Python script not found: '{candidate}'")
        py_exe = _resolve_workspace_python(ws)
        return py_exe, [str(candidate)], ws

    if act == "git_status":
        return "git", ["status", "--short"], ws

    return "git", ["diff", "--stat"], ws


async def run_build_tests(
    action: str,
    process_guard: Any,
    workspace_root: Path,
    target: Optional[str] = None,
    timeout_seconds: float = 120.0,
) -> Dict[str, Any]:
    """Executes a structured build/test action inside Windows Job Object Profile B."""
    exe, args, cwd = resolve_build_command(action, workspace_root, target=target)
    res = await process_guard.run_command(
        exe,
        args,
        cwd=cwd,
        timeout_sec=float(timeout_seconds),
        profile=JobProfile.PROFILE_B_BUILD,
    )
    return {
        "action": action,
        "cwd": str(cwd),
        "exit_code": res.exit_code,
        "timed_out": res.timed_out,
        "duration_ms": res.duration_ms,
        "stdout": res.stdout,
        "stderr": res.stderr,
    }


def validate_multi_file_edits(edits: Any, path_guard: Any) -> List[Tuple[Path, str, str]]:
    """Validates every edit target in `edits`, rejecting out-of-sandbox or duplicate targets."""
    if not isinstance(edits, list) or not edits:
        raise ValueError("'edits' must be a non-empty list of edit objects.")

    seen_paths: set[Path] = set()
    validated: List[Tuple[Path, str, str]] = []
    for idx, item in enumerate(edits):
        if not isinstance(item, dict):
            raise ValueError(f"Edit at index {idx} must be an object.")
        raw_path = str(item.get("path") or "").strip()
        if not raw_path:
            raise ValueError(f"Edit at index {idx} is missing 'path'.")
        old_text = str(item.get("old_text") if "old_text" in item else item.get("old_string", ""))
        new_text = str(item.get("new_text") if "new_text" in item else item.get("new_string", ""))
        auth_path = path_guard.authorize_path(raw_path, mode="write")
        resolved = auth_path.resolve()
        if resolved in seen_paths:
            raise ValueError(f"Duplicate target path in multi-file patch: '{resolved}'")
        seen_paths.add(resolved)
        validated.append((resolved, old_text, new_text))
    return validated


async def apply_multi_file_patch(
    edits: List[Dict[str, Any]],
    path_guard: Any,
    coding_tools: Any,
) -> Dict[str, Any]:
    """Applies multiple file edits atomically with pre-flight verification & full rollback."""
    validated = validate_multi_file_edits(edits, path_guard)
    originals: List[Tuple[Path, bool, str, str, str, str]] = []

    # Phase 1: Stage & verify all targets before modifying any file on disk
    for target_path, old_text, new_text in validated:
        existed = target_path.exists()
        if not existed:
            if old_text:
                raise FileNotFoundError(f"Target file '{target_path}' does not exist for replacement.")
            originals.append((target_path, False, "", new_text, "utf-8", "\n"))
        else:
            snap = await coding_tools.aread_file(target_path)
            content = snap.content
            snap_enc = getattr(snap, "encoding", "utf-8") or "utf-8"
            snap_nl = getattr(snap, "newline", "\n") or "\n"
            norm_old = old_text.replace("\r\n", "\n").replace("\n", snap_nl) if snap_nl != "\n" else old_text
            norm_new = new_text.replace("\r\n", "\n").replace("\n", snap_nl) if snap_nl != "\n" else new_text
            if norm_old:
                if norm_old not in content:
                    raise ValueError(f"Expected text not found in '{target_path}'.")
                updated = content.replace(norm_old, norm_new, 1)
            else:
                updated = norm_new
            originals.append((target_path, True, content, updated, snap_enc, snap_nl))

    # Phase 2: Commit writes with deterministic rollback if any write fails
    written: List[Tuple[Path, bool, str, str, str]] = []
    try:
        for target_path, existed, orig_content, new_content, snap_enc, snap_nl in originals:
            await coding_tools.awrite_file(str(target_path), new_content, encoding=snap_enc, newline=snap_nl)
            written.append((target_path, existed, orig_content, snap_enc, snap_nl))
    except Exception:
        for r_path, r_existed, r_orig, r_enc, r_nl in reversed(written):
            try:
                if r_existed:
                    await coding_tools.awrite_file(str(r_path), r_orig, encoding=r_enc, newline=r_nl)
                elif r_path.exists():
                    path_guard.delete_sandboxed_file(str(r_path))
            except Exception:
                pass
        raise

    return {
        "files_patched": [str(p) for p, _, _, _, _, _ in originals],
        "count": len(originals),
    }
