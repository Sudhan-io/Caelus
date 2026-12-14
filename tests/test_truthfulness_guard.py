import asyncio
from pathlib import Path

from caelus.agent.orchestrator import AgentOrchestrator, TurnCompleted
from caelus.security.approval_manager import ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatChunk, ToolCall


class _FakeGateway:
    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = 0

    async def stream_chat(self, messages, tools=None, temperature=None, max_tokens=None):
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        for ch in self._responses[idx]:
            yield ch


def test_truthfulness_guard_reprompts_and_replaces_misleading_success(tmp_path):
    fw = ExecutionFirewall(workspace_root=tmp_path)
    # 1. Model calls focus_application -> returns "No window found matching 'Notepad'."
    # 2. Model falsely claims "Done, verified successfully!"
    # 3. Guard re-prompts once; model STILL claims "Completed successfully!"
    # 4. Guard replaces final_text with plain failure summary
    gw = _FakeGateway([
        [ChatChunk(tool_call_delta=ToolCall(id="c1", name="focus_application", arguments='{"window_title": "Notepad"}'))],
        [ChatChunk(text_delta="Done, verified and completed successfully!")],
        [ChatChunk(text_delta="Completed successfully!")],
    ])
    orch = AgentOrchestrator(gateway=gw, firewall=fw)

    async def _run():
        events = []
        async for ev in orch.run_turn(
            history=[],
            tools=[d.to_openai_dict() for d in fw.get_tool_definitions(include_deferred=True)],
        ):
            events.append(ev)
        return events

    # Allow Tier 2 focus_application via session allow for test
    fw.authorizer.session_allowed_tools.setdefault("default", set()).add("focus_application")
    events = asyncio.run(_run())
    done = [e for e in events if isinstance(e, TurnCompleted)][-1]
    assert gw.calls == 3  # Initial tool call + misleading reply + 1 re-prompt
    assert "failed" in done.final_text.lower()
    assert "focus_application" in done.final_text
    assert "No window found" in done.final_text


def test_truthfulness_guard_reprompt_accepts_honest_correction(tmp_path):
    fw = ExecutionFirewall(workspace_root=tmp_path)
    fw.authorizer.session_allowed_tools.setdefault("default", set()).add("focus_application")
    gw = _FakeGateway([
        [ChatChunk(tool_call_delta=ToolCall(id="c1", name="focus_application", arguments='{"window_title": "Notepad"}'))],
        [ChatChunk(text_delta="Done, created and verified successfully!")],
        [ChatChunk(text_delta="focus_application failed because no Notepad window was found.")],
    ])
    orch = AgentOrchestrator(gateway=gw, firewall=fw)
    events = asyncio.run(
        orch.run_turn(
            history=[],
            tools=[d.to_openai_dict() for d in fw.get_tool_definitions(include_deferred=True)],
        ).__aiter__().__anext__()  # just collect via helper
    ) if False else None

    async def _run():
        return [
            e
            async for e in orch.run_turn(
                history=[],
                tools=[d.to_openai_dict() for d in fw.get_tool_definitions(include_deferred=True)],
            )
        ]

    events = asyncio.run(_run())
    done = [e for e in events if isinstance(e, TurnCompleted)][-1]
    assert gw.calls == 3
    assert "failed" in done.final_text.lower()
    assert "no notepad window was found" in done.final_text.lower()


def test_truthfulness_guard_includes_verbatim_program_output(tmp_path):
    fw = ExecutionFirewall(workspace_root=tmp_path)
    fw.approval_manager.handler = lambda req: ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)
    fw.register_custom_executor("run_build_tests", lambda args: "{'action': 'pytest', 'exit_code': 0, 'stdout': '1 passed in 0.12s'}")
    gw = _FakeGateway([
        [ChatChunk(tool_call_delta=ToolCall(id="c1", name="run_build_tests", arguments='{"action": "pytest"}'))],
        [ChatChunk(text_delta="All tests are green.")],
    ])
    orch = AgentOrchestrator(gateway=gw, firewall=fw)

    async def _run():
        return [
            e
            async for e in orch.run_turn(
                history=[],
                tools=[d.to_openai_dict() for d in fw.get_tool_definitions(include_deferred=True)],
            )
        ]

    events = asyncio.run(_run())
    done = [e for e in events if isinstance(e, TurnCompleted)][-1]
    assert gw.calls == 2  # No extra model call!
    assert "1 passed in 0.12s" in done.final_text
