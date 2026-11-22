"""Win32 Named Pipe Client for Caelus IPC.

Connects to the background Caelus daemon over the secure user-isolated pipe.
Supports synchronous JSON-RPC calls and token streaming.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any, Dict, Iterator, Optional

from caelus.core.service import get_user_sid
from caelus.ipc.protocol import Frame, FrameType, ProtocolError
from caelus.protocols import CaelusError

logger = logging.getLogger(__name__)


class PipeConnectionError(CaelusError):
    """Raised when the client cannot connect to the Caelus daemon named pipe."""
    pass


class NamedPipeClient:
    """Client for communicating with CaelusCoreService over a local Win32 Named Pipe."""

    def __init__(
        self,
        pipe_name: Optional[str] = None,
        user_sid: Optional[str] = None,
        timeout: float = 3.0,
    ) -> None:
        self.user_sid = user_sid or get_user_sid()
        self.pipe_name = pipe_name or f"\\\\.\\pipe\\caelus-ipc-{self.user_sid}"
        self.timeout = timeout
        self._stream: Any = None
        self._req_id_counter = 0

    def connect(self, timeout: Optional[float] = None) -> None:
        """Connects to the named pipe, raising PipeConnectionError if daemon is unavailable."""
        if self._stream is not None:
            return

        wait_time = timeout if timeout is not None else self.timeout
        start = time.perf_counter()

        while True:
            try:
                # Open pipe in unbuffered read/write binary mode
                self._stream = open(self.pipe_name, "r+b", buffering=0)
                return
            except (FileNotFoundError, OSError) as e:
                if (time.perf_counter() - start) >= wait_time:
                    raise PipeConnectionError(
                        "Error: Caelus daemon is not running. "
                        "Start with 'caelus daemon start' or launch Caelus Desktop."
                    ) from e
                time.sleep(0.05)

    def close(self) -> None:
        """Closes the client connection."""
        if self._stream is not None:
            try:
                self._stream.close()
            except Exception:
                pass
            self._stream = None

    def __enter__(self) -> "NamedPipeClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _next_req_id(self) -> int:
        self._req_id_counter = (self._req_id_counter + 1) & 0xFFFFFFFF
        return self._req_id_counter

    def call(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        """Executes a synchronous JSON-RPC request and returns the result."""
        self.connect()
        req_id = self._next_req_id()

        rpc_payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        }
        req_frame = Frame(
            frame_type=FrameType.REQUEST,
            request_id=req_id,
            payload=rpc_payload,
        )
        self._stream.write(req_frame.serialize())

        # Wait for response frame
        resp_frame = Frame.read_from_stream(self._stream)
        if resp_frame is None:
            raise PipeConnectionError("Pipe disconnected unexpectedly while awaiting response")

        if resp_frame.frame_type == FrameType.ERROR:
            err_data = resp_frame.payload_json() or {}
            raise CaelusError(err_data.get("message", "Unknown IPC transport error"))

        resp_data = resp_frame.payload_json() or {}
        if "error" in resp_data:
            err_info = resp_data["error"]
            raise CaelusError(err_info.get("message", "JSON-RPC error"))

        return resp_data.get("result")

    def stream_turn(
        self,
        prompt: str,
        session_id: str = "default",
        routing_policy: Optional[str] = None,
        allow_cloud_fallback: bool = False,
    ) -> Iterator[str]:
        """Dispatches a turn to the daemon and yields text token deltas as they stream."""
        self.connect()
        req_id = self._next_req_id()

        params = {
            "prompt": prompt,
            "session_id": session_id,
            "routing_policy": routing_policy,
            "allow_cloud_fallback": allow_cloud_fallback,
        }
        rpc_payload = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": "caelus.dispatch_turn",
            "params": params,
        }
        req_frame = Frame(
            frame_type=FrameType.REQUEST,
            request_id=req_id,
            payload=rpc_payload,
        )
        self._stream.write(req_frame.serialize())

        while True:
            frame = Frame.read_from_stream(self._stream)
            if frame is None:
                raise PipeConnectionError("Pipe connection closed prematurely during streaming")

            if frame.frame_type == FrameType.STREAM_DELTA:
                data = frame.payload_json()
                if isinstance(data, dict):
                    token = data.get("text", "")
                    if token:
                        yield token
                elif isinstance(data, str):
                    yield data

            elif frame.frame_type == FrameType.STREAM_END:
                break

            elif frame.frame_type == FrameType.ERROR:
                err_data = frame.payload_json() or {}
                raise CaelusError(err_data.get("message", "Error during streaming turn"))

    def health_check(self) -> Dict[str, Any]:
        """Retrieves daemon health diagnostics."""
        return self.call("caelus.health_check")
