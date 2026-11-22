"""Caelus Win32 Named Pipe IPC module."""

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

__all__ = [
    "Frame",
    "FrameType",
    "FrameTooLargeError",
    "ProtocolError",
    "HEADER_SIZE",
    "MAGIC",
    "MAX_PAYLOAD_SIZE",
    "VERSION_1",
    "NamedPipeServer",
    "NamedPipeClient",
    "PipeConnectionError",
]
