"""Unit tests for Pass #5: PowerShell pre-approval validation, denial respect, and truthfulness guard precision."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.agent.orchestrator import AgentOrchestrator
from caelus.protocols import PermissionDeniedError
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall


@pytest.mark.asyncio
async def test_powershell_prohibited_cmdlet_blocked_before_approval(tmp_path) -> None:
    fw = ExecutionFirewall(workspace_root=tmp_path)

    def _must_not_prompt(req):
        raise AssertionError("Approval prompt must NOT be called for statically blocked PowerShell")

    fw.approval_manager.register_handler(_must_not_prompt)
    with pytest.raises(PermissionDeniedError):
        await fw.execute_tool(
            "powershell_exec",
            {"command": "New-Item -Path test_hello.txt -Value 'hi'"},
            session_id="sess-ps-block",
        )


@pytest.mark.asyncio
async def test_explicit_denial_message_instructs_no_workaround() -> None:
    fw = MagicMock()
    fw.audit_ledger = None
    fw.execute_tool = AsyncMock(side_effect=PermissionDeniedError("Approval denied: deny"))

    class _Gateway:
        def __init__(self) -> None:
            self.calls = 0

        async def stream_chat(self, messages, tools=None, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield ChatChunk(
                    tool_call_delta=ToolCall(
                        id="tc1",
                        name="write_file",
                        arguments=json.dumps({"path": "a.txt", "content": "hi"}),
                    ),
                    finish_reason="tool_calls",
                )
            else:
                yield ChatChunk(text_delta="Understood, I will not retry.", finish_reason="stop")

    orch = AgentOrchestrator(gateway=_Gateway(), firewall=fw, max_tool_turns=3)
    history = [ChatMessage(role=Role.USER, content="write a.txt")]
    async for _ in orch.run_turn(history, tools=[{"name": "write_file"}]):
        pass

    tool_msgs = [m for m in history if m.role == Role.TOOL]
    assert len(tool_msgs) == 1
    assert "Do not retry it or attempt a workaround" in str(tool_msgs[0].content)


@pytest.mark.asyncio
async def test_truthfulness_guard_ignores_hypothetical_be_created_question() -> None:
    fw = MagicMock()
    fw.audit_ledger = None
    fw.execute_tool = AsyncMock(side_effect=PermissionDeniedError("Permission denied"))

    class _Gateway:
        def __init__(self) -> None:
            self.calls = 0

        async def stream_chat(self, messages, tools=None, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield ChatChunk(
                    tool_call_delta=ToolCall(
                        id="tc1",
                        name="write_file",
                        arguments=json.dumps({"path": "a.txt", "content": "hi"}),
                    ),
                    finish_reason="tool_calls",
                )
            else:
                yield ChatChunk(text_delta="Where should this file be created?", finish_reason="stop")

    gw = _Gateway()
    orch = AgentOrchestrator(gateway=gw, firewall=fw, max_tool_turns=4)
    async for _ in orch.run_turn([ChatMessage(role=Role.USER, content="save a note")], tools=[{"name": "write_file"}]):
        pass
    assert gw.calls == 2


@pytest.mark.asyncio
async def test_truthfulness_guard_still_catches_false_created_claim() -> None:
    fw = MagicMock()
    fw.audit_ledger = None
    fw.execute_tool = AsyncMock(side_effect=PermissionDeniedError("Permission denied"))

    class _Gateway:
        def __init__(self) -> None:
            self.calls = 0

        async def stream_chat(self, messages, tools=None, **kwargs):
            self.calls += 1
            if self.calls == 1:
                yield ChatChunk(
                    tool_call_delta=ToolCall(
                        id="tc1",
                        name="write_file",
                        arguments=json.dumps({"path": "a.txt", "content": "hi"}),
                    ),
                    finish_reason="tool_calls",
                )
            elif self.calls == 2:
                yield ChatChunk(text_delta="I have created the file for you.", finish_reason="stop")
            else:
                yield ChatChunk(text_delta="The write failed because permission was denied.", finish_reason="stop")

    gw = _Gateway()
    orch = AgentOrchestrator(gateway=gw, firewall=fw, max_tool_turns=4)
    async for _ in orch.run_turn([ChatMessage(role=Role.USER, content="save a note")], tools=[{"name": "write_file"}]):
        pass
    assert gw.calls == 3
