import asyncio
from pathlib import Path

from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall


def test_write_file_strips_duplicate_workspace_prefix(tmp_path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    am = ApprovalManager()
    am.register_handler(lambda req: ApprovalResponse(request_id=req.request_id, approved=True))
    fw = ExecutionFirewall(workspace_root=ws, approval_manager=am)

    res = asyncio.run(
        fw.execute_tool("write_file", {"path": "workspace/greeting.txt", "content": "Hello CAELUS"})
    )
    expected = (ws / "greeting.txt").resolve()
    assert expected.exists()
    assert expected.read_text(encoding="utf-8") == "Hello CAELUS"
    assert not (ws / "workspace" / "greeting.txt").exists()
    assert str(expected) in res


def test_read_file_preserves_real_nested_workspace_subdir_if_exists(tmp_path):
    ws = tmp_path / "workspace"
    nested_dir = ws / "workspace"
    nested_dir.mkdir(parents=True)
    real_nested = nested_dir / "nested.txt"
    real_nested.write_text("nested content", encoding="utf-8")

    fw = ExecutionFirewall(workspace_root=ws)
    res = asyncio.run(fw.execute_tool("read_file", {"path": "workspace/nested.txt"}))
    assert res == "nested content"


def test_file_tool_descriptions_include_workspace_relative_note():
    fw = ExecutionFirewall(workspace_root=Path.cwd())
    expected_note = "Paths are relative to the workspace root; do not prefix the workspace folder name."
    for name in ("read_file", "write_file", "edit_file", "append_file", "list_directory", "glob_files", "delete_file"):
        cap = fw.registry.get(name)
        assert cap is not None
        assert expected_note in cap.description
