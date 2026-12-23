"""Unit tests for Combined Stabilization Pass #3 (IPC client fixes)."""

from __future__ import annotations

import io

from caelus.ipc.client import NamedPipeClient
from caelus.ipc.protocol import Frame, FrameType


def _make_client_with_frames(frames: list[Frame]) -> NamedPipeClient:
    buf = io.BytesIO()
    for fr in frames:
        buf.write(fr.serialize())
    buf.seek(0)
    client = NamedPipeClient()
    client._stream = buf
    client._write_all = lambda data: None  # type: ignore[method-assign]
    return client


def test_cancel_turn_writes_cancel_frame() -> None:
    client = NamedPipeClient()
    assert client.cancel_turn("sess-42") is False

    out_stream = io.BytesIO()
    client._stream = out_stream
    assert client.cancel_turn("sess-42") is True

    out_stream.seek(0)
    frame = Frame.read_from_stream(out_stream)
    assert frame is not None
    assert frame.frame_type == FrameType.CANCEL_TURN
    assert frame.payload_json() == {"session_id": "sess-42"}


def test_stream_turn_local_reset_does_not_claim_cloud() -> None:
    client = _make_client_with_frames([
        Frame(frame_type=FrameType.STREAM_DELTA, request_id=1, payload={"event": "reset", "failover_provider": None}),
        Frame(frame_type=FrameType.STREAM_DELTA, request_id=1, payload={"event": "token", "text": "fresh reply"}),
        Frame(frame_type=FrameType.STREAM_END, request_id=1, payload={}),
    ])
    combined = "".join(client.stream_turn("hi"))
    assert "cloud" not in combined.lower()
    assert "[Restarting response...]" in combined
    assert "fresh reply" in combined


def test_stream_turn_failover_reset_names_provider() -> None:
    client = _make_client_with_frames([
        Frame(frame_type=FrameType.STREAM_DELTA, request_id=1, payload={"event": "reset", "failover_provider": "openrouter"}),
        Frame(frame_type=FrameType.STREAM_END, request_id=1, payload={}),
    ])
    combined = "".join(client.stream_turn("hi"))
    assert "Switched to openrouter" in combined


def test_stream_turn_surfaces_tool_error() -> None:
    client = _make_client_with_frames([
        Frame(
            frame_type=FrameType.STREAM_DELTA,
            request_id=1,
            payload={
                "event": "tool_executed",
                "tool": "write_file",
                "is_error": True,
                "summary": "Permission denied",
            },
        ),
        Frame(frame_type=FrameType.STREAM_END, request_id=1, payload={}),
    ])
    combined = "".join(client.stream_turn("write file"))
    assert "[Tool Error] write_file: Permission denied" in combined
