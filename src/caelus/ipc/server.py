"""Win32 Named Pipe Server for Caelus IPC.

Hosts a secure local Named Pipe listener connecting clients (CLI, UI)
to the headless CaelusCoreService.
Enforces DACL isolation to the current user SID and rejects remote clients.
"""

from __future__ import annotations

import asyncio
import json
import logging
import msvcrt
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional

import ctypes
from ctypes import wintypes

from caelus.agent.orchestrator import (
    StatusUpdate,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnCompleted,
    TurnError,
    TurnReset,
)
from caelus.core.service import CaelusCoreService, get_user_sid
from caelus.gateway.router import RoutingPolicy
from caelus.ipc.protocol import Frame, FrameType, ProtocolError
from caelus.protocols import CaelusError

logger = logging.getLogger(__name__)

# Win32 Named Pipe Constants
PIPE_ACCESS_DUPLEX = 0x00000003
FILE_FLAG_OVERLAPPED = 0x40000000
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
PIPE_UNLIMITED_INSTANCES = 255
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_PIPE_CONNECTED = 535
ERROR_BROKEN_PIPE = 109
ERROR_NO_DATA = 232


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


if sys.platform == "win32":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    kernel32.CreateNamedPipeW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SECURITY_ATTRIBUTES),
    ]
    kernel32.CreateNamedPipeW.restype = wintypes.HANDLE

    kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    kernel32.ConnectNamedPipe.restype = wintypes.BOOL

    kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    kernel32.DisconnectNamedPipe.restype = wintypes.BOOL

    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG),
    ]
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
else:
    kernel32 = None
    advapi32 = None


