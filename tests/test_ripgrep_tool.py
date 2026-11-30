"""Tests for Phase 0.3 bundled ripgrep (rg.exe) wrapper and PathGuard secret exclusions."""

from pathlib import Path
import pytest

from caelus.security.path_guard import PathSecurityViolationError
from caelus.tools.ripgrep import find_rg_executable, rg_glob_files, rg_search


def test_find_rg_executable_resolves_bundled_binary():
    rg_exe = find_rg_executable()
    assert rg_exe.is_file()
    assert "rg" in rg_exe.name.lower()


@pytest.mark.asyncio
async def test_rg_search_finds_safe_matches_and_blocks_glob_bypass(tmp_path: Path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "hello.py").write_text("TOKEN_MARKER = 'safe_code_hit'\n", encoding="utf-8")
    (tmp_path / ".env").write_text("TOKEN_MARKER = 'secret_env_leak'\n", encoding="utf-8")
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "id_rsa").write_text("TOKEN_MARKER = 'secret_key_leak'\n", encoding="utf-8")
    (tmp_path / "secrets.json").write_text('{"k": "TOKEN_MARKER"}\n', encoding="utf-8")
    (tmp_path / "secrets.txt").write_text("TOKEN_MARKER = 'secret_txt_leak'\n", encoding="utf-8")
    (tmp_path / "aws_credentials.ini").write_text("TOKEN_MARKER = 'secret_cred'\n", encoding="utf-8")

    # Even permissive user glob_filter must never override secret exclusions
    for gf in (None, "*", "*.txt", "*.json", "*.ini"):
        hits = await rg_search("TOKEN_MARKER", workspace_root=tmp_path, glob_filter=gf)
        files = {h["file"] for h in hits}
        assert "secrets.json" not in files
        assert "secrets.txt" not in files
        assert "aws_credentials.ini" not in files
        assert ".env" not in files
        assert ".ssh/id_rsa" not in files

    hits = await rg_search("TOKEN_MARKER", workspace_root=tmp_path)
    assert {h["file"] for h in hits} == {"src/hello.py"}
    assert hits[0]["line"] == 1
    assert "safe_code_hit" in hits[0]["text"]


@pytest.mark.asyncio
async def test_rg_glob_files_handles_secret_exclusions_truncation_and_zero_max(tmp_path: Path):
    (tmp_path / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / ".env.local").write_text("SECRET=1\n", encoding="utf-8")
    (tmp_path / "secrets.txt").write_text("SECRET=2\n", encoding="utf-8")

    assert await rg_glob_files(workspace_root=tmp_path, max_results=0) == []
    assert await rg_search("x", workspace_root=tmp_path, max_results=0) == []

    files = await rg_glob_files(workspace_root=tmp_path, pattern="*.py")
    assert files == ["app.py"]

    all_files = await rg_glob_files(workspace_root=tmp_path)
    assert "app.py" in all_files
    assert ".env.local" not in all_files
    assert "secrets.txt" not in all_files

    with pytest.raises(PathSecurityViolationError):
        await rg_search("x", workspace_root=tmp_path, path="..\\..\\Windows")


@pytest.mark.asyncio
async def test_rg_glob_files_drops_partial_path_on_truncation(tmp_path: Path):
    # Create enough deeply named files to overflow 64 KB stdout cap in caelus-sandbox
    sub = tmp_path / ("long_subdir_" + "a" * 60)
    sub.mkdir()
    for i in range(900):
        (sub / f"sample_module_with_long_name_{i:04d}.txt").write_text("ok", encoding="utf-8")

    listed = await rg_glob_files(workspace_root=tmp_path, max_results=2000)
    assert len(listed) > 100
    for rel in listed:
        assert (tmp_path / rel).is_file(), f"Returned truncated non-existent path: {rel}"
