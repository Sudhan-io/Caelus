"""Sandboxed native ripgrep (rg.exe) wrapper with WindowsPathGuard containment."""

from __future__ import annotations

import asyncio
import os
import shutil
import json
import stat
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from caelus.protocols import CaelusError
from caelus.security.path_guard import PROTECTED_DIRECTORY_NAMES, WindowsPathGuard
from caelus.security.process_guard import WindowsProcessGuard, _is_in_trusted_system_dirs
from caelus.types import JobProfile

_SECRET_EXCLUDES: tuple[str, ...] = (
    "!.caelus/**",
    "!.secrets/**",
    "!.credentials/**",
    "!.pki/**",
    "!.git/**",
    "!.ssh/**",
    "!.gnupg/**",
    "!.gpg/**",
    "!.aws/**",
    "!.azure/**",
    "!.gcp/**",
    "!.kube/**",
    "!.docker/**",
    "!.vault/**",
    "!.env",
    "!.env.*",
    "!*.env",
    "!*.key",
    "!*.pem",
    "!*.pkcs12",
    "!*.pfx",
    "!*.p12",
    "!*.kdbx",
    "!*.keystore",
    "!*.jks",
    "!master.key",
    "!*master*key*",
    "!*id_rsa*",
    "!*id_ed25519*",
    "!*id_ecdsa*",
    "!*id_dsa*",
    "!*credential*",
    "!*service_account*",
    "!*service-account*",
    "!audit.db",
    "!audit.key",
    "!audit_ledger.db",
    "!audit_secrets",
    "!audit_secrets.*",
    "!secrets",
    "!secrets.*",
    "!htpasswd",
)


def _validate_glob_arg(glob_val: str) -> str:
    if "\x00" in glob_val or "\n" in glob_val or "\r" in glob_val:
        raise ValueError("Glob pattern contains prohibited control characters.")
    return glob_val