class NamedPipeServer:
    """Duplex Win32 Named Pipe server routing requests to CaelusCoreService."""

    def __init__(
        self,
        core_service: CaelusCoreService,
        pipe_name: Optional[str] = None,
        user_sid: Optional[str] = None,
    ) -> None:
        self.core_service = core_service
        self.user_sid = user_sid or getattr(core_service, "user_sid", None) or get_user_sid()
        self.pipe_name = pipe_name or f"\\\\.\\pipe\\caelus-ipc-{self.user_sid}"
        self._running = False
        self._listener_thread: Optional[threading.Thread] = None
        self._active_clients: List[threading.Thread] = []
        self._lock = threading.Lock()
        self._p_sd: Optional[ctypes.c_void_p] = None
        self._sa: Optional[SECURITY_ATTRIBUTES] = None
        self._init_security_descriptor()

    def _init_security_descriptor(self) -> None:
        """Constructs a SECURITY_ATTRIBUTES descriptor granting GRGW to current user SID."""
        if advapi32 is None:
            return

        p_sd = ctypes.c_void_p()
        sddl = f"D:(A;;GRGW;;;{self.user_sid})"
        # SDDL_REVISION_1 = 1
        res = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(p_sd), None)
        if res and p_sd.value:
            self._p_sd = p_sd
            sa = SECURITY_ATTRIBUTES()
            sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
            sa.lpSecurityDescriptor = p_sd
            sa.bInheritHandle = False
            self._sa = sa
        else:
            logger.warning("Could not compile security descriptor for SID %s; using default", self.user_sid)

    def start(self) -> None:
        """Starts the background pipe listener thread."""
        if self._running:
            return
        self._running = True
        self._listener_thread = threading.Thread(target=self._listener_loop, daemon=True, name="CaelusPipeListener")
        self._listener_thread.start()
        logger.info("NamedPipeServer listening on %s (User SID: %s)", self.pipe_name, self.user_sid)

    def stop(self) -> None:
        """Stops the listener and disconnects all clients."""
        if not self._running:
            return
        self._running = False

        # Wake listener by attempting to connect or closing descriptor
        try:
            with open(self.pipe_name, "r+b", buffering=0) as f:
                pass
        except Exception:
            pass

        if self._listener_thread and self._listener_thread.is_alive():
            self._listener_thread.join(timeout=1.0)

        with self._lock:
            clients = list(self._active_clients)
        for client in clients:
            if client.is_alive():
                client.join(timeout=0.5)

        if kernel32 and self._p_sd:
            try:
                kernel32.LocalFree(self._p_sd)
            except Exception:
                pass
            self._p_sd = None

        logger.info("NamedPipeServer stopped cleanly.")

    def _listener_loop(self) -> None:
        """Accepts incoming client connections and spawns worker threads."""
        open_mode = PIPE_ACCESS_DUPLEX
        pipe_mode = PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS

        while self._running:
            sa_ptr = ctypes.byref(self._sa) if self._sa is not None else None
            h_pipe = kernel32.CreateNamedPipeW(
                self.pipe_name,
                open_mode,
                pipe_mode,
                PIPE_UNLIMITED_INSTANCES,
                65536,  # out buffer size
                65536,  # in buffer size
                0,      # default timeout
                sa_ptr,
            )

            if h_pipe == INVALID_HANDLE_VALUE or h_pipe == 0 or h_pipe == -1:
                if self._running:
                    err = ctypes.get_last_error()
                    logger.error("CreateNamedPipeW failed: error %s", err)
                    time.sleep(0.1)
                continue

            connected = kernel32.ConnectNamedPipe(h_pipe, None)
            err = ctypes.get_last_error()

            if not connected and err == ERROR_PIPE_CONNECTED:
                connected = True

            if not self._running:
                kernel32.CloseHandle(h_pipe)
                break

            if connected:
                client_thread = threading.Thread(
                    target=self._handle_client,
                    args=(h_pipe,),
                    daemon=True,
                    name=f"CaelusPipeClient-{h_pipe}",
                )
                with self._lock:
                    self._active_clients.append(client_thread)
                client_thread.start()
            else:
                kernel32.CloseHandle(h_pipe)

    def _handle_client(self, h_pipe: Any) -> None:
        """Processes request frames from a single connected client session."""
        try:
            fd = msvcrt.open_osfhandle(h_pipe, 0)
            stream = os.fdopen(fd, "r+b", buffering=0)
        except Exception as e:
            logger.error("Failed opening file descriptor for pipe handle: %s", e)
            try:
                kernel32.CloseHandle(h_pipe)
            except Exception:
                pass
            return

        try:
            while self._running:
                try:
                    frame = Frame.read_from_stream(stream)
                except ProtocolError as pe:
                    logger.warning("Protocol error reading frame: %s", pe)
                    err_frame = Frame(
                        frame_type=FrameType.ERROR,
                        request_id=0,
                        payload={"error": "PROTOCOL_ERROR", "message": str(pe)},
                    )
                    stream.write(err_frame.serialize())
                    break
                except Exception:
                    break

                if frame is None:
                    break  # Client closed pipe

                if frame.frame_type == FrameType.HEARTBEAT:
                    pong = Frame(frame_type=FrameType.HEARTBEAT, request_id=frame.request_id, payload={"status": "pong"})
                    stream.write(pong.serialize())

                elif frame.frame_type == FrameType.REQUEST:
                    self._dispatch_rpc_request(stream, frame)

        finally:
            try:
                stream.close()
            except Exception:
                pass
            with self._lock:
                current_thread = threading.current_thread()
                if current_thread in self._active_clients:
                    self._active_clients.remove(current_thread)

    def _dispatch_rpc_request(self, stream: Any, frame: Frame) -> None:
        """Dispatches JSON-RPC 2.0 requests to CaelusCoreService."""
        req_id = frame.request_id
        try:
            rpc = frame.payload_json() or {}
        except Exception as e:
            err_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32700, "message": f"Parse error: {e}"}},
            )
            stream.write(err_frame.serialize())
            return

        method = rpc.get("method")
        params = rpc.get("params", {})

        if method == "caelus.health_check":
            res = self.core_service.health_check()
            resp_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={"jsonrpc": "2.0", "id": req_id, "result": res},
            )
            stream.write(resp_frame.serialize())

        elif method == "caelus.stop":
            resp_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={"jsonrpc": "2.0", "id": req_id, "result": {"status": "stopping"}},
            )
            stream.write(resp_frame.serialize())
            threading.Thread(target=self._async_stop_core, daemon=True).start()

        elif method == "caelus.dispatch_turn":
            self._handle_dispatch_turn(stream, req_id, params)

        elif method == "caelus.set_companion":
            cid = params.get("companion_id", "satura")
            comp = self.core_service.set_active_companion(cid)
            resp_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"companion_id": comp.id, "name": comp.name, "voice_id": comp.voice_id},
                },
            )
            stream.write(resp_frame.serialize())

        elif method == "caelus.get_companion":
            comp = self.core_service.get_active_companion()
            resp_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"companion_id": comp.id, "name": comp.name, "voice_id": comp.voice_id},
                },
            )
            stream.write(resp_frame.serialize())

        elif method == "caelus.list_models":
            res = self.core_service.list_local_models()
            resp_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={"jsonrpc": "2.0", "id": req_id, "result": res},
            )
            stream.write(resp_frame.serialize())

        elif method == "caelus.set_model":
            model_name = params.get("model", "")
            try:
                active = self.core_service.set_local_model(model_name)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"active_model": active}}
            except ValueError as ve:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
            resp_frame = Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload)
            stream.write(resp_frame.serialize())

        else:
            err_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method '{method}' not found"}},
            )
            stream.write(err_frame.serialize())

    def _async_stop_core(self) -> None:
        asyncio.run(self.core_service.stop())

    def _handle_dispatch_turn(self, stream: Any, req_id: int, params: Dict[str, Any]) -> None:
        """Streams a conversation turn to the client frame-by-frame."""
        prompt = params.get("prompt", "")
        session_id = params.get("session_id", "default")
        companion_id = params.get("companion_id")
        routing_policy_str = params.get("routing_policy")
        allow_cloud_fallback = bool(params.get("allow_cloud_fallback", False))

        policy = None
        if routing_policy_str:
            try:
                policy = RoutingPolicy(routing_policy_str.lower())
            except Exception:
                pass

        async def _run():
            try:
                async for event in self.core_service.dispatch_turn(
                    prompt=prompt,
                    session_id=session_id,
                    routing_policy=policy,
                    allow_cloud_fallback=allow_cloud_fallback,
                    companion_id=companion_id,
                ):
                    if isinstance(event, TokenChunk):
                        chunk_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={"event": "token", "text": event.text},
                        )
                        stream.write(chunk_frame.serialize())

                    elif isinstance(event, StatusUpdate):
                        status_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={"event": "status", "status": event.status},
                        )
                        stream.write(status_frame.serialize())

                    elif isinstance(event, ToolRequested):
                        tr_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={"event": "tool_requested", "tool": event.tool_call.name},
                        )
                        stream.write(tr_frame.serialize())

                    elif isinstance(event, ToolExecuted):
                        te_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={"event": "tool_executed", "result": event.result},
                        )
                        stream.write(te_frame.serialize())

                    elif isinstance(event, TurnError):
                        err_frame = Frame(
                            frame_type=FrameType.ERROR,
                            request_id=req_id,
                            payload={"error": event.error_type, "message": event.error},
                        )
                        stream.write(err_frame.serialize())

                # End of stream marker
                end_frame = Frame(
                    frame_type=FrameType.STREAM_END,
                    request_id=req_id,
                    payload={"status": "completed"},
                )
                stream.write(end_frame.serialize())

            except Exception as e:
                logger.error("Exception during turn dispatch over IPC: %s", e)
                err_frame = Frame(
                    frame_type=FrameType.ERROR,
                    request_id=req_id,
                    payload={"error": "TURN_ERROR", "message": str(e)},
                )
                stream.write(err_frame.serialize())

        asyncio.run(_run())
