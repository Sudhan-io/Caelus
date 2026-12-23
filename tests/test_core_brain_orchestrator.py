"""Fail-first unit tests for CAELUS Core Brain Orchestrator & Supervisor fixes (1.3, 1.4, 1.5, 2.4, 3.1, 3.4)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Optional
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.agent.orchestrator import (
    AgentOrchestrator,
    TurnCompleted,
    _extract_text_tool_calls,
    _is_unfinished_turn,
    _split_tool_call_stream_buffer,
)
from caelus.agent.supervisor import SubagentSupervisor, SubagentTaskSpec
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall


class _ScriptedGateway:
    def __init__(self, turns: List[List[ChatChunk]]):
        self.turns = turns
        self.idx = 0

    async def stream_chat(self, messages, tools=None, **kwargs):
        chunks = self.turns[self.idx] if self.idx < len(self.turns) else [ChatChunk(text_delta="done", finish_reason="stop")]
        self.idx += 1
        for c in chunks:
            yield c


@dataclass
class _FakeCmdResult:
    stdout: str
    stderr: str = ""
    exit_code: int = 0


# ---------------------------------------------------------------------------
# 1.3: _is_unfinished_turn tightening & single final assistant append
# ---------------------------------------------------------------------------


def test_is_unfinished_turn_tightened():
    # Empty reply is always unfinished (even without active tools); prose announcements are not
    assert _is_unfinished_turn("", has_active_tools=False) is True
    assert _is_unfinished_turn("Let me check:", has_active_tools=False) is False

    # Empty with active tools -> unfinished
    assert _is_unfinished_turn("") is True
    assert _is_unfinished_turn("   ") is True

    # Short sentence-initial announce or trailing colon -> unfinished
    assert _is_unfinished_turn("Let me inspect the file.") is True
    assert _is_unfinished_turn("I'll now run the tests.") is True
    assert _is_unfinished_turn("I will check that.") is True
    assert _is_unfinished_turn("Here is what I will do:") is True

    # "let me know" excluded
    assert _is_unfinished_turn("Let me know if you need anything else.") is False

    # Mid-sentence "I will" / "let me" not at start -> False
    assert _is_unfinished_turn("The service restarted cleanly, and I will monitor it.") is False

    # Long reply (>= 160 chars) even starting with "Let me" or ending with ":" -> False
    long_reply = "Let me summarize the findings. " + ("All checks passed and logs look healthy. " * 6)
    assert len(long_reply) >= 160
    assert _is_unfinished_turn(long_reply) is False


@pytest.mark.asyncio
async def test_gates_do_not_pollute_history_before_final_accept():
    # Turn 1: rejected by critique_gate
    # Turn 2: rejected by truthfulness guard (after tool failure) -> Wait, here no tool call so use stop_hook
    gateway = _ScriptedGateway([
        [ChatChunk(text_delta="First draft reply.", finish_reason="stop")],
        [ChatChunk(text_delta="Final accepted reply.", finish_reason="stop")],
    ])
    hook_calls = 0

    def _stop_hook(reply_text: str, tool_count: int) -> Optional[str]:
        nonlocal hook_calls
        hook_calls += 1
        if hook_calls == 1:
            return "Please revise to be more specific."
        return None

    orch = AgentOrchestrator(gateway=gateway, stop_hook=_stop_hook, max_stop_hook_retries=2)
    history = [ChatMessage(role=Role.USER, content="Give me a summary.")]
    events = [e async for e in orch.run_turn(history)]

    assert any(isinstance(e, TurnCompleted) and e.final_text == "Final accepted reply." for e in events)
    assert hook_calls == 2
    # Only the original user message + the single accepted assistant message should be in history
    assert [m.role for m in history] == [Role.USER, Role.ASSISTANT]
    assert history[-1].content == "Final accepted reply."


@pytest.mark.asyncio
async def test_truthfulness_reprompt_stays_out_of_history():
    gateway = _ScriptedGateway([
        [ChatChunk(is_tool_call=True, tool_call_delta=ToolCall(id="tc1", name="powershell_exec", arguments='{"command":"exit 1"}'))],
        [ChatChunk(text_delta="Done! Everything completed successfully.", finish_reason="stop")],
        [ChatChunk(text_delta="The command failed with exit code 1.", finish_reason="stop")],
    ])
    fw = MagicMock()
    fw.get_tool_definitions = MagicMock(return_value=[{"name": "powershell_exec", "description": "run"}])
    fw.execute_tool = AsyncMock(return_value=_FakeCmdResult(stdout="boom", exit_code=1))

    orch = AgentOrchestrator(gateway=gateway, firewall=fw)
    history = [ChatMessage(role=Role.USER, content="Run the check.")]
    events = [e async for e in orch.run_turn(history)]

    completed = [e for e in events if isinstance(e, TurnCompleted)]
    assert len(completed) == 1
    assert "failed" in completed[0].final_text.lower()
    # history must NOT contain the rejected "Done!" assistant msg or the truthfulness reprompt user msg
    asst_msgs = [m for m in history if m.role == Role.ASSISTANT and not m.tool_calls]
    assert len(asst_msgs) == 1
    assert asst_msgs[0].content.startswith("The command failed")
    user_msgs = [m for m in history if m.role == Role.USER]
    assert len(user_msgs) == 1


# ---------------------------------------------------------------------------
# 1.4: Skip critique_gate when 0 tool calls and no <retrieved_context
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_critique_gate_skipped_without_tools_or_retrieved_context():
    gateway = _ScriptedGateway([
        [ChatChunk(text_delta="Quantum entanglement links particles.", finish_reason="stop")],
    ])
    gate = MagicMock()
    gate.evaluate = AsyncMock()

    orch = AgentOrchestrator(gateway=gateway, critique_gate=gate)
    history = [ChatMessage(role=Role.USER, content="Explain quantum entanglement in one sentence.")]
    events = [e async for e in orch.run_turn(history)]

    assert any(isinstance(e, TurnCompleted) for e in events)
    gate.evaluate.assert_not_called()


@pytest.mark.asyncio
async def test_critique_gate_runs_when_retrieved_context_present():
    gateway = _ScriptedGateway([
        [ChatChunk(text_delta="Based on memory, you prefer dark mode.", finish_reason="stop")],
    ])
    gate = MagicMock()
    gate.evaluate = AsyncMock(return_value=MagicMock(passed=True, feedback=""))

    orch = AgentOrchestrator(gateway=gateway, critique_gate=gate)
    history = [
        ChatMessage(role=Role.SYSTEM, content="<retrieved_context>user prefers dark mode</retrieved_context>"),
        ChatMessage(role=Role.USER, content="What theme do I prefer?"),
    ]
    events = [e async for e in orch.run_turn(history)]

    assert any(isinstance(e, TurnCompleted) for e in events)
    gate.evaluate.assert_called_once()


# ---------------------------------------------------------------------------
# 1.5: Gate substring tool-failure heuristic on status-string tools / exit_code / is_error
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_read_file_body_mentioning_permission_denied_is_not_tool_failure():
    gateway = _ScriptedGateway([
        [ChatChunk(is_tool_call=True, tool_call_delta=ToolCall(id="rf1", name="read_file", arguments='{"path":"notes.txt"}'))],
        [ChatChunk(text_delta="Done! I read the guide successfully.", finish_reason="stop")],
    ])
    fw = MagicMock()
    fw.get_tool_definitions = MagicMock(return_value=[{"name": "read_file", "description": "read"}])
    fw.execute_tool = AsyncMock(return_value="Troubleshooting guide: permission denied usually means bad chmod.")

    orch = AgentOrchestrator(gateway=gateway, firewall=fw)
    history = [ChatMessage(role=Role.USER, content="Read notes.txt")]
    events = [e async for e in orch.run_turn(history)]

    # Should NOT trigger truthfulness reprompt for read_file content
    assert gateway.idx == 2
    completed = [e for e in events if isinstance(e, TurnCompleted)][0]
    assert "Done! I read the guide successfully." in completed.final_text


# ---------------------------------------------------------------------------
# 2.4: Truncate newest oversized Role.TOOL output before micro_compact
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_newest_tool_output_truncated_before_micro_compact():
    huge_output = "X" * 12000  # ~3000+ tokens
    gateway = _ScriptedGateway([
        [ChatChunk(is_tool_call=True, tool_call_delta=ToolCall(id="t1", name="read_file", arguments='{"path":"big.log"}'))],
        [ChatChunk(text_delta="Summarized.", finish_reason="stop")],
    ])
    fw = MagicMock()
    fw.get_tool_definitions = MagicMock(return_value=[{"name": "read_file", "description": "read"}])
    fw.execute_tool = AsyncMock(return_value=huge_output)

    compactor = MagicMock()
    compactor.compute_dynamic_budget = MagicMock(return_value=2000)
    compactor.micro_compact = MagicMock(side_effect=lambda h: h)
    compactor.compact = AsyncMock(side_effect=lambda h, **kw: (h, {}))

    orch = AgentOrchestrator(gateway=gateway, firewall=fw, compactor=compactor)
    history = [ChatMessage(role=Role.USER, content="Read big.log")]
    events = [e async for e in orch.run_turn(history)]

    assert any(isinstance(e, TurnCompleted) for e in events)
    # Truncating the newest tool output suffices to get under budget (2000 - 512 hysteresis),
    # so micro_compact should NOT have been called to mutate older prefix messages.
    compactor.micro_compact.assert_not_called()


# ---------------------------------------------------------------------------
# 3.1: Bounded _repair_tool_call_json & 4096 holdback cap
# ---------------------------------------------------------------------------


def test_repair_tool_call_json_in_extract_text_tool_calls():
    from caelus.agent import orchestrator as orch_mod

    assert hasattr(orch_mod, "_repair_tool_call_json")
    repair = orch_mod._repair_tool_call_json

    # Markdown fence + trailing comma
    assert repair('```json\n{"name": "read_file", "arguments": {"path": "a.py",},}\n```') == {
        "name": "read_file",
        "arguments": {"path": "a.py"},
    }
    # Python dict literal fallback
    assert repair("{'name': 'read_file', 'arguments': {'path': 'b.py'}}") == {
        "name": "read_file",
        "arguments": {"path": "b.py"},
    }
    # Non-dict rejected
    assert repair("[1, 2, 3]") is None
    # Unparseable rejected
    assert repair("{not valid at all") is None

    # Allowlist strictly enforced even after repair
    raw = '<tool_call>```json\n{"name": "forbidden_tool", "arguments": {},}\n```</tool_call>'
    cleaned, calls = _extract_text_tool_calls(raw, {"read_file"})
    assert calls == []
    assert cleaned == raw

    raw_ok = '<tool_call>```json\n{"name": "read_file", "arguments": {"path": "ok.txt",},}\n```</tool_call>'
    cleaned_ok, calls_ok = _extract_text_tool_calls(raw_ok, {"read_file"})
    assert len(calls_ok) == 1
    assert calls_ok[0].name == "read_file"
    assert cleaned_ok == ""


def test_split_tool_call_stream_buffer_caps_holdback_at_4096():
    unclosed = "prefix " + "<tool_call>" + ("a" * 5000)
    emit_now, holdback = _split_tool_call_stream_buffer(unclosed)
    assert holdback == ""
    assert emit_now == unclosed

    short_unclosed = "prefix <tool_call>{\"name\": \"read"
    emit_now2, holdback2 = _split_tool_call_stream_buffer(short_unclosed)
    assert emit_now2 == "prefix "
    assert holdback2 == "<tool_call>{\"name\": \"read"


# ---------------------------------------------------------------------------
# 3.4: supervisor.py intersects child tools with explicit parent session ceiling
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_supervisor_intersects_explicit_parent_session_allowed_ceiling():
    recorded_ceilings: Dict[str, Any] = {}

    class _FakeAuthorizer:
        def __init__(self):
            self.session_tier_ceilings: Dict[str, Any] = {}
            self.session_allowed_ceilings: Dict[str, FrozenSet[str]] = {
                "parent-1": frozenset({"read_file", "grep_search", "write_file"}),
            }

    fw = MagicMock()
    fw.authorizer = _FakeAuthorizer()
    fw.set_session_role = MagicMock()

    def _set_ceiling(sid, max_tier=None, allowed_tools=None):
        recorded_ceilings[sid] = {"max_tier": max_tier, "allowed_tools": allowed_tools}

    fw.set_session_ceiling = MagicMock(side_effect=_set_ceiling)
    fw.clear_session_role = MagicMock()
    fw.clear_session_ceiling = MagicMock()

    gw = _ScriptedGateway([[ChatChunk(text_delta="subagent ok", finish_reason="stop")]])
    sup = SubagentSupervisor(gateway=gw, firewall=fw)

    spec = SubagentTaskSpec(target_role="scholar", objective="Check files.")
    res = await sup.delegate_subtask(
        spec,
        parent_session_id="parent-1",
        parent_role_id="advisor",
    )

    assert res.status == "completed"
    assert res.child_session_id in recorded_ceilings
    child_allowed = recorded_ceilings[res.child_session_id]["allowed_tools"]
    assert child_allowed is not None
    assert child_allowed.issubset(fw.authorizer.session_allowed_ceilings["parent-1"])
