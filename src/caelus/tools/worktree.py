"""Sandboxed git worktree isolation helper using WindowsProcessGuard Profile B."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from caelus.protocols import CaelusError
from caelus.security.path_guard import WindowsPathGuard
from caelus.security.process_guard import WindowsProcessGuard
from caelus.types import JobProfile

_VALID_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_DOS_DEVICE_RE = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?$", re.IGNORECASE)


@dataclass(frozen=True)
class WorktreeInfo:
    """Metadata for an active isolated git worktree."""
    slug: str
    worktree_path: Path
    branch_name: str


def validate_worktree_slug(slug: str) -> str:
    """Validates a worktree slug against traversal, git flag injection, and Windows reserved names."""
    clean = (slug or "").strip()
    if not clean:
        raise ValueError("Worktree slug cannot be empty.")
    if ".." in clean or "/" in clean or "\\" in clean or ":" in clean or "\x00" in clean:
        raise ValueError(f"Invalid worktree slug '{slug}': contains forbidden path characters.")
    if clean.startswith("-") or clean.endswith(".") or clean.endswith(" "):
        raise ValueError(f"Invalid worktree slug '{slug}': forbidden leading/trailing character.")
    if _DOS_DEVICE_RE.match(clean):
        raise ValueError(f"Invalid worktree slug '{slug}': reserved Windows device name.")
    if not _VALID_SLUG_RE.match(clean):
        raise ValueError(f"Invalid worktree slug '{slug}': must match [a-zA-Z0-9][a-zA-Z0-9._-]{{0,63}}.")
    return clean


def _find_git_executable() -> Path:
    found = shutil.which("git")
    if not found:
        raise CaelusError("Git executable not found in PATH.")
    return Path(found).resolve()


def _make_git_guard(repo_root: Path, git_exe: Path) -> WindowsProcessGuard:
    return WindowsProcessGuard(
        workspace_root=repo_root,
        allowlist={git_exe.name.lower(), str(git_exe), "git", "git.exe"},
        trusted_dirs=[git_exe.parent],
        profile=JobProfile.PROFILE_B_BUILD,
    )


async def create_worktree(
    repo_root: Path,
    slug: str,
    branch_name: Optional[str] = None,
    base_ref: str = "HEAD",
) -> WorktreeInfo:
    """Creates an isolated git worktree under `<repo_root>/.worktrees/<slug>`."""
    clean_slug = validate_worktree_slug(slug)
    guard_path = WindowsPathGuard(workspace_root=repo_root)
    worktrees_root = guard_path.authorize_path(str(repo_root / ".worktrees"), mode="write")
    worktrees_root.mkdir(parents=True, exist_ok=True)
    wt_path = guard_path.authorize_path(str(worktrees_root / clean_slug), mode="write")

    branch = validate_worktree_slug(branch_name) if branch_name else f"caelus-wt-{clean_slug}"
    git_exe = _find_git_executable()
    proc_guard = _make_git_guard(guard_path.workspace_root, git_exe)
    try:
        res = await proc_guard.run_command(
            executable=str(git_exe),
            args=["worktree", "add", "-b", branch, "--", str(wt_path), base_ref],
            cwd=guard_path.workspace_root,
            timeout_sec=30.0,
        )
    finally:
        proc_guard.close()

    if res.timed_out or res.exit_code != 0:
        raise CaelusError(f"Failed creating git worktree '{clean_slug}': {res.stderr.strip() or res.stdout.strip()}")
    return WorktreeInfo(slug=clean_slug, worktree_path=wt_path, branch_name=branch)


async def cleanup_worktree(repo_root: Path, slug: str, force: bool = True) -> bool:
    """Removes an isolated git worktree under `<repo_root>/.worktrees/<slug>`."""
    clean_slug = validate_worktree_slug(slug)
    guard_path = WindowsPathGuard(workspace_root=repo_root)
    wt_path = guard_path.authorize_path(str(repo_root / ".worktrees" / clean_slug), mode="write")
    if not wt_path.exists():
        return False

    git_exe = _find_git_executable()
    proc_guard = _make_git_guard(guard_path.workspace_root, git_exe)
    args = ["worktree", "remove"]
    if force:
        args.append("--force")
    args.extend(["--", str(wt_path)])
    try:
        res = await proc_guard.run_command(
            executable=str(git_exe),
            args=args,
            cwd=guard_path.workspace_root,
            timeout_sec=30.0,
        )
    finally:
        proc_guard.close()

    if res.timed_out or res.exit_code != 0:
        raise CaelusError(f"Failed removing git worktree '{clean_slug}': {res.stderr.strip() or res.stdout.strip()}")
    return True
