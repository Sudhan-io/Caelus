"""Integration Tests for Caelus Desktop Backend Adapter."""

import asyncio
import pytest
from PySide6.QtWidgets import QApplication

from caelus.desktop.adapter import DesktopBackendAdapter
from caelus.desktop.ipc_bridge import IPCMessage, CaelusWebChannelBridge
from caelus.gateway.router import ModelGateway
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse, PermissionTier


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_adapter_initialization_and_signal_forwarding(qapp):
    bridge = CaelusWebChannelBridge()
    adapter = DesktopBackendAdapter(bridge=bridge)

    emitted_events = []
    bridge.messageReceived.connect(lambda s: emitted_events.append(IPCMessage.from_json(s)))

    # 1. Test token chunk forwarding
    adapter.ui_bridge.token_chunk.emit("Hello token")
    assert len(emitted_events) == 1
    assert emitted_events[-1].topic == "agent.token"
    assert emitted_events[-1].payload["token"] == "Hello token"
    assert emitted_events[-1].payload["kind"] == "answer"

    # 2. Test thought chunk forwarding
    adapter.ui_bridge.thought_chunk.emit("Thinking deep")
    assert len(emitted_events) == 2
    assert emitted_events[-1].topic == "agent.token"
    assert emitted_events[-1].payload["token"] == "Thinking deep"
    assert emitted_events[-1].payload["kind"] == "thought"

    # 3. Test status update forwarding
    adapter.ui_bridge.status_updated.emit("Compacting memory...")
    assert len(emitted_events) == 3
    assert emitted_events[-1].topic == "agent.status"
    assert emitted_events[-1].payload["status"] == "Compacting memory..."

    # 4. Test state change forwarding
    adapter.ui_bridge.companion_state_changed.emit("listening")
    assert len(emitted_events) == 4
    assert emitted_events[-1].topic == "agent.state"
    assert emitted_events[-1].payload["state"] == "listening"

    # 5. Test audio level forwarding
    adapter.ui_bridge.audio_level_changed.emit(0.85)
    assert len(emitted_events) == 5
    assert emitted_events[-1].topic == "voice.audio_level"
    assert emitted_events[-1].payload["level"] == 0.85

    # 6. Test transcription forwarding
    adapter.ui_bridge.live_transcription.emit("Open the browser")
    assert len(emitted_events) == 6
    assert emitted_events[-1].topic == "voice.transcription"
    assert emitted_events[-1].payload["text"] == "Open the browser"


def test_adapter_prompt_submission(qapp, monkeypatch):
    bridge = CaelusWebChannelBridge()
    adapter = DesktopBackendAdapter(bridge=bridge)

    submitted = []
    monkeypatch.setattr(adapter.worker, "submit_user_message", lambda txt: submitted.append(txt))

    prompt_msg = IPCMessage(
        topic="agent.prompt",
        type="command",
        payload={"text": "Summarize today's agenda"},
        source="frontend",
    )
    bridge.postMessage(prompt_msg.to_json())

    assert len(submitted) == 1
    assert submitted[0] == "Summarize today's agenda"


def test_adapter_approval_roundtrip(qapp):
    bridge = CaelusWebChannelBridge()
    adapter = DesktopBackendAdapter(bridge=bridge)

    emitted_events = []
    bridge.messageReceived.connect(lambda s: emitted_events.append(IPCMessage.from_json(s)))

    loop = asyncio.new_event_loop()
    future = loop.create_future()

    req = ApprovalRequest(
        request_id="req_test_42",
        tool_name="delete_database",
        arguments={"path": "/var/data"},
        canonical_argument_hash="hash_test_42",
        tier=PermissionTier.TIER_3_HIGH_IMPACT,
        reason="Danger zone",
    )

    # 1. Trigger approval requested
    adapter.ui_bridge.approval_requested.emit(req, future)

    assert len(emitted_events) == 1
    assert emitted_events[0].topic == "security.approval_request"
    assert emitted_events[0].payload["request_id"] == "req_test_42"
    assert emitted_events[0].payload["tool_name"] == "delete_database"

    # 2. Frontend responds with approval
    resp_msg = IPCMessage(
        topic="security.approval_response",
        type="response",
        reply_to="req_test_42",
        payload={"approved": True, "request_id": "req_test_42", "reason": "User confirmed"},
        source="frontend",
    )
    bridge.postMessage(resp_msg.to_json())

    # Future should be resolved with ApprovalResponse
    assert future.done() is True
    res = future.result()
    assert isinstance(res, ApprovalResponse)
    assert res.approved is True
    assert res.request_id == "req_test_42"
    loop.close()
