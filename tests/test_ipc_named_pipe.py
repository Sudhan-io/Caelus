"""Unit and integration tests for Win32 Named Pipe IPC Transport Protocol."""

import asyncio
import io
import struct
import sys
import threading
import time
import pytest
from pathlib import Path
from unittest.mock import MagicMock

from caelus import __version__
from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.ipc.client import NamedPipeClient, PipeConnectionError
from caelus.ipc.protocol import (
    Frame,
    FrameTooLargeError,
    FrameType,
    HEADER_SIZE,
    MAGIC,
    MAX_PAYLOAD_SIZE,
    ProtocolError,
    VERSION_1,
)
from caelus.ipc.server import NamedPipeServer
from caelus.types import ChatChunk


def test_frame_header_size_and_serialization():
    """Frame header must be exactly 16 bytes with big-endian binary framing."""
    assert HEADER_SIZE == 16

    payload = {"status": "ok", "count": 42}
    frame = Frame(
        frame_type=FrameType.REQUEST,
        request_id=101,
        payload=payload,
    )

    data = frame.serialize()
    assert len(data) == 16 + frame.payload_length

    # Verify header layout
    magic, ver, ftype, req_id, length = struct.unpack(">4sHHII", data[:16])
    assert magic == MAGIC
    assert ver == VERSION_1
    assert ftype == int(FrameType.REQUEST)
    assert req_id == 101
    assert length == frame.payload_length

    # Parse back from stream
    stream = io.BytesIO(data)
    parsed = Frame.read_from_stream(stream)
    assert parsed is not None
    assert parsed.frame_type == FrameType.REQUEST
    assert parsed.request_id == 101
    assert parsed.payload_json() == payload


def test_frame_invalid_magic_and_size_limits():
    """Corrupted frame magic or oversized payloads must fail validation."""
    # Bad magic
    corrupt_header = b"NOPE" + struct.pack(">HHII", 1, 1, 1, 10)
    with pytest.raises(ProtocolError, match="Invalid frame magic"):
        Frame.parse_header(corrupt_header)

    # Short header
    with pytest.raises(ProtocolError, match="Header too short"):
        Frame.parse_header(b"SHORT")

    # Frame exceeding max size limit
    oversized = b"X" * (MAX_PAYLOAD_SIZE + 1)
    with pytest.raises(FrameTooLargeError, match="exceeds limit"):
        Frame(frame_type=FrameType.REQUEST, request_id=1, payload=oversized)


@pytest.mark.skipif(sys.platform != "win32", reason="Named Pipe IPC requires Windows")
def test_named_pipe_server_health_check_roundtrip(tmp_path: Path):
    """NamedPipeServer and NamedPipeClient communicate cleanly over Win32 Named Pipe."""
    pipe_name = r"\\.\pipe\test-caelus-ipc-roundtrip-01"
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db")),
        obsidian=ObsidianConfig(enabled=False),
    )
    core = CaelusCoreService(cfg=cfg, user_sid="test-sid-roundtrip", enforce_mutex=False)

    server = NamedPipeServer(core_service=core, pipe_name=pipe_name)
    server.start()

    try:
        with NamedPipeClient(pipe_name=pipe_name, timeout=2.0) as client:
            hc = client.health_check()
            assert isinstance(hc, dict)
            assert hc["user_sid"] == "test-sid-roundtrip"
            assert hc["version"] == __version__
    finally:
        server.stop()


@pytest.mark.skipif(sys.platform != "win32", reason="Named Pipe IPC requires Windows")
def test_named_pipe_client_actionable_error_when_daemon_stopped():
    """Client raises PipeConnectionError with exact actionable start command when daemon is absent."""
    non_existent = r"\\.\pipe\caelus-ipc-definitely-not-running-999"
    client = NamedPipeClient(pipe_name=non_existent, timeout=0.2)

    with pytest.raises(PipeConnectionError, match="Caelus daemon is not running. Start with 'caelus daemon start'"):
        client.connect()


@pytest.mark.skipif(sys.platform != "win32", reason="Named Pipe IPC requires Windows")
def test_named_pipe_streaming_turn(tmp_path: Path):
    """NamedPipeServer streams token deltas to NamedPipeClient until STREAM_END."""
    pipe_name = r"\\.\pipe\test-caelus-ipc-stream-02"
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db")),
        obsidian=ObsidianConfig(enabled=False),
    )

    mock_gateway = MagicMock(spec=ModelGateway)
    mock_gateway.policy = RoutingPolicy.LOCAL_ONLY

    async def fake_stream_chat(*args, **kwargs):
        for tok in ["Streaming", " over", " named", " pipe!"]:
            yield ChatChunk(text_delta=tok)

    mock_gateway.stream_chat = fake_stream_chat

    core = CaelusCoreService(cfg=cfg, gateway=mock_gateway, user_sid="test-sid-stream", enforce_mutex=False)
    asyncio.run(core.start())

    server = NamedPipeServer(core_service=core, pipe_name=pipe_name)
    server.start()

    try:
        with NamedPipeClient(pipe_name=pipe_name, timeout=2.0) as client:
            tokens = list(client.stream_turn("Test prompt"))
            assert "".join(tokens) == "Streaming over named pipe!"
    finally:
        server.stop()
        asyncio.run(core.stop())


@pytest.mark.skipif(sys.platform != "win32", reason="Named Pipe IPC requires Windows")
def test_concurrent_named_pipe_clients(tmp_path: Path):
    """Multiple concurrent clients can query NamedPipeServer without blocking."""
    pipe_name = r"\\.\pipe\test-caelus-ipc-concurrent-03"
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db")),
        obsidian=ObsidianConfig(enabled=False),
    )
    core = CaelusCoreService(cfg=cfg, user_sid="test-sid-concurrent", enforce_mutex=False)

    server = NamedPipeServer(core_service=core, pipe_name=pipe_name)
    server.start()

    results = []
    errors = []

    def client_worker():
        try:
            with NamedPipeClient(pipe_name=pipe_name, timeout=3.0) as client:
                res = client.health_check()
                results.append(res["user_sid"])
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=client_worker) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=3.0)

    try:
        assert len(errors) == 0, f"Concurrent client errors: {errors}"
        assert len(results) == 5
        assert all(sid == "test-sid-concurrent" for sid in results)
    finally:
        server.stop()
