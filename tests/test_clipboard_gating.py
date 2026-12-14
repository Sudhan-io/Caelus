import asyncio
from unittest.mock import patch

import pytest

from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall, PermissionDeniedError
from caelus.types import PermissionTier


def test_clipboard_read_requires_approval_unless_user_mentions_keywords(tmp_path):
    am = ApprovalManager()
    prompt_calls = []

    def _deny_handler(req):
        prompt_calls.append(req.tool_name)
        return ApprovalResponse(request_id=req.request_id, approved=False, reason="denied")

    am.register_handler(_deny_handler)
    fw = ExecutionFirewall(workspace_root=tmp_path, approval_manager=am)

    cap = fw.registry.get("clipboard_read")
    assert cap is not None
    assert cap.tier == PermissionTier.TIER_2_MUTATION

    # Without keywords -> Tier 2 approval required -> denied by handler
    fw.set_turn_user_message("s1", "Open Notepad on my desktop.")
    with pytest.raises(PermissionDeniedError):
        asyncio.run(fw.execute_tool("clipboard_read", {}, session_id="s1", role_id="architect"))
    assert prompt_calls == ["clipboard_read"]

    # With keywords ("clipboard", "copied", "paste") -> runs autonomously without approval
    for msg in ("Read my clipboard", "What did I just copied?", "Check what is ready to paste"):
        fw.set_turn_user_message("s1", msg)
        with patch("caelus.tools.uia.clipboard_read", return_value="hello-clip"):
            res = asyncio.run(fw.execute_tool("clipboard_read", {}, session_id="s1", role_id="architect"))
        assert res == "hello-clip"
    assert len(prompt_calls) == 1
