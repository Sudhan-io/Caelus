"""Unit and Integration Tests for Caelus Desktop IPC Protocol."""

import json
import pytest
from PySide6.QtWidgets import QApplication

from caelus.desktop.ipc_bridge import (
    IPCError,
    IPCMessage,
    PROTOCOL_VERSION,
    CaelusWebChannelBridge,
)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_ipc_message_construction_and_defaults():
    msg = IPCMessage(topic="agent.status", type="event", payload={"state": "idle"})
    assert msg.topic == "agent.status"
    assert msg.type == "event"
    assert msg.payload == {"state": "idle"}
    assert msg.version == PROTOCOL_VERSION
    assert msg.source == "backend"
    assert msg.id.startswith("msg_")
    assert msg.timestamp > 0
    assert msg.reply_to is None


def test_ipc_message_serialization_roundtrip():
    original = IPCMessage(
        topic="agent.prompt",
        type="command",
        payload={"text": "hello"},
        source="frontend",
        reply_to="msg_prev123",
    )
    json_str = original.to_json()
    assert isinstance(json_str, str)

    restored = IPCMessage.from_json(json_str)
    assert restored.id == original.id
    assert restored.topic == "agent.prompt"
    assert restored.type == "command"
    assert restored.payload == {"text": "hello"}
    assert restored.source == "frontend"
    assert restored.reply_to == "msg_prev123"
    assert restored.version == PROTOCOL_VERSION


def test_ipc_message_validation_failures():
    with pytest.raises(IPCError, match="must be a dict"):
        IPCMessage.from_dict("not a dict")

    with pytest.raises(IPCError, match="missing required string field 'topic'"):
        IPCMessage.from_dict({"type": "command"})

    with pytest.raises(IPCError, match="Invalid IPC message type"):
        IPCMessage.from_dict({"topic": "test", "type": "unsupported_type"})

    with pytest.raises(IPCError, match="Malformed JSON"):
        IPCMessage.from_json("{not valid json")


def test_ipc_make_response_and_error():
    cmd = IPCMessage(topic="tool.run", type="command", payload={"tool": "echo"})
    
    resp = cmd.make_response({"result": "success"})
    assert resp.topic == "tool.run"
    assert resp.type == "response"
    assert resp.reply_to == cmd.id
    assert resp.payload == {"result": "success"}

    err = cmd.make_error("Execution timed out", code="TIMEOUT", detail={"limit_s": 5})
    assert err.topic == "tool.run"
    assert err.type == "error"
    assert err.reply_to == cmd.id
    assert err.payload["error"] == "Execution timed out"
    assert err.payload["code"] == "TIMEOUT"
    assert err.payload["detail"] == {"limit_s": 5}


def test_caelus_webchannel_bridge_routing(qapp):
    bridge = CaelusWebChannelBridge()
    received_prompts = []
    wildcard_calls = []

    bridge.register_handler("agent.prompt", lambda msg: received_prompts.append(msg))
    bridge.register_handler("*", lambda msg: wildcard_calls.append(msg))

    test_msg = IPCMessage(
        topic="agent.prompt",
        type="command",
        payload={"text": "test query"},
        source="frontend",
    )

    bridge.postMessage(test_msg.to_json())

    assert len(received_prompts) == 1
    assert received_prompts[0].payload["text"] == "test query"
    assert len(wildcard_calls) == 1
    assert wildcard_calls[0].topic == "agent.prompt"


def test_caelus_webchannel_bridge_invalid_message_handling(qapp):
    bridge = CaelusWebChannelBridge()
    emitted_errors = []

    bridge.messageReceived.connect(lambda s: emitted_errors.append(IPCMessage.from_json(s)))

    # Post malformed JSON
    bridge.postMessage("bad json string")

    assert len(emitted_errors) == 1
    assert emitted_errors[0].topic == "system.error"
    assert emitted_errors[0].type == "error"
