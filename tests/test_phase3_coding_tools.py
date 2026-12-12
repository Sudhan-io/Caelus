"""Tests for Phase 3: Handle-First Binary-Safe Coding Tools."""

from pathlib import Path

import pytest

from caelus.security.path_guard import PathSecurityViolationError, WindowsPathGuard
from caelus.tools.coding_tools import (
    BinaryFileError,
    HandleFirstCodingTools,
    StaleFileError,
)


def test_coding_tools_roundtrip_crlf_and_bom(tmp_path: Path):
    guard = WindowsPathGuard(workspace_root=tmp_path)
    tools = HandleFirstCodingTools(guard)

    target = tmp_path / "sample.py"
    target.write_bytes(b"\xef\xbb\xbfdef hello():\r\n    return 'world'\r\n")

    snap = tools.read_file(target)
    assert snap.encoding == "utf-8-sig"
    assert snap.has_bom is True
    assert snap.newline == "\r\n"

    res = tools.edit_file(
        target,
        old_string="return 'world'",
        new_string="return 'caelus'",
        expected_mtime=snap.mtime,
        expected_sha256=snap.sha256,
    )
    assert res.replacements == 1
    raw_after = target.read_bytes()
    assert raw_after.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in raw_after
    assert b"return 'caelus'" in raw_after

    # Undo restores original bytes
    assert tools.undo_last_edit(target) is True
    assert target.read_bytes() == b"\xef\xbb\xbfdef hello():\r\n    return 'world'\r\n"


def test_coding_tools_rejects_binary_and_stale_and_traversal(tmp_path: Path):
    guard = WindowsPathGuard(workspace_root=tmp_path)
    tools = HandleFirstCodingTools(guard)

    bin_file = tmp_path / "blob.bin"
    bin_file.write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    with pytest.raises(BinaryFileError):
        tools.read_file(bin_file)

    txt_file = tmp_path / "notes.txt"
    tools.write_file(txt_file, "line1\nline2\n")
    snap = tools.read_file(txt_file)
    tools.append_file(txt_file, "line3\n")

    with pytest.raises(StaleFileError):
        tools.edit_file(
            txt_file,
            old_string="line1",
            new_string="LINE1",
            expected_sha256=snap.sha256,
        )

    outside = tmp_path.parent / "outside_escape.txt"
    with pytest.raises(PathSecurityViolationError):
        tools.write_file(outside, "nope")


def test_coding_tools_utf16be_and_invalid_binary_and_relative_cwd(tmp_path: Path, monkeypatch):
    guard = WindowsPathGuard(workspace_root=tmp_path)
    tools = HandleFirstCodingTools(guard)

    # UTF-16BE BOM preservation
    be_file = tmp_path / "be.txt"
    be_file.write_bytes(b"\xfe\xff" + "hello world\r\n".encode("utf-16-be"))
    snap = tools.read_file(be_file)
    assert snap.encoding == "utf-16-be-bom"
    tools.edit_file(be_file, old_string="world", new_string="caelus", expected_sha256=snap.sha256)
    raw_be = be_file.read_bytes()
    assert raw_be.startswith(b"\xfe\xff")
    assert raw_be[2:].decode("utf-16-be") == "hello caelus\r\n"

    # NUL-free invalid cp1252 bytes rejected as BinaryFileError
    bad_bin = tmp_path / "bad.bin"
    bad_bin.write_bytes(b"\x81\x8d\x8f\x90\x9d")
    with pytest.raises(BinaryFileError):
        tools.read_file(bad_bin)

    # Relative path works even when CWD != workspace_root
    other_cwd = tmp_path.parent
    monkeypatch.chdir(other_cwd)
    tools.write_file("nested/rel.txt", "alpha\nbeta\n")
    assert (tmp_path / "nested" / "rel.txt").read_text(encoding="utf-8") == "alpha\nbeta\n"


@pytest.mark.asyncio
async def test_edit_file_and_grep_search_through_execution_firewall(tmp_path: Path):
    from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
    from caelus.security.firewall import ExecutionFirewall

    fw = ExecutionFirewall(workspace_root=tmp_path)

    async def approve(req: ApprovalRequest) -> ApprovalResponse:
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    fw.approval_manager.register_handler(approve)

    target = tmp_path / "code.py"
    await fw.execute_tool("write_file", {"path": str(target), "content": "x = 1\ny = 2\n"})
    res_edit = await fw.execute_tool(
        "edit_file",
        {"path": str(target), "old_string": "y = 2", "new_string": "y = 42"},
    )
    assert "1 replacement" in res_edit
    assert "y = 42" in await fw.execute_tool("read_file", {"path": str(target)})

    hits = await fw.execute_tool("grep_search", {"pattern": "y = 42"})
    assert len(hits) >= 1
    files = await fw.execute_tool("glob_files", {"pattern": "*.py"})
    assert "code.py" in files