def find_rg_executable(workspace_root: Optional[Path] = None) -> Path:
    """Locate the bundled native ripgrep binary (`rg-x86_64-pc-windows-msvc.exe` / `rg`)."""
    repo_root = Path(__file__).resolve().parents[3]
    candidates = [
        Path(sys.executable).resolve().parent / "rg.exe",
        repo_root / "desktop" / "src-tauri" / "binaries" / "rg-x86_64-pc-windows-msvc.exe",
        repo_root / "desktop" / "src-tauri" / "binaries" / "rg.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()

    in_path = shutil.which("rg")
    if in_path:
        cand = Path(in_path).resolve()
        if _is_in_trusted_system_dirs(cand, workspace_root=workspace_root):
            return cand

    raise CaelusError(
        "Bundled ripgrep binary not found. Expected desktop/src-tauri/binaries/rg-x86_64-pc-windows-msvc.exe."
    )


def _make_rg_guard(workspace_root: Path, rg_path: Path) -> WindowsProcessGuard:
    return WindowsProcessGuard(
        workspace_root=workspace_root,
        allowlist={rg_path.name.lower(), str(rg_path)},
        trusted_dirs=[rg_path.parent],
        profile=JobProfile.PROFILE_A_TOOL,
    )


async def rg_search(
    pattern: str,
    workspace_root: Path,
    path: Optional[str] = None,
    glob_filter: Optional[str] = None,
    case_insensitive: bool = False,
    fixed_strings: bool = False,
    max_results: int = 100,
    timeout_sec: float = 15.0,
) -> List[Dict[str, Any]]:
    """Run sandboxed `rg --json --no-follow` and post-filter hits through WindowsPathGuard."""
    if not pattern:
        raise ValueError("Search pattern must not be empty.")
    if "\x00" in pattern:
        raise ValueError("Search pattern contains prohibited NUL byte.")
    if max_results <= 0:
        return []

    path_guard = WindowsPathGuard(workspace_root=workspace_root)
    if not path_guard.workspace_root.is_dir():
        raise CaelusError(f"Workspace directory does not exist: {path_guard.workspace_root}")
    target_path = path_guard.authorize_path(path or ".", mode="read")

    rg_exe = find_rg_executable(workspace_root=path_guard.workspace_root)
    proc_guard = _make_rg_guard(path_guard.workspace_root, rg_exe)

    args: List[str] = ["--json", "--no-follow", "--line-number", "--color", "never"]
    if case_insensitive:
        args.append("--ignore-case")
    if fixed_strings:
        args.append("--fixed-strings")
    # Place user glob_filter BEFORE _SECRET_EXCLUDES so trailing '!' rules always win in ripgrep
    if glob_filter:
        args.extend(["--glob", _validate_glob_arg(glob_filter)])
    for excl in _SECRET_EXCLUDES:
        args.extend(["--glob", excl])
    args.extend(["--max-count", str(max(1, min(max_results, 500)))])
    args.extend(["--", pattern, str(target_path)])

    try:
        res = await proc_guard.run_command(
            executable=str(rg_exe),
            args=args,
            cwd=path_guard.workspace_root,
            timeout_sec=timeout_sec,
        )
    finally:
        proc_guard.close()

    if res.timed_out:
        raise CaelusError(f"ripgrep search timed out after {timeout_sec:.1f}s.")
    # rg returns exit code 0 on matches, 1 on zero matches, >=2 on error
    if res.exit_code not in (0, 1):
        raise CaelusError(f"ripgrep search failed (exit {res.exit_code}): {res.stderr.strip()}")

    raw_lines = res.stdout.splitlines()
    if res.truncated and raw_lines:
        # Discard truncation notice and partial JSON line cut at cap
        if raw_lines[-1].startswith("[Output truncated"):
            raw_lines = raw_lines[:-1]
        if raw_lines:
            raw_lines = raw_lines[:-1]

    matches: List[Dict[str, Any]] = []
    for raw_line in raw_lines:
        if not raw_line.strip():
            continue
        try:
            evt = json.loads(raw_line)
        except Exception:
            continue
        if evt.get("type") != "match":
            continue
        data = evt.get("data", {})
        file_str = (data.get("path") or {}).get("text")
        if not file_str:
            continue
        candidate = Path(file_str)
        if not candidate.is_absolute():
            candidate = path_guard.workspace_root / candidate
        if not path_guard.is_safe_path(str(candidate), mode="read"):
            continue
        try:
            rel_path = str(candidate.resolve().relative_to(path_guard.workspace_root)).replace("\\", "/")
        except Exception:
            rel_path = str(candidate).replace("\\", "/")
        line_text = ((data.get("lines") or {}).get("text") or "").rstrip("\r\n")
        matches.append(
            {
                "file": rel_path,
                "line": data.get("line_number"),
                "text": line_text,
            }
        )
        if len(matches) >= max_results:
            break

    return matches


_BUILD_CACHE_EXCLUDES: tuple[str, ...] = (
    "!node_modules/**",
    "!target/**",
    "!.venv/**",
    "!venv/**",
    "!dist/**",
    "!build/**",
    "!__pycache__/**",
)

_FALLBACK_PRUNE_DIRS: frozenset[str] = frozenset({
    "node_modules",
    "target",
    ".venv",
    "venv",
    "dist",
    "build",
    "__pycache__",
}) | PROTECTED_DIRECTORY_NAMES

_FALLBACK_SECRET_SUFFIXES: tuple[str, ...] = (
    ".env",
    ".key",
    ".pem",
    ".pkcs12",
    ".pfx",
    ".p12",
    ".kdbx",
    ".keystore",
    ".jks",
)


def _is_secret_filename(name: str) -> bool:
    low = name.lower()
    if low == ".env" or low.startswith(".env."):
        return True
    if low.endswith(_FALLBACK_SECRET_SUFFIXES):
        return True
    if any(tok in low for tok in ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa", "credential", "service_account", "service-account")):
        return True
    if low in ("master.key", "audit.db", "audit.key", "audit_ledger.db", "audit_secrets", "secrets", "htpasswd"):
        return True
    if low.startswith(("audit_secrets.", "secrets.")):
        return True
    return False


async def rg_glob_files(
    workspace_root: Path,
    pattern: Optional[str] = None,
    path: Optional[str] = None,
    max_results: int = 500,
    timeout_sec: float = 10.0,
    exclude_build_dirs: bool = False,
) -> List[str]:
    """List files via sandboxed `rg --files --no-follow` with secret exclusion and PathGuard filtering."""
    if max_results <= 0:
        return []

    path_guard = WindowsPathGuard(workspace_root=workspace_root)
    if not path_guard.workspace_root.is_dir():
        raise CaelusError(f"Workspace directory does not exist: {path_guard.workspace_root}")
    target_path = path_guard.authorize_path(path or ".", mode="read")

    rg_exe = find_rg_executable(workspace_root=path_guard.workspace_root)
    proc_guard = _make_rg_guard(path_guard.workspace_root, rg_exe)

    args: List[str] = ["--files", "--no-follow", "--color", "never"]
    # Place user pattern BEFORE _SECRET_EXCLUDES so trailing '!' exclusions cannot be overridden
    if pattern:
        args.extend(["--glob", _validate_glob_arg(pattern)])
    if exclude_build_dirs:
        for excl in _BUILD_CACHE_EXCLUDES:
            args.extend(["--glob", excl])
    for excl in _SECRET_EXCLUDES:
        args.extend(["--glob", excl])
    args.extend(["--", str(target_path)])

    try:
        res = await proc_guard.run_command(
            executable=str(rg_exe),
            args=args,
            cwd=path_guard.workspace_root,
            timeout_sec=timeout_sec,
        )
    finally:
        proc_guard.close()

    if res.timed_out:
        raise CaelusError(f"ripgrep file listing timed out after {timeout_sec:.1f}s.")
    if res.exit_code not in (0, 1):
        raise CaelusError(f"ripgrep file listing failed (exit {res.exit_code}): {res.stderr.strip()}")

    raw_lines = res.stdout.splitlines()
    if res.truncated and raw_lines:
        if raw_lines[-1].startswith("[Output truncated"):
            raw_lines = raw_lines[:-1]
        # Drop the partial filename cut across the 64 KB cap boundary
        if raw_lines:
            raw_lines = raw_lines[:-1]

    files: List[str] = []
    for raw_line in raw_lines:
        item = raw_line.strip()
        if not item:
            continue
        candidate = Path(item)
        if not candidate.is_absolute():
            candidate = path_guard.workspace_root / candidate
        try:
            if not candidate.is_file():
                continue
        except OSError:
            continue
        if not path_guard.is_safe_path(str(candidate), mode="read"):
            continue
        try:
            resolved_cand = candidate.resolve()
            cand_s = str(resolved_cand)
            root_s = str(path_guard.workspace_root)
            if cand_s.startswith("\\\\?\\"):
                cand_s = cand_s[4:]
            if root_s.startswith("\\\\?\\"):
                root_s = root_s[4:]
            rel_path = str(Path(cand_s).relative_to(Path(root_s))).replace("\\", "/")
        except Exception:
            continue
        files.append(rel_path)
        if len(files) >= max_results:
            break

    return files


def _is_reparse_or_unsafe(path_guard: WindowsPathGuard, dir_path: Path) -> bool:
    try:
        st = os.lstat(dir_path)
        attrs = getattr(st, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400):
            return True
    except OSError:
        return True
    return not path_guard.is_safe_path(str(dir_path), mode="read")


async def list_workspace_files_safe(
    workspace_root: Path,
    max_results: int = 1000,
    timeout_sec: float = 5.0,
) -> List[str]:
    """List workspace files for FileIndex using sandboxed rg with bounded os.walk fallback."""
    try:
        return await rg_glob_files(
            workspace_root=workspace_root,
            max_results=max_results,
            timeout_sec=timeout_sec,
            exclude_build_dirs=True,
        )
    except CaelusError as exc:
        if "timed out" in str(exc).lower():
            raise
        path_guard = WindowsPathGuard(workspace_root=workspace_root)
        root = path_guard.workspace_root
        if not root.is_dir():
            return []

        def _walk_sync() -> List[str]:
            deadline = time.monotonic() + timeout_sec
            collected: List[str] = []
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                if time.monotonic() >= deadline:
                    break
                safe_dirs: List[str] = []
                for d in sorted(dirnames):
                    if d.lower() in _FALLBACK_PRUNE_DIRS or d.startswith("."):
                        continue
                    if _is_reparse_or_unsafe(path_guard, Path(dirpath) / d):
                        continue
                    safe_dirs.append(d)
                dirnames[:] = safe_dirs
                for fname in sorted(filenames):
                    if time.monotonic() >= deadline:
                        return collected
                    if _is_secret_filename(fname):
                        continue
                    candidate = Path(dirpath) / fname
                    if not path_guard.is_safe_path(str(candidate), mode="read"):
                        continue
                    try:
                        rel = str(candidate.resolve().relative_to(root)).replace("\\", "/")
                    except Exception:
                        continue
                    collected.append(rel)
                    if len(collected) >= max_results:
                        return collected
            return collected

        return await asyncio.wait_for(asyncio.to_thread(_walk_sync), timeout=timeout_sec + 0.5)
