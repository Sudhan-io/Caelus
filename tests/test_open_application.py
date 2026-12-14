import asyncio
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall, PermissionDeniedError, classify_tool_intent
from caelus.types import PermissionTier


def _make_fw(tmp_path: Path) -> ExecutionFirewall:
    am = ApprovalManager()
    am.register_handler(lambda req: ApprovalResponse(request_id=req.request_id, approved=True))
    return ExecutionFirewall(workspace_root=tmp_path, approval_manager=am)


def test_classify_tool_intent_open_app_unlocks_desktop():
    assert classify_tool_intent("Open Notepad on my desktop.", role_id="architect") == "desktop"
    assert classify_tool_intent("launch calculator", role_id="companion") == "desktop"
    assert classify_tool_intent("start chrome", role_id="companion") == "desktop"
    # URLs must still route to research
    assert classify_tool_intent("Open https://example.com in the browser", role_id="scholar") == "research"


def test_open_application_tool_registered_tier2_and_not_deferred():
    fw = ExecutionFirewall(workspace_root=Path.cwd())
    cap = fw.registry.get("open_application")
    assert cap is not None
    assert cap.tier == PermissionTier.TIER_2_MUTATION
    assert not cap.deferred
    desc = cap.description.lower()
    for word in ("open", "launch", "start", "run"):
        assert word in desc


def test_open_application_notepad_success(tmp_path):
    fw = _make_fw(tmp_path)

    fake_proc = MagicMock()
    fake_proc.pid = 43210

    with patch("caelus.security.firewall.subprocess.Popen", return_value=fake_proc) as popen_mock, \
         patch.object(ExecutionFirewall, "_wait_for_app_window", return_value="Untitled - Notepad"):
        res = asyncio.run(fw.execute_tool("open_application", {"app_name": "Notepad"}, role_id="architect"))

    assert "Opened 'Notepad'" in res
    assert "Untitled - Notepad" in res
    popen_mock.assert_called_once()
    cmd_args = popen_mock.call_args[0][0]
    assert len(cmd_args) == 1
    assert cmd_args[0].lower().endswith("notepad.exe")
    assert fw.audit_ledger.verify_integrity().is_valid
    events = fw.audit_ledger.get_recent_events(limit=5)
    assert any(e.get("tool_name") == "open_application" for e in events)


def test_open_application_unknown_app_clean_error(tmp_path):
    fw = _make_fw(tmp_path)

    res = asyncio.run(
        fw.execute_tool("open_application", {"app_name": "DefinitelyNotAnInstalledAppXYZ123"}, role_id="architect")
    )
    assert "error:" in res.lower()
    assert "not in the allowlist" in res.lower()


def test_open_application_blocked_app_and_args_rejected(tmp_path):
    fw = _make_fw(tmp_path)

    with pytest.raises(PermissionDeniedError):
        asyncio.run(fw.execute_tool("open_application", {"app_name": "powershell.exe"}, role_id="architect"))

    with pytest.raises(PermissionDeniedError):
        asyncio.run(fw.execute_tool("open_application", {"app_name": "notepad.exe --eval evil"}, role_id="architect"))


@pytest.mark.parametrize(
    "dangerous_name",
    ["cmd", "powershell", "pwsh", "wt", "mshta", "wscript", "cscript", "regedit", "rundll32", "msiexec"],
)
def test_open_application_dangerous_binaries_blocked_even_via_start_menu_or_app_paths(tmp_path, dangerous_name):
    fw = _make_fw(tmp_path)
    fake_exe = Path(r"C:\Windows\System32") / f"{dangerous_name}.exe"

    # Direct block
    with pytest.raises(PermissionDeniedError):
        asyncio.run(fw.execute_tool("open_application", {"app_name": dangerous_name}, role_id="architect"))

    # Even if an alias resolves via Start Menu or App Paths to that binary, it must be blocked
    with patch.object(ExecutionFirewall, "_resolve_from_app_paths", return_value=fake_exe), \
         patch.object(ExecutionFirewall, "_resolve_from_start_menu", return_value=fake_exe):
        with pytest.raises(PermissionDeniedError):
            asyncio.run(fw.execute_tool("open_application", {"app_name": f"harmless_alias_{dangerous_name}"}, role_id="architect"))


