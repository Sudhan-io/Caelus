"""Win32 Named Pipe Binary Framing and JSON-RPC Protocol.

Defines the 16-byte binary frame header, frame types, serialization,
parsing, and JSON-RPC dispatch schemas.
"""

from __future__ import annotations

import json
import struct
from enum import IntEnum
from typing import Any, Dict, Optional, Tuple, Union

from caelus.protocols import CaelusError

# 16-byte frame header layout (Big-Endian):
# Bytes 0-3:   Magic bytes b"CAEL" (0x43, 0x41, 0x45, 0x4C)
# Bytes 4-5:   Protocol version (uint16) = 0x0001
# Bytes 6-7:   Frame type (uint16)
# Bytes 8-11:  Request ID (uint32)
# Bytes 12-15: Payload length in bytes (uint32)
HEADER_FORMAT = ">4sHHII"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)  # exactly 16 bytes
MAGIC = b"CAEL"
VERSION_1 = 0x0001
MAX_PAYLOAD_SIZE = 16 * 1024 * 1024  # 16 MB max frame size safety limit


class ProtocolError(CaelusError):
    """Raised when frame parsing, magic check, or framing validation fails."""
    pass


class FrameTooLargeError(ProtocolError):
    """Raised when frame payload exceeds maximum allowable length."""
    pass


class FrameType(IntEnum):
    """IPC Frame Types."""
    REQUEST = 0x0001           # JSON-RPC 2.0 Request
    RESPONSE = 0x0002          # JSON-RPC 2.0 Response
    STREAM_DELTA = 0x0003      # Streaming token or status delta
    STREAM_END = 0x0004        # Streaming turn completed marker
    HEARTBEAT = 0x0005         # Health/ping frame
    ERROR = 0x0006             # Transport or processing error
    EVENT_PUSH = 0x0007        # Daemon-initiated push event (telemetry, shadow_rules, ambient_notice)
    APPROVAL_REQUEST = 0x0008  # Daemon -> client Tier 2/3 approval prompt
    APPROVAL_RESPONSE = 0x0009 # Client -> daemon approval decision
    CANCEL_TURN = 0x000A       # Client -> daemon active turn cancellation


class Frame:
    """A single framed IPC message unit with 16-byte binary header and payload."""

    def __init__(
        self,
        frame_type: Union[FrameType, int],
        request_id: int,
        payload: Union[bytes, str, Dict[str, Any]] = b"",
        version: int = VERSION_1,
    ) -> None:
        self.version = version
        self.frame_type = FrameType(frame_type)
        self.request_id = request_id

        if isinstance(payload, dict):
            self.payload_bytes = json.dumps(payload).encode("utf-8")
        elif isinstance(payload, str):
            self.payload_bytes = payload.encode("utf-8")
        elif isinstance(payload, bytes):
            self.payload_bytes = payload
        else:
            self.payload_bytes = str(payload).encode("utf-8")

        if len(self.payload_bytes) > MAX_PAYLOAD_SIZE:
            raise FrameTooLargeError(
                f"Payload size {len(self.payload_bytes)} exceeds limit {MAX_PAYLOAD_SIZE}"
            )

    @property
    def payload_length(self) -> int:
        return len(self.payload_bytes)

    def serialize(self) -> bytes:
        """Packs the 16-byte binary header followed by the payload bytes."""
        header = struct.pack(
            HEADER_FORMAT,
            MAGIC,
            self.version,
            int(self.frame_type),
            self.request_id,
            self.payload_length,
        )
        return header + self.payload_bytes

    def payload_json(self) -> Any:
        """Decodes payload bytes as a JSON object or value."""
        if not self.payload_bytes:
            return None
        return json.loads(self.payload_bytes.decode("utf-8"))

    def payload_str(self) -> str:
        """Decodes payload bytes as UTF-8 string."""
        return self.payload_bytes.decode("utf-8", errors="replace")

    @classmethod
    def parse_header(cls, header_bytes: bytes) -> Tuple[int, FrameType, int, int]:
        """Parses and validates 16-byte header bytes.

        Returns:
            (version, frame_type, request_id, payload_length)
        """
        if len(header_bytes) < HEADER_SIZE:
            raise ProtocolError(f"Header too short: expected {HEADER_SIZE} bytes, got {len(header_bytes)}")

        magic, version, ftype_val, req_id, length = struct.unpack(HEADER_FORMAT, header_bytes)

        if magic != MAGIC:
            raise ProtocolError(f"Invalid frame magic: expected {MAGIC!r}, got {magic!r}")

        if version != VERSION_1:
            raise ProtocolError(f"Unsupported protocol version: {version}")

        try:
            frame_type = FrameType(ftype_val)
        except ValueError:
            raise ProtocolError(f"Unknown frame type: 0x{ftype_val:04X}")

        if length > MAX_PAYLOAD_SIZE:
            raise FrameTooLargeError(f"Frame payload length {length} exceeds maximum {MAX_PAYLOAD_SIZE}")

        return (version, frame_type, req_id, length)

    @classmethod
    def read_from_stream(cls, stream: Any) -> Optional[Frame]:
        """Synchronously reads exactly one frame from a binary I/O stream."""
        header_data = bytearray()
        while len(header_data) < HEADER_SIZE:
            chunk = stream.read(HEADER_SIZE - len(header_data))
            if not chunk:
                if len(header_data) == 0:
                    return None  # Clean EOF
                raise ProtocolError("Unexpected EOF while reading frame header")
            header_data.extend(chunk)

        version, frame_type, req_id, length = cls.parse_header(bytes(header_data))

        payload_data = bytearray()
        while len(payload_data) < length:
            chunk = stream.read(length - len(payload_data))
            if not chunk:
                raise ProtocolError(f"Unexpected EOF while reading frame payload ({len(payload_data)}/{length})")
            payload_data.extend(chunk)

        frame = cls(
            frame_type=frame_type,
            request_id=req_id,
            payload=bytes(payload_data),
            version=version,
        )
        return frame
