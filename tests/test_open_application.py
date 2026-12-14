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