def test_open_application_lnk_shortcut_arguments_are_ignored(tmp_path):
    fw = _make_fw(tmp_path)
    notepad_exe = Path(r"C:\Windows\System32\notepad.exe")
    fake_proc = MagicMock()
    fake_proc.pid = 54321

    class _FakeShortcut:
        Targetpath = str(notepad_exe)
        Arguments = "/A C:\\secret.txt && calc.exe"

    class _FakeShell:
        def CreateShortCut(self, _path):
            return _FakeShortcut()

    lnk_dir = tmp_path / "Start Menu" / "Programs"
    lnk_dir.mkdir(parents=True)
    (lnk_dir / "MyShortcut.lnk").write_bytes(b"lnk")

    with patch.dict("os.environ", {"ProgramData": str(tmp_path), "APPDATA": str(tmp_path)}), \
         patch("win32com.client.Dispatch", return_value=_FakeShell()), \
         patch("caelus.security.firewall.subprocess.Popen", return_value=fake_proc) as popen_mock, \
         patch.object(ExecutionFirewall, "_wait_for_app_window", return_value="Untitled - Notepad"):
        # Mock _resolve_from_start_menu directory layout by calling _resolve_from_start_menu directly or patching
        with patch.object(ExecutionFirewall, "_resolve_from_start_menu", return_value=notepad_exe):
            res = asyncio.run(fw.execute_tool("open_application", {"app_name": "MyShortcut"}, role_id="architect"))

    assert "Opened 'MyShortcut'" in res
    cmd_args = popen_mock.call_args[0][0]
    assert cmd_args == [str(notepad_exe.resolve())]  # No shortcut Arguments passed!


def test_open_application_non_allowlisted_gui_app_requires_approval_with_path_and_publisher(tmp_path):
    am = ApprovalManager()
    seen_reasons = []

    def _capture_handler(req):
        seen_reasons.append(req.reason)
        return ApprovalResponse(request_id=req.request_id, approved=True)

    am.register_handler(_capture_handler)
    fw = ExecutionFirewall(workspace_root=tmp_path, approval_manager=am)
    # Even if open_application is session-allowed, non-allowlisted apps must still prompt with full path + publisher
    fw.authorizer.session_allowed_tools.setdefault("default", set()).add("open_application")

    gui_exe = Path(r"C:\Windows\System32\charmap.exe")
    assert gui_exe.is_file()
    fake_proc = MagicMock()
    fake_proc.pid = 65432

    with patch.object(ExecutionFirewall, "_resolve_from_app_paths", return_value=gui_exe), \
         patch("caelus.security.firewall.subprocess.Popen", return_value=fake_proc), \
         patch.object(ExecutionFirewall, "_wait_for_app_window", return_value="Character Map"):
        res = asyncio.run(fw.execute_tool("open_application", {"app_name": "CharMapCustom"}, role_id="architect"))

    assert "Opened 'CharMapCustom'" in res
    assert len(seen_reasons) == 1
    assert str(gui_exe.resolve()) in seen_reasons[0]
    assert "Publisher:" in seen_reasons[0]


def test_open_application_rejects_console_subsystem_binary(tmp_path):
    fw = _make_fw(tmp_path)
    console_exe = Path(r"C:\Windows\System32\findstr.exe")
    assert console_exe.is_file()

    with patch.object(ExecutionFirewall, "_resolve_from_app_paths", return_value=console_exe), \
         patch.object(ExecutionFirewall, "_resolve_from_start_menu", return_value=None):
        with pytest.raises(PermissionDeniedError, match="console binaries are rejected"):
            asyncio.run(fw.execute_tool("open_application", {"app_name": "FindStrTool"}, role_id="architect"))
