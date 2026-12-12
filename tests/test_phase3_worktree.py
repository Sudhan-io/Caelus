"""Tests for Phase 3 git worktree isolation & slug validation."""

import subprocess
from pathlib import Path

import pytest

from caelus.tools.worktree import cleanup_worktree, create_worktree, validate_worktree_slug


def test_validate_worktree_slug_rejects_traversal_and_flags():
    assert validate_worktree_slug("feat-123_ok") == "feat-123_ok"
    for bad in ["", "../escape", "a/b", "a\\b", "-force", "CON", "NUL.txt", "trail.", "a:b"]:
        with pytest.raises(ValueError):
            validate_worktree_slug(bad)


@pytest.mark.asyncio
async def test_create_and_cleanup_git_worktree(tmp_path: Path):
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@caelus.local"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Caelus Test"], cwd=tmp_path, check=True)
    (tmp_path / "README.md").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)

    info = await create_worktree(tmp_path, "iso-fix")
    assert info.worktree_path.is_dir()
    assert ".worktrees" in str(info.worktree_path)
    assert (info.worktree_path / "README.md").is_file()

    assert await cleanup_worktree(tmp_path, "iso-fix") is True
    assert not info.worktree_path.exists()
