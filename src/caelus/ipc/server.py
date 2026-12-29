"""Win32 Named Pipe Server for Caelus IPC.

Hosts a secure local Named Pipe listener connecting clients (CLI, UI)
to the headless CaelusCoreService.
Enforces DACL isolation to the current user SID and rejects remote clients.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import contextvars
import json
import logging
import math
import msvcrt
import os
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

_CURRENT_TURN_CTX: contextvars.ContextVar[Optional[Tuple[Any, str]]] = contextvars.ContextVar(
    "_CURRENT_TURN_CTX", default=None
)

import ctypes
from ctypes import wintypes

from caelus.agent.orchestrator import (
    StatusUpdate,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnCancelled,
    TurnCompleted,
    TurnError,
    TurnReset,
)
from caelus.core.service import CaelusCoreService, get_user_sid
from caelus.gateway.router import RoutingPolicy
from caelus.ipc.protocol import Frame, FrameType, ProtocolError
from caelus.protocols import CaelusError
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.audit_ledger import sanitize_audit_arguments
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.win32_types import configure_advapi32, configure_kernel32

logger = logging.getLogger(__name__)


def _safe_int(val: Any, default: int) -> int:
    """Safely coerce an RPC parameter value to int, returning default on None/invalid input."""
    if val is None or isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _safe_float(
    val: Any,
    default: Optional[float],
    min_val: float = 0.0,
    max_val: float = 1e6,
) -> Optional[float]:
    """Coerce val to a finite bounded float, rejecting bool/NaN/inf/out-of-range."""
    if val is None:
        return default
    if isinstance(val, bool) or not isinstance(val, (int, float, str)):
        raise ValueError(f"Expected finite number, got {type(val).__name__}.")
    try:
        num = float(val)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid float parameter: {val!r}") from exc
    if not math.isfinite(num) or num < min_val or num > max_val:
        raise ValueError(f"Float parameter {num!r} out of bounds [{min_val}, {max_val}].")
    return num

# Win32 Named Pipe Constants
PIPE_ACCESS_DUPLEX = 0x00000003
FILE_FLAG_OVERLAPPED = 0x40000000
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
PIPE_UNLIMITED_INSTANCES = 255
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
ERROR_PIPE_CONNECTED = 535
ERROR_IO_PENDING = 997
ERROR_BROKEN_PIPE = 109
ERROR_NO_DATA = 232
WAIT_OBJECT_0 = 0
INFINITE = 0xFFFFFFFF


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


if sys.platform == "win32":
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    configure_kernel32(kernel32, security_attributes=SECURITY_ATTRIBUTES, overlapped=OVERLAPPED)
    configure_advapi32(advapi32)

else:
    kernel32 = None
    advapi32 = None


class _OverlappedPipeStream:
    """Binary stream wrapper over a FILE_FLAG_OVERLAPPED Win32 Named Pipe handle."""

    def __init__(self, h_pipe: Any) -> None:
        self._h_pipe = h_pipe
        self._read_event = kernel32.CreateEventW(None, True, False, None)
        self._write_event = kernel32.CreateEventW(None, True, False, None)
        self._shutdown_event = kernel32.CreateEventW(None, True, False, None)
        self._write_lock = threading.Lock()
        self._closed = False
        self._io_lock = threading.Lock()
        self._active_io = 0
        self._io_done = threading.Condition(self._io_lock)
        self._handles_closed = False

    def _begin_io(self) -> Optional[Any]:
        with self._io_lock:
            if self._closed or not self._h_pipe:
                return None
            self._active_io += 1
            return self._h_pipe

    def _finalize_handles_locked(self) -> None:
        if self._handles_closed or self._active_io > 0 or not self._closed:
            return
        self._handles_closed = True
        if self._h_pipe:
            kernel32.CancelIoEx(self._h_pipe, None)
            kernel32.DisconnectNamedPipe(self._h_pipe)
            kernel32.CloseHandle(self._h_pipe)
            self._h_pipe = None
        for ev_attr in ("_read_event", "_write_event", "_shutdown_event"):
            ev = getattr(self, ev_attr, None)
            if ev:
                kernel32.CloseHandle(ev)
                setattr(self, ev_attr, None)

    def _end_io(self) -> None:
        with self._io_lock:
            self._active_io = max(0, self._active_io - 1)
            if self._active_io == 0:
                self._finalize_handles_locked()
                self._io_done.notify_all()

    def read(self, n: int) -> bytes:
        if n <= 0:
            return b""
        h_pipe = self._begin_io()
        if h_pipe is None:
            return b""
        try:
            buf = (ctypes.c_ubyte * n)()
            ov = OVERLAPPED()
            ov.hEvent = self._read_event
            kernel32.ResetEvent(self._read_event)
            bytes_read = wintypes.DWORD(0)
            ok = kernel32.ReadFile(h_pipe, buf, n, ctypes.byref(bytes_read), ctypes.byref(ov))
            if not ok:
                err = ctypes.get_last_error()
                if err != ERROR_IO_PENDING:
                    return b""
                handles = (wintypes.HANDLE * 2)(self._read_event, self._shutdown_event)
                wait = kernel32.WaitForMultipleObjects(2, handles, False, INFINITE)
                if wait == WAIT_OBJECT_0:
                    transferred = wintypes.DWORD(0)
                    if not kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(transferred), True):
                        return b""
                    return bytes(buf[: transferred.value])
                kernel32.CancelIoEx(h_pipe, ctypes.byref(ov))
                dummy = wintypes.DWORD(0)
                kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(dummy), True)
                return b""
            transferred = wintypes.DWORD(0)
            if not kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(transferred), True):
                return bytes(buf[: bytes_read.value])
            return bytes(buf[: transferred.value])
        finally:
            self._end_io()

    def write(self, data: bytes) -> int:
        if not data:
            return 0
        with self._write_lock:
            h_pipe = self._begin_io()
            if h_pipe is None:
                raise OSError("Pipe stream closed")
            try:
                view = memoryview(data)
                total = 0
                while total < len(data):
                    if self._closed:
                        raise OSError("Pipe stream closed")
                    chunk = bytes(view[total:])
                    c_buf = (ctypes.c_ubyte * len(chunk)).from_buffer_copy(chunk)
                    ov = OVERLAPPED()
                    ov.hEvent = self._write_event
                    kernel32.ResetEvent(self._write_event)
                    written = wintypes.DWORD(0)
                    ok = kernel32.WriteFile(
                        h_pipe, c_buf, len(chunk), ctypes.byref(written), ctypes.byref(ov)
                    )
                    if not ok:
                        err = ctypes.get_last_error()
                        if err != ERROR_IO_PENDING:
                            raise OSError(f"WriteFile failed with error {err}")
                        handles = (wintypes.HANDLE * 2)(self._write_event, self._shutdown_event)
                        wait = kernel32.WaitForMultipleObjects(2, handles, False, 5000)
                        if wait == WAIT_OBJECT_0:
                            transferred = wintypes.DWORD(0)
                            if not kernel32.GetOverlappedResult(
                                h_pipe, ctypes.byref(ov), ctypes.byref(transferred), True
                            ):
                                raise OSError(f"GetOverlappedResult(write) failed: {ctypes.get_last_error()}")
                            total += transferred.value
                        else:
                            kernel32.CancelIoEx(h_pipe, ctypes.byref(ov))
                            dummy = wintypes.DWORD(0)
                            kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(dummy), True)
                            raise OSError("Pipe write aborted or timed out")
                    else:
                        transferred = wintypes.DWORD(0)
                        if kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(transferred), True):
                            total += transferred.value
                        else:
                            total += written.value
                return total
            finally:
                self._end_io()

    def flush(self) -> None:
        return None

    def close(self) -> None:
        with self._io_lock:
            if self._closed:
                return
            self._closed = True
            if self._shutdown_event:
                kernel32.SetEvent(self._shutdown_event)
            if self._h_pipe:
                kernel32.CancelIoEx(self._h_pipe, None)
            deadline = time.monotonic() + 2.0
            while self._active_io > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._io_done.wait(timeout=remaining)
            self._finalize_handles_locked()


class NamedPipeServer:
    """Duplex Win32 Named Pipe server routing requests to CaelusCoreService."""

    def __init__(
        self,
        core_service: CaelusCoreService,
        pipe_name: Optional[str] = None,
        user_sid: Optional[str] = None,
        loop: Optional[asyncio.AbstractEventLoop] = None,
    ) -> None:
        self.core_service = core_service
        self.user_sid = user_sid or getattr(core_service, "user_sid", None) or get_user_sid()
        self.pipe_name = pipe_name or f"\\\\.\\pipe\\caelus-ipc-{self.user_sid}"
        self._running = False
        self._stopped = False
        self._rpc_executor = ThreadPoolExecutor(max_workers=8, thread_name_prefix="caelus-rpc")
        self._listener_thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = loop
        self._owns_loop: bool = loop is None
        self._loop_thread: Optional[threading.Thread] = None
        self._active_clients: List[threading.Thread] = []
        self._client_streams: Dict[int, tuple[Any, threading.Lock]] = {}
        self._pending_approvals: Dict[str, Tuple[asyncio.Future[Dict[str, Any]], Optional[Any], str]] = {}
        self._active_turns: Dict[str, Any] = {}
        self._lock = threading.Lock()
        self._p_sd: Optional[wintypes.LPVOID] = None
        self._sa: Optional[SECURITY_ATTRIBUTES] = None
        self._register_approval_handler()
        if hasattr(self.core_service, "register_event_sink"):
            self.core_service.register_event_sink(self.push_event)

    def _register_approval_handler(self) -> None:
        """Registers the duplex pipe approval handler on CaelusCoreService's ApprovalManager."""
        fw = getattr(self.core_service, "firewall", None)
        am = getattr(fw, "approval_manager", None) if fw is not None else None
        if am is not None and hasattr(am, "register_handler"):
            am.register_handler(self._ipc_approval_handler)

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        """Ensures the persistent background asyncio loop is running."""
        with self._lock:
            if self._stopped:
                raise RuntimeError("NamedPipeServer is stopped")
            if self._loop is not None and not self._loop.is_closed():
                return self._loop
            loop = asyncio.new_event_loop()
            ready = threading.Event()

            def _run_loop() -> None:
                asyncio.set_event_loop(loop)
                ready.set()
                loop.run_forever()

            t = threading.Thread(target=_run_loop, daemon=True, name="CaelusIpcLoop")
            t.start()
            ready.wait(timeout=2.0)
            self._owns_loop = True
            self._loop = loop
            self._loop_thread = t
            return loop

    @staticmethod
    def _write_all(stream: Any, data: bytes) -> None:
        view = memoryview(data)
        total = 0
        while total < len(data):
            written = stream.write(view[total:])
            if written is None:
                # BytesIO / buffered mocks may return None or full int
                break
            if written <= 0:
                raise OSError("Short write on IPC pipe stream")
            total += written

    def _write_frame(self, stream: Any, frame: Frame) -> bool:
        """Thread-safe full-frame write to a client stream."""
        with self._lock:
            entry = self._client_streams.get(id(stream))
            write_lock = entry[1] if entry is not None else None
        try:
            data = frame.serialize()
            if write_lock is not None:
                with write_lock:
                    self._write_all(stream, data)
            else:
                self._write_all(stream, data)
            return True
        except Exception as exc:
            logger.debug("Pipe frame write failed: %s", exc)
            return False

    def push_event(self, event: str, data: Dict[str, Any]) -> int:
        """Broadcasts an EVENT_PUSH frame to all connected clients."""
        frame = Frame(
            frame_type=FrameType.EVENT_PUSH,
            request_id=0,
            payload={"event": event, "data": data},
        )
        with self._lock:
            streams = [entry[0] for entry in self._client_streams.values()]
        sent = 0
        for st in streams:
            if self._write_frame(st, frame):
                sent += 1
        return sent

    async def _ipc_approval_handler(self, request: ApprovalRequest) -> ApprovalResponse:
        """Forwards Tier 2/3 ApprovalRequest to the originating client and awaits decision."""
        ctx = _CURRENT_TURN_CTX.get()
        origin_stream = ctx[0] if ctx is not None else None
        origin_session = ctx[1] if ctx is not None else "default"

        req_session = getattr(request, "session_id", None)
        if not req_session:
            if ctx is not None:
                req_session = origin_session
            elif hasattr(self.core_service, "get_current_turn_session_id"):
                req_session = self.core_service.get_current_turn_session_id()
        if isinstance(req_session, str) and req_session.startswith("telegram:"):
            bridge = getattr(self.core_service, "telegram_bridge", None)
            if bridge is not None and getattr(bridge, "_running", False):
                if not getattr(request, "session_id", None):
                    try:
                        setattr(request, "session_id", req_session)
                    except Exception:
                        pass
                return await bridge.request_approval(request)

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Dict[str, Any]] = loop.create_future()

        with self._lock:
            self._pending_approvals[request.request_id] = (fut, origin_stream, origin_session)

        risk_level = "medium"
        tier_val = getattr(request.tier, "value", str(request.tier)).lower()
        if "prohibited" in tier_val:
            risk_level = "critical"
        elif "3" in tier_val or "high" in tier_val or "confirm" in tier_val:
            risk_level = "high"
        elif "1" in tier_val:
            risk_level = "low"

        timeout_sec = max(1, int(round((request.expires_at - time.time()) if request.expires_at else 30)))
        from caelus.security.log_scrubber import scrub_secrets_from_string
        explanation = scrub_secrets_from_string(
            request.reason or f"Tool '{request.tool_name}' requires interactive approval."
        )
        safe_args = sanitize_audit_arguments(request.arguments, tool_name=request.tool_name)

        frame = Frame(
            frame_type=FrameType.APPROVAL_REQUEST,
            request_id=0,
            payload={
                "approval_id": request.request_id,
                "tool_name": request.tool_name,
                "arguments": safe_args,
                "risk_level": risk_level,
                "explanation": explanation,
                "timeout_sec": timeout_sec,
                "requires_double_confirmation": bool(request.requires_double_confirmation),
            },
        )

        if origin_stream is not None:
            delivered = self._write_frame(origin_stream, frame)
        else:
            with self._lock:
                streams = [entry[0] for entry in self._client_streams.values()]
            delivered = False
            for st in streams:
                if self._write_frame(st, frame):
                    delivered = True

        if not delivered:
            with self._lock:
                self._pending_approvals.pop(request.request_id, None)
            return ApprovalResponse(
                request_id=request.request_id,
                approved=False,
                reason="No connected IPC client to resolve approval.",
            )

        try:
            payload = await asyncio.wait_for(fut, timeout=float(timeout_sec) + 2.0)
            decision = str(payload.get("decision", "")).strip().lower()
            if not decision:
                approved = bool(payload.get("approved", False))
                decision = "allow_once" if approved else "deny"
            else:
                approved = decision in ("allow_once", "allow_session", "allow", "true")
            if decision == "deny":
                approved = False
            double_confirmed = bool(payload.get("double_confirmed", False))
            if approved and decision == "allow_session" and not request.requires_double_confirmation:
                fw = getattr(self.core_service, "firewall", None)
                if fw is not None and hasattr(fw, "grant_session_allow"):
                    fw.grant_session_allow(
                        request.tool_name,
                        session_id=origin_session,
                        arguments=request.arguments,
                    )
            return ApprovalResponse(
                request_id=request.request_id,
                approved=approved,
                double_confirmed=double_confirmed,
                reason=decision,
            )
        except asyncio.TimeoutError:
            return ApprovalResponse(
                request_id=request.request_id,
                approved=False,
                reason="Approval request timed out over IPC.",
            )
        finally:
            with self._lock:
                self._pending_approvals.pop(request.request_id, None)

    def resolve_approval_payload(self, payload: Dict[str, Any], source_stream: Optional[Any] = None) -> bool:
        """Resolves a pending approval future from an incoming APPROVAL_RESPONSE frame."""
        approval_id = str(payload.get("approval_id") or payload.get("id") or "")
        with self._lock:
            entry = self._pending_approvals.get(approval_id)
        if entry is None:
            return False
        fut, origin_stream, _origin_session = entry
        if origin_stream is not None and source_stream is not None and origin_stream is not source_stream:
            return False
        if fut.done():
            return False
        fut_loop = fut.get_loop()
        if fut_loop.is_running():
            fut_loop.call_soon_threadsafe(lambda: not fut.done() and fut.set_result(payload))
            return True
        return False

    def cancel_active_turn(self, session_id: str, turn_id: Optional[int] = None) -> bool:
        """Cancels active streaming turn(s) matching session_id (and optional turn_id)."""
        with self._lock:
            targets = [
                fut
                for (sid, tid), fut in self._active_turns.items()
                if sid == session_id and (turn_id is None or tid == turn_id)
            ]
        if not targets:
            return False
        for turn_fut in targets:
            if self._loop is not None and self._loop.is_running():
                self._loop.call_soon_threadsafe(turn_fut.cancel)
            else:
                turn_fut.cancel()
        if hasattr(self.core_service, "cancel_active_turn"):
            try:
                self.core_service.cancel_active_turn(session_id)
            except Exception:
                pass
        return True

    def _free_security_descriptor(self) -> None:
        """Frees any allocated security descriptor and clears both _p_sd and _sa."""
        p_sd = self._p_sd
        self._p_sd = None
        self._sa = None
        if kernel32 and p_sd:
            try:
                kernel32.LocalFree(ctypes.cast(p_sd, wintypes.HANDLE))
            except Exception:
                logger.debug("LocalFree failed for security descriptor.", exc_info=True)

    def _init_security_descriptor(self) -> None:
        """Constructs a SECURITY_ATTRIBUTES descriptor granting GRGW to current user SID."""
        self._free_security_descriptor()
        if advapi32 is None:
            if sys.platform == "win32":
                logger.error("advapi32 is unavailable; refusing to bind Named Pipe without DACL.")
                raise RuntimeError("advapi32 is unavailable; cannot compile Named Pipe security descriptor.")
            return

        p_sd = wintypes.LPVOID()
        try:
            sddl = f"D:(D;;GA;;;AN)(A;;GRGW;;;{self.user_sid})"
            # SDDL_REVISION_1 = 1
            res = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                sddl, 1, ctypes.byref(p_sd), None
            )
            err = ctypes.get_last_error() if not res else 0
        except Exception as exc:
            self._p_sd = None
            self._sa = None
            logger.error("Failed compiling security descriptor for SID %s: %s", self.user_sid, exc)
            raise RuntimeError(f"Failed to compile Named Pipe security descriptor: {exc}") from exc

        if not res or not p_sd.value:
            self._p_sd = None
            self._sa = None
            logger.error(
                "Could not compile security descriptor for SID %s (winerror=%s); refusing to bind pipe.",
                self.user_sid,
                err,
            )
            raise RuntimeError(
                f"Could not compile Named Pipe security descriptor for SID {self.user_sid} (error {err})."
            )

        self._p_sd = p_sd
        sa = SECURITY_ATTRIBUTES()
        sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
        sa.lpSecurityDescriptor = p_sd
        sa.bInheritHandle = False
        self._sa = sa

    def _submit_rpc(self, fn: Any) -> None:
        if self._running:
            self._rpc_executor.submit(fn)
        else:
            fn()

    def start(self) -> None:
        """Starts the persistent IPC event loop and background pipe listener thread."""
        if self._running:
            return
        self._stopped = False
        self._init_security_descriptor()
        try:
            self._ensure_loop()
        except Exception:
            self._free_security_descriptor()
            raise
        self._running = True
        self._listener_thread = threading.Thread(target=self._listener_loop, daemon=True, name="CaelusPipeListener")
        self._listener_thread.start()
        logger.info("NamedPipeServer listening on %s (User SID: %s)", self.pipe_name, self.user_sid)

    def stop(self) -> None:
        """Stops the listener, cancels active turns/approvals, and disconnects all clients."""
        if not self._running:
            self._free_security_descriptor()
            return
        self._running = False
        self._stopped = True

        # Cancel any pending approvals and active turns
        with self._lock:
            for aid, entry in list(self._pending_approvals.items()):
                fut = entry[0]
                if not fut.done() and self._loop and self._loop.is_running():
                    self._loop.call_soon_threadsafe(fut.cancel)
            self._pending_approvals.clear()

        with self._lock:
            active_turns = list(self._active_turns.values())
        for t_fut in active_turns:
            try:
                t_fut.cancel()
            except Exception:
                pass

        with self._lock:
            stream_entries = list(self._client_streams.values())
        for st, _wlock in stream_entries:
            try:
                st.close()
            except Exception:
                pass

        # Wake listener by attempting to connect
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

        if self._owns_loop:
            if self._loop is not None and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._loop.stop)
            if self._loop_thread is not None and self._loop_thread.is_alive():
                self._loop_thread.join(timeout=1.0)
            if self._loop is not None and not self._loop.is_closed():
                try:
                    self._loop.close()
                except Exception:
                    pass
        self._loop = None
        self._loop_thread = None

        try:
            self._rpc_executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass

        self._free_security_descriptor()

        logger.info("NamedPipeServer stopped cleanly.")

    def _listener_loop(self) -> None:
        """Accepts incoming client connections and spawns worker threads."""
        if self._sa is None:
            logger.error("Refusing to bind Named Pipe without a compiled security descriptor.")
            raise RuntimeError("Security descriptor must be initialized before creating Named Pipe.")

        open_mode = PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED
        pipe_mode = PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS

        while self._running:
            sa = self._sa
            if sa is None:
                logger.error("Refusing to bind Named Pipe without a compiled security descriptor.")
                raise RuntimeError("Security descriptor cleared while Named Pipe listener is running.")
            sa_ptr = ctypes.byref(sa)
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

            conn_event = kernel32.CreateEventW(None, True, False, None)
            ov = OVERLAPPED()
            ov.hEvent = conn_event
            connected = bool(kernel32.ConnectNamedPipe(h_pipe, ctypes.byref(ov)))
            err = ctypes.get_last_error()

            if not connected:
                if err == ERROR_PIPE_CONNECTED:
                    connected = True
                elif err == ERROR_IO_PENDING:
                    handles = (wintypes.HANDLE * 1)(conn_event)
                    while self._running:
                        wait = kernel32.WaitForMultipleObjects(1, handles, False, 200)
                        if wait == WAIT_OBJECT_0:
                            dummy = wintypes.DWORD(0)
                            connected = bool(
                                kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(dummy), False)
                            )
                            break
                    if not self._running and not connected:
                        kernel32.CancelIoEx(h_pipe, ctypes.byref(ov))
                        dummy = wintypes.DWORD(0)
                        kernel32.GetOverlappedResult(h_pipe, ctypes.byref(ov), ctypes.byref(dummy), True)

            if conn_event:
                kernel32.CloseHandle(conn_event)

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
            stream = _OverlappedPipeStream(h_pipe)
        except Exception as e:
            logger.error("Failed opening overlapped pipe stream: %s", e)
            try:
                kernel32.CloseHandle(h_pipe)
            except Exception:
                pass
            return

        with self._lock:
            self._client_streams[id(stream)] = (stream, threading.Lock())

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
                    self._write_frame(stream, err_frame)
                    break
                except Exception:
                    break

                if frame is None:
                    break  # Client closed pipe

                if frame.frame_type == FrameType.HEARTBEAT:
                    pong = Frame(frame_type=FrameType.HEARTBEAT, request_id=frame.request_id, payload={"status": "pong"})
                    self._write_frame(stream, pong)

                elif frame.frame_type == FrameType.REQUEST:
                    self._dispatch_rpc_request(stream, frame)

                elif frame.frame_type == FrameType.APPROVAL_RESPONSE:
                    try:
                        payload = frame.payload_json() or {}
                        self.resolve_approval_payload(payload, source_stream=stream)
                    except Exception as exc:
                        logger.warning("Invalid APPROVAL_RESPONSE payload: %s", exc)

                elif frame.frame_type == FrameType.CANCEL_TURN:
                    try:
                        payload = frame.payload_json() or {}
                        sess_id = str(payload.get("session_id") or "default")
                        self.cancel_active_turn(sess_id)
                    except Exception as exc:
                        logger.warning("Invalid CANCEL_TURN payload: %s", exc)

        finally:
            with self._lock:
                self._client_streams.pop(id(stream), None)
            self._cleanup_client_approvals(stream)
            try:
                stream.close()
            except Exception:
                pass
            with self._lock:
                current_thread = threading.current_thread()
                if current_thread in self._active_clients:
                    self._active_clients.remove(current_thread)

    def _cleanup_client_approvals(self, stream: Any) -> None:
        """Denies any pending approval futures originating from a disconnected client stream."""
        orphaned_approvals: List[asyncio.Future[Dict[str, Any]]] = []
        with self._lock:
            for aid, entry in list(self._pending_approvals.items()):
                fut, origin_stream, _origin_session = entry
                if origin_stream is stream:
                    self._pending_approvals.pop(aid, None)
                    orphaned_approvals.append(fut)
        for fut in orphaned_approvals:
            if not fut.done():
                fut_loop = fut.get_loop()
                if fut_loop.is_running():
                    fut_loop.call_soon_threadsafe(
                        lambda f=fut: not f.done() and f.set_result(
                            {"decision": "deny", "approved": False, "reason": "IPC client disconnected"}
                        )
                    )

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
            self._write_frame(stream, err_frame)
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
            self._write_frame(stream, resp_frame)

        elif method == "caelus.stop":
            resp_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={"jsonrpc": "2.0", "id": req_id, "result": {"status": "stopping"}},
            )
            self._write_frame(stream, resp_frame)
            threading.Thread(target=self._async_stop_core, daemon=True).start()

        elif method == "caelus.dispatch_turn":
            self._handle_dispatch_turn(stream, req_id, params)

        elif method == "caelus.clear_session":
            def _run_clear_session() -> None:
                fut = None
                try:
                    sid = str(params.get("session_id") or "default") if isinstance(params, dict) else "default"
                    loop = self._ensure_loop()
                    fut = asyncio.run_coroutine_threadsafe(
                        self.core_service.clear_session(sid),
                        loop,
                    )
                    fut.result(timeout=15.0)
                    payload = {"jsonrpc": "2.0", "id": req_id, "result": {"cleared": True, "session_id": sid}}
                except TimeoutError:
                    if fut is not None:
                        fut.cancel()
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "clear_session timed out"}}
                except Exception as exc:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

            self._submit_rpc(_run_clear_session)

        elif method == "caelus.reset_session_tools":
            try:
                sid = str(params.get("session_id") or "default") if isinstance(params, dict) else "default"
                fw = getattr(self.core_service, "firewall", None)
                tracker = getattr(fw, "denial_tracker", None) if fw is not None else None
                if tracker is not None and hasattr(tracker, "reset"):
                    tracker.reset(sid)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"reset": True, "session_id": sid}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.set_companion":
            cid = (params.get("companion_id") or "satura") if isinstance(params, dict) else "satura"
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
            self._write_frame(stream, resp_frame)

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
            self._write_frame(stream, resp_frame)

        elif method == "caelus.list_roles":
            roles = self.core_service.list_roles()
            self._write_frame(
                stream,
                Frame(
                    frame_type=FrameType.RESPONSE,
                    request_id=req_id,
                    payload={"jsonrpc": "2.0", "id": req_id, "result": {"roles": roles}},
                ),
            )

        elif method == "caelus.get_role":
            sid = params.get("session_id") if isinstance(params, dict) else None
            role_pol = self.core_service.get_active_role(session_id=sid)
            self._write_frame(
                stream,
                Frame(
                    frame_type=FrameType.RESPONSE,
                    request_id=req_id,
                    payload={"jsonrpc": "2.0", "id": req_id, "result": role_pol.to_dict()},
                ),
            )

        elif method == "caelus.set_role":
            try:
                rid = params.get("role_id", "companion") if isinstance(params, dict) else "companion"
                sid = params.get("session_id") if isinstance(params, dict) else None
                role_pol = self.core_service.set_active_role(rid, session_id=sid)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": role_pol.to_dict()}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.list_subagent_runs":
            try:
                lim = _safe_int(params.get("limit"), 50) if isinstance(params, dict) else 50
                psid = params.get("parent_session_id") if isinstance(params, dict) else None
                runs = self.core_service.list_subagent_runs(limit=lim, parent_session_id=psid)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"runs": runs}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.delegate_subtasks":
            def _run_delegate():
                try:
                    specs = list(params.get("specs") or []) if isinstance(params, dict) else []
                    psid = str(params.get("parent_session_id") or "default") if isinstance(params, dict) else "default"
                    prole = params.get("parent_role_id") if isinstance(params, dict) else None
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.delegate_subtasks(
                            specs=specs,
                            parent_session_id=psid,
                            parent_role_id=prole,
                        ),
                        loop,
                    ).result(timeout=180.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_delegate, daemon=True).start()

        elif method == "caelus.run_swarm":
            raw_tasks = params.get("tasks") if isinstance(params, dict) else None
            if (
                not isinstance(raw_tasks, list)
                or not raw_tasks
                or len(raw_tasks) > 6
                or not all(isinstance(t, dict) for t in raw_tasks)
            ):
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {
                        "code": -32602,
                        "message": "Invalid params: 'tasks' must be a non-empty list of objects (max 6).",
                    },
                }
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))
                return
            max_conc = max(1, min(_safe_int(params.get("max_concurrency"), 3), 4))
            psid = str(params.get("parent_session_id") or "swarm")

            def _run_swarm():
                fut = None
                try:
                    loop = self._ensure_loop()

                    async def _run_with_ctx() -> Any:
                        tok = _CURRENT_TURN_CTX.set((stream, psid))
                        try:
                            return await self.core_service.run_companion_swarm(
                                tasks=raw_tasks,
                                max_concurrency=max_conc,
                                parent_session_id=psid,
                            )
                        finally:
                            _CURRENT_TURN_CTX.reset(tok)

                    fut = asyncio.run_coroutine_threadsafe(_run_with_ctx(), loop)
                    res = fut.result(timeout=180.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except TimeoutError:
                    if fut is not None:
                        fut.cancel()
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "Swarm timed out after 180s."}}
                except ValueError as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            self._submit_rpc(_run_swarm)

        elif method == "caelus.list_models":
            def _run_list_models():
                try:
                    res = self.core_service.list_local_models()
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_list_models, daemon=True).start()

        elif method == "caelus.set_model":
            model_name = (params.get("model") or "") if isinstance(params, dict) else ""
            try:
                active = self.core_service.set_local_model(model_name)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"active_model": active}}
            except ValueError as ve:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
            resp_frame = Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload)
            self._write_frame(stream, resp_frame)

        elif method == "caelus.set_workspace_root":
            try:
                p = params if isinstance(params, dict) else {}
                ws_raw = str(p.get("workspace_root") or p.get("path") or "")
                res = self.core_service.set_workspace_root(ws_raw)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except ValueError as ve:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.get_desktop_control":
            try:
                res = self.core_service.get_desktop_control_settings()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.update_desktop_control":
            try:
                p = params if isinstance(params, dict) else {}
                res = self.core_service.update_desktop_control_settings(p)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except ValueError as ve:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.list_workspace_files":
            def _run_list_workspace_files():
                from pathlib import Path
                from caelus.tools.ripgrep import list_workspace_files_safe

                raw_max = params.get("max_results", 1000) if isinstance(params, dict) else 1000
                max_results = max(1, min(_safe_int(raw_max, 1000), 2000))
                cfg = getattr(self.core_service, "cfg", None)
                fw = getattr(self.core_service, "firewall", None)
                ws_root = getattr(cfg, "workspace_root", None) or getattr(fw, "workspace_root", None) or Path.cwd()
                ws_path = Path(ws_root)
                try:
                    loop = self._ensure_loop()
                    fut = asyncio.run_coroutine_threadsafe(
                        list_workspace_files_safe(ws_path, max_results=max_results, timeout_sec=5.0),
                        loop,
                    )
                    files = fut.result(timeout=6.0)
                    resp_payload = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {"files": files, "workspace_root": str(ws_path)},
                    }
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_list_workspace_files, daemon=True).start()

        elif method == "caelus.list_backups":
            try:
                backups = self.core_service.list_backups()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"backups": backups}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method in ("caelus.backup_create", "caelus.backup_verify", "caelus.backup_restore"):
            def _run_backup_rpc() -> None:
                try:
                    if not isinstance(params, dict):
                        raise ValueError("Invalid params: expected JSON object.")
                    loop = self._ensure_loop()
                    pp = str(params.get("passphrase") or "")
                    if method == "caelus.backup_create":
                        coro = self.core_service.backup_create(
                            passphrase=pp,
                            dest_path=params.get("dest_path"),
                        )
                    elif method == "caelus.backup_verify":
                        coro = self.core_service.backup_verify(
                            backup_path=str(params.get("backup_path") or ""),
                            passphrase=pp,
                        )
                    else:
                        coro = self.core_service.backup_restore(
                            backup_path=str(params.get("backup_path") or ""),
                            passphrase=pp,
                        )
                    res = asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=90.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    from caelus.security.log_scrubber import scrub_secrets_from_string
                    resp_payload = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32000, "message": scrub_secrets_from_string(str(exc))},
                    }
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_backup_rpc, daemon=True).start()

        elif method == "caelus.set_quarantine_mode":
            try:
                enabled = bool(params.get("enabled", True))
                reason = str(params.get("reason") or "")
                self.core_service.set_quarantine_mode(enabled, reason=reason)
                payload = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "quarantine_mode": self.core_service.quarantine_mode,
                        "quarantine_reason": getattr(self.core_service, "quarantine_reason", ""),
                    },
                }
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.set_policy":
            try:
                pol = self.core_service.set_policy(str(params.get("policy") or "local_only"))
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"gateway_policy": pol}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.update_inference_config":
            try:
                res = self.core_service.update_inference_config(params if isinstance(params, dict) else {})
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.get_hardware_profile":
            try:
                res = self.core_service.get_hardware_profile()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.set_cloud_provider":
            try:
                res = self.core_service.set_cloud_provider(
                    provider_id=str(params.get("provider") or "openrouter"),
                    model=params.get("model"),
                    base_url=params.get("base_url"),
                )
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.set_api_key":
            try:
                prov = str(params.get("provider") or "openrouter")
                key_val = str(params.get("api_key") or "")
                res = self.core_service.set_api_key_secret(prov, key_val)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                from caelus.security.log_scrubber import scrub_secrets_from_string
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": scrub_secrets_from_string(str(exc))}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method in ("caelus.test_cloud_provider", "caelus.test_openrouter"):
            def _run_test_cloud() -> None:
                try:
                    loop = self._ensure_loop()
                    coro = self.core_service.test_cloud_provider(
                        provider_id=params.get("provider") if isinstance(params, dict) else None,
                        model=params.get("model") if isinstance(params, dict) else None,
                        base_url=params.get("base_url") if isinstance(params, dict) else None,
                    )
                    res = asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    from caelus.security.log_scrubber import scrub_secrets_from_string
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": scrub_secrets_from_string(str(exc))}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_test_cloud, daemon=True).start()

        elif method == "caelus.pull_model":
            def _run_pull() -> None:
                try:
                    model_name = str(params.get("model") or "") if isinstance(params, dict) else ""
                    loop = self._ensure_loop()

                    def _emit_prog(prog: Dict[str, Any]) -> None:
                        self.push_event("model_pull_progress", prog)

                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.pull_local_model(model_name, progress_cb=_emit_prog),
                        loop,
                    ).result(timeout=600.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_pull, daemon=True).start()

        elif method == "caelus.get_onboarding_state":
            try:
                res = self.core_service.get_onboarding_state()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.complete_onboarding":
            def _run_onboarding() -> None:
                try:
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.complete_onboarding(params if isinstance(params, dict) else {}),
                        loop,
                    ).result(timeout=30.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    from caelus.security.log_scrubber import scrub_secrets_from_string
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": scrub_secrets_from_string(str(exc))}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_onboarding, daemon=True).start()

        elif method == "caelus.list_plans":
            try:
                limit = _safe_int(params.get("limit"), 50) if isinstance(params, dict) else 50
                res = self.core_service.list_plans(limit=limit)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.plan_task":
            def _run_plan_task() -> None:
                try:
                    objective = str(params.get("objective") or "") if isinstance(params, dict) else ""
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.plan_task(objective),
                        loop,
                    ).result(timeout=120.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_plan_task, daemon=True).start()

        elif method == "caelus.execute_plan":
            plan_id = str(params.get("plan_id") or "") if isinstance(params, dict) else ""
            session_id = str(params.get("session_id") or f"task:{plan_id}") if isinstance(params, dict) else f"task:{plan_id}"
            approve = bool(params.get("approve", True)) if isinstance(params, dict) else True

            async def _run_exec() -> None:
                tok = _CURRENT_TURN_CTX.set((stream, session_id))

                async def _hb_loop() -> None:
                    while True:
                        await asyncio.sleep(15.0)
                        self._write_frame(
                            stream,
                            Frame(
                                frame_type=FrameType.HEARTBEAT,
                                request_id=req_id,
                                payload={"ts": time.time()},
                            ),
                        )

                hb_task = asyncio.create_task(_hb_loop())
                try:
                    res = await self.core_service.execute_plan(
                        plan_id=plan_id,
                        session_id=session_id,
                        approve=approve,
                    )
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except asyncio.CancelledError:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "Task plan execution cancelled."}}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                finally:
                    hb_task.cancel()
                    try:
                        await hb_task
                    except asyncio.CancelledError:
                        pass
                    _CURRENT_TURN_CTX.reset(tok)
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            loop = self._ensure_loop()
            asyncio.run_coroutine_threadsafe(_run_exec(), loop)

        elif method == "caelus.cancel_plan":
            def _run_cancel_plan() -> None:
                try:
                    plan_id = str(params.get("plan_id") or "") if isinstance(params, dict) else ""
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.cancel_plan(plan_id),
                        loop,
                    ).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_cancel_plan, daemon=True).start()

        elif method == "caelus.get_security_telemetry":
            try:
                limit = _safe_int(params.get("limit"), 30) if isinstance(params, dict) else 30
                res = self.core_service.get_security_telemetry(limit=limit)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.query_memory":
            def _run_qmem() -> None:
                try:
                    query = str(params.get("query") or "") if isinstance(params, dict) else ""
                    category = params.get("category") if isinstance(params, dict) else None
                    limit = _safe_int(params.get("limit"), 20) if isinstance(params, dict) else 20
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.query_memory(query=query, category=category, limit=limit),
                        loop,
                    ).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_qmem, daemon=True).start()

        elif method == "caelus.delete_memory":
            def _run_dmem() -> None:
                try:
                    record_id = str(params.get("record_id") or "") if isinstance(params, dict) else ""
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.delete_memory(record_id),
                        loop,
                    ).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_dmem, daemon=True).start()

        elif method == "caelus.export_memories":
            def _run_emem() -> None:
                try:
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.export_memories(),
                        loop,
                    ).result(timeout=30.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_emem, daemon=True).start()

        elif method == "caelus.voice_status":
            try:
                res = self.core_service.get_voice_status()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method in ("caelus.list_audio_devices", "caelus.list_voices", "caelus.get_voice_settings", "caelus.update_voice_settings"):
            try:
                if method == "caelus.list_audio_devices":
                    res = self.core_service.list_audio_devices()
                elif method == "caelus.list_voices":
                    res = self.core_service.list_voices()
                elif method == "caelus.get_voice_settings":
                    res = self.core_service.get_voice_settings()
                else:
                    res = self.core_service.update_voice_settings(params if isinstance(params, dict) else {})
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method in ("caelus.voice_ptt_start", "caelus.voice_ptt_stop", "caelus.voice_stop", "caelus.voice_speak", "caelus.voice_listen_once", "caelus.voice_doctor", "caelus.speak_test"):
            def _run_voice_ctl() -> None:
                try:
                    loop = self._ensure_loop()
                    tmo = 10.0
                    if method == "caelus.voice_ptt_start":
                        sid = str(params.get("session_id") or "voice-ptt") if isinstance(params, dict) else "voice-ptt"
                        coro = self.core_service.voice_ptt_start(session_id=sid)
                    elif method == "caelus.voice_ptt_stop":
                        coro = self.core_service.voice_ptt_stop()
                    elif method == "caelus.voice_speak":
                        txt = str(params.get("text") or "") if isinstance(params, dict) else ""
                        coro = self.core_service.voice_speak(txt)
                        tmo = 45.0
                    elif method == "caelus.voice_listen_once":
                        sid = str(params.get("session_id") or "voice-ptt") if isinstance(params, dict) else "voice-ptt"
                        coro = self.core_service.voice_listen_once(session_id=sid)
                        tmo = 45.0
                    elif method == "caelus.voice_doctor":
                        secs = float(params.get("record_seconds", 3.0)) if isinstance(params, dict) else 3.0
                        coro = self.core_service.voice_doctor(record_seconds=secs)
                        tmo = 60.0
                    elif method == "caelus.speak_test":
                        p_dict = params if isinstance(params, dict) else {}
                        coro = self.core_service.speak_test(
                            text=str(p_dict.get("text") or "Hello, this is a Caelus voice test."),
                            voice=p_dict.get("voice"),
                            speed=p_dict.get("speed"),
                            output_device=p_dict.get("output_device"),
                        )
                        tmo = 30.0
                    else:
                        coro = self.core_service.voice_stop()
                    res = asyncio.run_coroutine_threadsafe(coro, loop).result(timeout=tmo)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_voice_ctl, daemon=True).start()

        elif method == "caelus.get_kg_subgraph":
            def _run_kg() -> None:
                try:
                    entity = str(params.get("entity") or params.get("node_id") or "") if isinstance(params, dict) else ""
                    depth = _safe_int(params.get("depth"), 2) if isinstance(params, dict) else 2
                    limit = _safe_int(params.get("limit"), 25) if isinstance(params, dict) else 25
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.get_kg_subgraph(entity, depth=depth, limit=limit),
                        loop,
                    ).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_kg, daemon=True).start()

        elif method == "caelus.vault_audit":
            def _run_vaudit() -> None:
                try:
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.audit_obsidian_vault(),
                        loop,
                    ).result(timeout=30.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_vaudit, daemon=True).start()

        elif method == "caelus.export_diagnostics":
            try:
                out_p = params.get("output_path") if isinstance(params, dict) else None
                res = self.core_service.export_diagnostics(output_path=out_p)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.get_usage_summary":
            try:
                since_ts = params.get("since_ts") if isinstance(params, dict) else None
                res = self.core_service.get_usage_summary(since_ts=since_ts)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.get_resource_status":
            try:
                res = self.core_service.get_resource_status()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.unload_local_model":
            def _run_unload():
                try:
                    mod = params.get("model") if isinstance(params, dict) else None
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.unload_local_model(model=mod),
                        loop,
                    ).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_unload, daemon=True).start()

        elif method == "caelus.get_obsidian_status":
            try:
                res = self.core_service.get_obsidian_status()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.set_obsidian_sync_mode":
            def _run_obs_mode() -> None:
                fut = None
                try:
                    sm = str(params.get("sync_mode") or "auto_watch") if isinstance(params, dict) else "auto_watch"
                    loop = self._ensure_loop()
                    fut = asyncio.run_coroutine_threadsafe(
                        self.core_service.set_obsidian_sync_mode(sm),
                        loop,
                    )
                    res = fut.result(timeout=15.0)
                    payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except TimeoutError:
                    if fut is not None:
                        fut.cancel()
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": "set_obsidian_sync_mode timed out"}}
                except ValueError as ve:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
                except Exception as exc:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

            self._submit_rpc(_run_obs_mode)

        elif method == "caelus.set_role_model":
            try:
                rid = str(params.get("role_id") or "companion") if isinstance(params, dict) else "companion"
                mod = params.get("model") if isinstance(params, dict) else None
                res = self.core_service.set_role_model(rid, mod)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.run_consolidation":
            def _run_cons():
                try:
                    loop = self._ensure_loop()
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.run_memory_consolidation(),
                        loop,
                    ).result(timeout=60.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_cons, daemon=True).start()

        elif method == "caelus.list_proactive_rules":
            try:
                enabled_only = bool(params.get("enabled_only", False)) if isinstance(params, dict) else False
                rules = self.core_service.list_proactive_rules(enabled_only=enabled_only)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"rules": rules}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.create_proactive_rule":
            try:
                p = params if isinstance(params, dict) else {}
                rule = self.core_service.create_proactive_rule(
                    name=str(p.get("name") or "Untitled Rule"),
                    trigger_type=str(p.get("trigger_type") or "interval"),
                    trigger_spec=p.get("trigger_spec") if isinstance(p.get("trigger_spec"), dict) else {},
                    action_type=str(p.get("action_type") or "notify"),
                    action_spec=p.get("action_spec") if isinstance(p.get("action_spec"), dict) else {},
                    autonomy_level=_safe_int(p.get("autonomy_level"), 2),
                    permission_tier=_safe_int(p.get("permission_tier"), 1),
                    user_signed=bool(p.get("user_signed", False)),
                    enabled=bool(p.get("enabled", True)),
                )
                payload = {"jsonrpc": "2.0", "id": req_id, "result": rule}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.toggle_proactive_rule":
            try:
                p = params if isinstance(params, dict) else {}
                ok = self.core_service.set_proactive_rule_enabled(
                    str(p.get("rule_id") or ""),
                    bool(p.get("enabled", True)),
                )
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"updated": ok}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.delete_proactive_rule":
            try:
                rid = str(params.get("rule_id") or "") if isinstance(params, dict) else ""
                ok = self.core_service.delete_proactive_rule(rid)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"deleted": ok}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.list_proactive_notifications":
            try:
                p = params if isinstance(params, dict) else {}
                notifs = self.core_service.list_proactive_notifications(
                    limit=_safe_int(p.get("limit"), 50),
                    status=p.get("status"),
                )
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"notifications": notifs}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.ack_proactive_notification":
            try:
                p = params if isinstance(params, dict) else {}
                ok = self.core_service.ack_proactive_notification(
                    str(p.get("notification_id") or ""),
                    status=str(p.get("status") or "read"),
                )
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"updated": ok}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.trigger_proactive_tick":
            def _run_tick():
                try:
                    loop = self._ensure_loop()
                    force = bool(params.get("force", False)) if isinstance(params, dict) else False
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.trigger_proactive_tick(force=force),
                        loop,
                    ).result(timeout=30.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_tick, daemon=True).start()

        elif method == "caelus.list_mcp_servers":
            try:
                srvs = self.core_service.list_mcp_servers()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"servers": srvs}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.list_mcp_tools":
            try:
                tools = self.core_service.list_mcp_tools()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.connect_mcp_server":
            def _run_conn():
                try:
                    loop = self._ensure_loop()
                    p = params if isinstance(params, dict) else {}
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.connect_mcp_server(p),
                        loop,
                    ).result(timeout=30.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_conn, daemon=True).start()

        elif method == "caelus.disconnect_mcp_server":
            def _run_disc():
                try:
                    loop = self._ensure_loop()
                    name = str(params.get("name") or "") if isinstance(params, dict) else ""
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.disconnect_mcp_server(name),
                        loop,
                    ).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_disc, daemon=True).start()

        elif method == "caelus.query_knowledge_graph":
            def _run_kg():
                try:
                    loop = self._ensure_loop()
                    p = params if isinstance(params, dict) else {}
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.query_knowledge_graph(
                            str(p.get("query") or ""),
                            max_hops=_safe_int(p.get("max_hops"), 2),
                            limit=_safe_int(p.get("limit"), 12),
                        ),
                        loop,
                    ).result(timeout=20.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_kg, daemon=True).start()

        elif method == "caelus.list_procedural_skills":
            try:
                lim = _safe_int(params.get("limit"), 50) if isinstance(params, dict) else 50
                skills = self.core_service.list_procedural_skills(limit=lim)
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"skills": skills}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.replay_procedural_skill":
            def _run_replay():
                try:
                    loop = self._ensure_loop()
                    p = params if isinstance(params, dict) else {}
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.replay_procedural_skill(
                            str(p.get("skill_id") or ""),
                            session_id=str(p.get("session_id") or "procedural-ui"),
                        ),
                        loop,
                    ).result(timeout=60.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_replay, daemon=True).start()

        elif method == "caelus.capture_screen_context":
            def _run_screen_ctx():
                try:
                    loop = self._ensure_loop()
                    p = params if isinstance(params, dict) else {}
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.capture_screen_context(_safe_int(p.get("monitor_index"), 0)),
                        loop,
                    ).result(timeout=20.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_screen_ctx, daemon=True).start()

        elif method == "caelus.list_learnings":
            try:
                p = params if isinstance(params, dict) else {}
                entries = self.core_service.list_learnings(
                    kind=p.get("kind"),
                    limit=_safe_int(p.get("limit"), 50),
                )
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"learnings": entries}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.export_trajectories":
            try:
                p = params if isinstance(params, dict) else {}
                data = self.core_service.export_trajectories(limit=_safe_int(p.get("limit"), 50))
                payload = {"jsonrpc": "2.0", "id": req_id, "result": data}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.get_core_scratchpad":
            try:
                pad = getattr(self.core_service, "core_scratchpad", None)
                res = {
                    "user_md": pad.read_user() if pad else "",
                    "memory_md": pad.read_memory() if pad else "",
                    "stats": pad.stats() if pad else {},
                }
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.update_core_scratchpad":
            try:
                p = params if isinstance(params, dict) else {}
                pad = getattr(self.core_service, "core_scratchpad", None)
                if pad is None:
                    raise RuntimeError("CoreScratchpad unavailable")
                if "user_md" in p and p["user_md"] is not None:
                    pad.write_user(str(p["user_md"]))
                if "memory_md" in p and p["memory_md"] is not None:
                    pad.write_memory(str(p["memory_md"]))
                payload = {"jsonrpc": "2.0", "id": req_id, "result": {"stats": pad.stats()}}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.get_telegram_settings":
            try:
                res = self.core_service.get_telegram_settings()
                payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
            except Exception as exc:
                payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
            self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

        elif method == "caelus.update_telegram_settings":
            def _run_tg_update():
                try:
                    loop = self._ensure_loop()
                    p = params if isinstance(params, dict) else {}
                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.update_telegram_settings(
                            telegram_enabled=p.get("telegram_enabled"),
                            allowed_chat_ids=p.get("allowed_chat_ids"),
                            bot_token=p.get("bot_token"),
                        ),
                        loop,
                    ).result(timeout=15.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_tg_update, daemon=True).start()

        elif method == "caelus.query_ambient":
            def _run_query_ambient() -> None:
                try:
                    p = params if isinstance(params, dict) else {}
                    since_hours = _safe_float(p.get("since_hours"), None, 0.0, 87600.0)
                    res = self.core_service.query_ambient(
                        query=str(p.get("query") or ""),
                        limit=max(1, min(_safe_int(p.get("limit"), 10), 100)),
                        app_filter=p.get("app_filter"),
                        since_hours=since_hours,
                    )
                    payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except ValueError as ve:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
                except Exception as exc:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

            self._submit_rpc(_run_query_ambient)

        elif method == "caelus.discover_workflows":
            def _run_discover_workflows() -> None:
                try:
                    p = params if isinstance(params, dict) else {}
                    since_hours = _safe_float(p.get("since_hours"), 168.0, 0.0, 87600.0)
                    res = self.core_service.discover_workflows(
                        min_occurrences=max(1, min(_safe_int(p.get("min_occurrences"), 3), 50)),
                        since_hours=168.0 if since_hours is None else since_hours,
                    )
                    payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except ValueError as ve:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
                except Exception as exc:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

            self._submit_rpc(_run_discover_workflows)

        elif method == "caelus.list_tts_providers":
            def _run_list_tts() -> None:
                try:
                    res = self.core_service.list_tts_providers()
                    payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

            self._submit_rpc(_run_list_tts)

        elif method == "caelus.list_voice_packs":
            def _run_list_voice_packs() -> None:
                try:
                    res = self.core_service.list_voice_packs()
                    payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except Exception as exc:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

            self._submit_rpc(_run_list_voice_packs)

        elif method == "caelus.install_voice_pack":
            def _run_install_voice_pack() -> None:
                try:
                    p = params if isinstance(params, dict) else {}
                    pack_id = str(p.get("pack_id") or "")
                    activate = bool(p.get("activate", True))
                    loop = self._ensure_loop()

                    def _emit_prog(prog: Dict[str, Any]) -> None:
                        self.push_event("voice_pack_progress", prog)

                    res = asyncio.run_coroutine_threadsafe(
                        self.core_service.install_voice_pack(
                            pack_id,
                            activate=activate,
                            progress_cb=_emit_prog,
                        ),
                        loop,
                    ).result(timeout=600.0)
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except ValueError as ve:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
                except Exception as exc:
                    resp_payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=resp_payload))

            threading.Thread(target=_run_install_voice_pack, daemon=True).start()

        elif method == "caelus.evaluate_os_event":
            def _run_eval_event() -> None:
                try:
                    p = params if isinstance(params, dict) else {}
                    ev_payload = p.get("payload") if isinstance(p.get("payload"), dict) else None
                    res = self.core_service.evaluate_os_event(
                        kind=str(p.get("kind") or ""),
                        source_app=str(p.get("source_app") or ""),
                        window_title=str(p.get("window_title") or ""),
                        summary=str(p.get("summary") or ""),
                        payload=ev_payload,
                    )
                    payload = {"jsonrpc": "2.0", "id": req_id, "result": res}
                except ValueError as ve:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(ve)}}
                except Exception as exc:
                    payload = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32000, "message": str(exc)}}
                self._write_frame(stream, Frame(frame_type=FrameType.RESPONSE, request_id=req_id, payload=payload))

            self._submit_rpc(_run_eval_event)

        else:
            err_frame = Frame(
                frame_type=FrameType.RESPONSE,
                request_id=req_id,
                payload={"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method '{method}' not found"}},
            )
            self._write_frame(stream, err_frame)

    def _async_stop_core(self) -> None:
        loop = self._ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(self.core_service.stop(), loop)
        try:
            fut.result(timeout=5.0)
        except Exception as exc:
            logger.debug("Async core stop error: %s", exc)

    def _handle_dispatch_turn(self, stream: Any, req_id: int, params: Dict[str, Any]) -> None:
        """Schedules a streaming conversation turn on the persistent loop so pipe reads remain non-blocking."""
        t_ipc_recv = time.perf_counter()
        prompt = params.get("prompt", "")
        session_id = params.get("session_id", "default")
        companion_id = params.get("companion_id")
        role_id = params.get("role_id")
        routing_policy_str = params.get("routing_policy")
        allow_cloud_fallback = bool(params.get("allow_cloud_fallback", False))
        ephemeral = bool(params.get("ephemeral", False))
        model_override = params.get("model")
        fallback_override = params.get("fallback_model")
        cloud_provider_override = params.get("cloud_provider")
        image_data_url = params.get("image_data_url")
        chat_mode = params.get("chat_mode")
        workspace_root = params.get("workspace_root")

        policy = None
        if routing_policy_str:
            try:
                policy = RoutingPolicy(routing_policy_str.lower())
            except Exception:
                pass

        async def _run():
            tok = _CURRENT_TURN_CTX.set((stream, session_id))
            had_turn_error = False
            completion_notices: list[str] = []
            t_dispatch = time.perf_counter()
            t_provider_req: Optional[float] = None
            t_first_token: Optional[float] = None
            t_last_token: Optional[float] = None
            t_ipc_send: Optional[float] = None

            async def _heartbeat_loop():
                try:
                    while True:
                        await asyncio.sleep(15.0)
                        hb_frame = Frame(
                            frame_type=FrameType.HEARTBEAT,
                            request_id=req_id,
                            payload={"status": "busy", "session_id": session_id},
                        )
                        self._write_frame(stream, hb_frame)
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass

            hb_task = asyncio.create_task(_heartbeat_loop())
            try:
                async for event in self.core_service.dispatch_turn(
                    prompt=prompt,
                    session_id=session_id,
                    routing_policy=policy,
                    allow_cloud_fallback=allow_cloud_fallback,
                    companion_id=companion_id,
                    ephemeral=ephemeral,
                    model=model_override,
                    fallback_model=fallback_override,
                    cloud_provider=cloud_provider_override,
                    role_id=role_id,
                    image_data_url=image_data_url,
                    chat_mode=chat_mode,
                    workspace_root=workspace_root,
                ):
                    if had_turn_error:
                        continue
                    if isinstance(event, TokenChunk):
                        now_tok = time.perf_counter()
                        if event.text:
                            if t_first_token is None:
                                t_first_token = now_tok
                            t_last_token = now_tok
                        chunk_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={"event": "token", "text": event.text},
                        )
                        self._write_frame(stream, chunk_frame)

                    elif isinstance(event, StatusUpdate):
                        status_payload: Dict[str, Any] = {"event": "status", "status": event.status}
                        if getattr(event, "notice", False):
                            status_payload["notice"] = True
                        status_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload=status_payload,
                        )
                        self._write_frame(stream, status_frame)

                    elif isinstance(event, TurnCompleted):
                        completion_notices = list(event.notices or [])
                    elif isinstance(event, ToolRequested):
                        tr_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={
                                "event": "tool_requested",
                                "tool": event.tool_call.name,
                                "call_id": event.tool_call.id,
                            },
                        )
                        self._write_frame(stream, tr_frame)

                    elif isinstance(event, ToolExecuted):
                        env = getattr(event, "envelope", None)
                        raw_summary = env.summary if env is not None else (event.result or "")[:2048]
                        safe_summary = scrub_secrets_from_string(raw_summary[:2048])
                        te_payload: Dict[str, Any] = {
                            "event": "tool_executed",
                            "tool": event.tool_call.name,
                            "call_id": event.tool_call.id,
                            "status": env.status if env is not None else ("failed" if event.is_error else "completed"),
                            "summary": safe_summary,
                            "duration_ms": event.duration_ms,
                            "is_cached": event.is_cached,
                            "is_error": event.is_error,
                            "result": safe_summary,
                            "metrics": env.metrics if env is not None else {},
                        }
                        te_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload=te_payload,
                        )
                        self._write_frame(stream, te_frame)

                    elif type(event).__name__ == "ModelLoading":
                        ml_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={
                                "event": "model_loading",
                                "model": getattr(event, "model", ""),
                                "message": getattr(event, "message", "Waking up the local model..."),
                            },
                        )
                        self._write_frame(stream, ml_frame)

                    elif type(event).__name__ == "ProvenanceAttached":
                        prov_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={
                                "event": "provenance",
                                "citations": getattr(event, "citations", []),
                            },
                        )
                        self._write_frame(stream, prov_frame)

                    elif isinstance(event, TurnReset):
                        reset_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={
                                "event": "reset",
                                "failover_provider": getattr(event, "failover_provider", None),
                            },
                        )
                        self._write_frame(stream, reset_frame)

                    elif isinstance(event, TurnCancelled):
                        cancel_frame = Frame(
                            frame_type=FrameType.STREAM_DELTA,
                            request_id=req_id,
                            payload={"event": "cancelled", "reason": event.reason},
                        )
                        self._write_frame(stream, cancel_frame)

                    elif isinstance(event, TurnError):
                        had_turn_error = True
                        err_frame = Frame(
                            frame_type=FrameType.ERROR,
                            request_id=req_id,
                            payload={"error": event.error_type, "message": event.error},
                        )
                        self._write_frame(stream, err_frame)

                if not had_turn_error:
                    end_frame = Frame(
                        frame_type=FrameType.STREAM_END,
                        request_id=req_id,
                        payload={"status": "completed", "notices": completion_notices},
                    )
                    self._write_frame(stream, end_frame)
                    t_ipc_send = time.perf_counter()

            except asyncio.CancelledError:
                cancel_delta = Frame(
                    frame_type=FrameType.STREAM_DELTA,
                    request_id=req_id,
                    payload={"event": "cancelled", "reason": "Turn cancelled"},
                )
                self._write_frame(stream, cancel_delta)
                cancel_end = Frame(
                    frame_type=FrameType.STREAM_END,
                    request_id=req_id,
                    payload={"status": "cancelled"},
                )
                self._write_frame(stream, cancel_end)

            except Exception as e:
                logger.error("Exception during turn dispatch over IPC: %s", e)
                err_frame = Frame(
                    frame_type=FrameType.ERROR,
                    request_id=req_id,
                    payload={"error": "TURN_ERROR", "message": str(e)},
                )
                self._write_frame(stream, err_frame)
            finally:
                hb_task.cancel()
                try:
                    await hb_task
                except Exception:
                    pass
                _CURRENT_TURN_CTX.reset(tok)
                t_end = t_ipc_send or time.perf_counter()
                orch = getattr(self.core_service, "orchestrator", None)
                if orch is not None and getattr(orch, "last_provider_request_perf", None) is not None:
                    t_provider_req = orch.last_provider_request_perf
                def _rel(t_val: Optional[float]) -> Optional[float]:
                    return round(max(0.0, (t_val - t_ipc_recv) * 1000.0), 2) if t_val is not None else None
                if hasattr(self.core_service, "record_turn_timeline"):
                    gw = getattr(self.core_service, "gateway", None)
                    pol_str = policy.value if policy else (gw.policy.value if hasattr(getattr(gw, "policy", None), "value") else str(getattr(gw, "policy", "unknown")))
                    self.core_service.record_turn_timeline({
                        "session_id": session_id,
                        "prompt_preview": str(prompt or "")[:60],
                        "routing_policy": pol_str,
                        "ipc_receive_ms": 0.0,
                        "dispatch_ms": _rel(t_dispatch),
                        "provider_request_ms": _rel(t_provider_req),
                        "first_token_ms": _rel(t_first_token),
                        "last_token_ms": _rel(t_last_token),
                        "ipc_send_ms": _rel(t_end),
                        "total_ms": _rel(t_end),
                    })
                with self._lock:
                    self._active_turns.pop((session_id, req_id), None)

        loop = self._ensure_loop()
        turn_fut = asyncio.run_coroutine_threadsafe(_run(), loop)
        with self._lock:
            self._active_turns[(session_id, req_id)] = turn_fut
