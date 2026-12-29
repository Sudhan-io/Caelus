"""Win32 Named Pipe Client for Caelus IPC.

Connects to the background Caelus daemon over the secure user-isolated pipe.
Supports synchronous JSON-RPC calls and token streaming.
"""

from __future__ import annotations

import builtins
import ctypes
from ctypes import wintypes
import json
import logging
import os
import sys
import time
from typing import Any, Callable, Dict, Iterator, List, Optional

from caelus.core.service import get_user_sid
from caelus.ipc.protocol import Frame, FrameType, ProtocolError
from caelus.protocols import CaelusError
from caelus.win32_types import SECURITY_ATTRIBUTES, configure_kernel32

logger = logging.getLogger(__name__)
_BUILTIN_OPEN = builtins.open

if sys.platform == "win32":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
    _GENERIC_READ = 0x80000000
    _GENERIC_WRITE = 0x40000000
    _OPEN_EXISTING = 3
    _FILE_FLAG_OVERLAPPED = 0x40000000
    _ERROR_IO_PENDING = 997
    _ERROR_FILE_NOT_FOUND = 2
    _ERROR_PIPE_BUSY = 231
    _WAIT_OBJECT_0 = 0
    _WAIT_TIMEOUT = 0x00000102
    _INFINITE = 0xFFFFFFFF

    class _ClientOverlapped(ctypes.Structure):
        _fields_ = [
            ("Internal", ctypes.c_size_t),
            ("InternalHigh", ctypes.c_size_t),
            ("Offset", wintypes.DWORD),
            ("OffsetHigh", wintypes.DWORD),
            ("hEvent", wintypes.HANDLE),
        ]

    configure_kernel32(_k32, security_attributes=SECURITY_ATTRIBUTES, overlapped=_ClientOverlapped)
else:
    _k32 = None


class _OverlappedClientPipeStream:
    """Binary stream wrapper over a FILE_FLAG_OVERLAPPED Win32 client pipe handle."""

    def __init__(self, pipe_name: str) -> None:
        handle = _k32.CreateFileW(
            pipe_name,
            _GENERIC_READ | _GENERIC_WRITE,
            0,
            None,
            _OPEN_EXISTING,
            _FILE_FLAG_OVERLAPPED,
            None,
        )
        if not handle or handle == _INVALID_HANDLE_VALUE:
            err = ctypes.get_last_error()
            if err == _ERROR_FILE_NOT_FOUND:
                raise FileNotFoundError(err, f"Pipe not found: {pipe_name}")
            raise OSError(err, f"CreateFileW failed for {pipe_name}: error {err}")
        self._handle = handle
        self._read_event = _k32.CreateEventW(None, True, False, None)
        self._write_event = _k32.CreateEventW(None, True, False, None)
        self._read_timeout_ms: Optional[int] = None
        self._closed = False

    def set_read_timeout(self, timeout_seconds: Optional[float]) -> None:
        if timeout_seconds is None:
            self._read_timeout_ms = None
        else:
            self._read_timeout_ms = max(1, int(timeout_seconds * 1000))

    def read(self, n: int) -> bytes:
        if n <= 0 or self._closed:
            return b""
        buf = (ctypes.c_ubyte * n)()
        ov = _ClientOverlapped()
        ov.hEvent = self._read_event
        _k32.ResetEvent(self._read_event)
        bytes_read = wintypes.DWORD(0)
        ok = _k32.ReadFile(self._handle, buf, n, ctypes.byref(bytes_read), ctypes.byref(ov))
        if not ok:
            err = ctypes.get_last_error()
            if err != _ERROR_IO_PENDING:
                return b""
            deadline = (
                time.perf_counter() + (self._read_timeout_ms / 1000.0)
                if self._read_timeout_ms is not None
                else None
            )
            try:
                while not self._closed:
                    if deadline is not None:
                        rem_ms = int((deadline - time.perf_counter()) * 1000.0)
                        if rem_ms <= 0:
                            wait = _WAIT_TIMEOUT
                            break
                        slice_ms = max(1, min(200, rem_ms))
                    else:
                        slice_ms = 200
                    wait = _k32.WaitForSingleObject(self._read_event, slice_ms)
                    if wait == _WAIT_OBJECT_0:
                        transferred = wintypes.DWORD(0)
                        if not _k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(transferred), True):
                            return b""
                        return bytes(buf[: transferred.value])
                    if wait != _WAIT_TIMEOUT:
                        break
                else:
                    wait = -1
            except BaseException:
                _k32.CancelIoEx(self._handle, ctypes.byref(ov))
                dummy = wintypes.DWORD(0)
                _k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(dummy), True)
                raise
            _k32.CancelIoEx(self._handle, ctypes.byref(ov))
            dummy = wintypes.DWORD(0)
            _k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(dummy), True)
            if wait == _WAIT_TIMEOUT:
                raise TimeoutError("Timed out reading from Caelus Named Pipe")
            return b""
        transferred = wintypes.DWORD(0)
        if not _k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(transferred), True):
            return bytes(buf[: bytes_read.value])
        return bytes(buf[: transferred.value])

    def write(self, data: bytes) -> int:
        if not data:
            return 0
        if self._closed:
            raise OSError("Client pipe stream closed")
        view = memoryview(data)
        total = 0
        while total < len(data):
            chunk = bytes(view[total:])
            c_buf = (ctypes.c_ubyte * len(chunk)).from_buffer_copy(chunk)
            ov = _ClientOverlapped()
            ov.hEvent = self._write_event
            _k32.ResetEvent(self._write_event)
            written = wintypes.DWORD(0)
            ok = _k32.WriteFile(self._handle, c_buf, len(chunk), ctypes.byref(written), ctypes.byref(ov))
            if not ok:
                err = ctypes.get_last_error()
                if err != _ERROR_IO_PENDING:
                    raise OSError(err, f"WriteFile failed: {err}")
                wait = _k32.WaitForSingleObject(self._write_event, 5000)
                if wait == _WAIT_OBJECT_0:
                    transferred = wintypes.DWORD(0)
                    if not _k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(transferred), True):
                        raise OSError(ctypes.get_last_error(), "GetOverlappedResult(write) failed")
                    total += transferred.value
                else:
                    _k32.CancelIoEx(self._handle, ctypes.byref(ov))
                    dummy = wintypes.DWORD(0)
                    _k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(dummy), True)
                    raise TimeoutError("Timed out writing to Caelus Named Pipe")
            else:
                transferred = wintypes.DWORD(0)
                if _k32.GetOverlappedResult(self._handle, ctypes.byref(ov), ctypes.byref(transferred), True):
                    total += transferred.value
                else:
                    total += written.value
        return total

    def flush(self) -> None:
        return None

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._handle:
            _k32.CancelIoEx(self._handle, None)
            _k32.CloseHandle(self._handle)
            self._handle = None
        for ev_attr in ("_read_event", "_write_event"):
            ev = getattr(self, ev_attr, None)
            if ev:
                _k32.CloseHandle(ev)
                setattr(self, ev_attr, None)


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
        use_overlapped = sys.platform == "win32" and _k32 is not None and open is _BUILTIN_OPEN

        while True:
            try:
                if use_overlapped:
                    self._stream = _OverlappedClientPipeStream(self.pipe_name)
                else:
                    # Open pipe in unbuffered read/write binary mode (or test-patched open)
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

    def disconnect(self) -> None:
        """Alias for close()."""
        self.close()

    def __enter__(self) -> "NamedPipeClient":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def _next_req_id(self) -> int:
        self._req_id_counter = (self._req_id_counter + 1) & 0xFFFFFFFF
        return self._req_id_counter

    def _write_all(self, data: bytes) -> None:
        view = memoryview(data)
        total = 0
        while total < len(data):
            written = self._stream.write(view[total:])
            if written is None:
                break
            if written <= 0:
                raise PipeConnectionError("Short write on Named Pipe client stream")
            total += written

    def _read_frame_deadline(self, deadline: Optional[float]) -> Optional[Frame]:
        setter = getattr(self._stream, "set_read_timeout", None)
        if deadline is not None:
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                raise TimeoutError("RPC call timed out waiting for daemon response")
            if setter is not None:
                setter(remaining)
        elif setter is not None:
            setter(None)
        try:
            return Frame.read_from_stream(self._stream)
        finally:
            if setter is not None:
                setter(None)

    def call(self, method: str, params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None) -> Any:
        """Executes a synchronous JSON-RPC request and returns the result."""
        self.connect(timeout=timeout or 5.0)
        req_id = self._next_req_id()
        rpc_timeout = timeout if timeout is not None else max(30.0, float(self.timeout))
        deadline = time.perf_counter() + rpc_timeout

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
        self._write_all(req_frame.serialize())

        # Wait for matching response/error frame (skip unsolicited push & heartbeat frames)
        while True:
            try:
                resp_frame = self._read_frame_deadline(deadline)
            except TimeoutError as e:
                self.close()
                raise PipeConnectionError(f"IPC call '{method}' timed out after {rpc_timeout:.1f}s") from e
            if resp_frame is None:
                raise PipeConnectionError("Pipe disconnected unexpectedly while awaiting response")
            if resp_frame.frame_type in (
                FrameType.EVENT_PUSH,
                FrameType.APPROVAL_REQUEST,
                FrameType.HEARTBEAT,
            ):
                continue
            if resp_frame.request_id not in (req_id, 0) and resp_frame.frame_type != FrameType.ERROR:
                continue
            if resp_frame.request_id == req_id or resp_frame.frame_type == FrameType.ERROR:
                break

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
        approval_callback: Optional[Callable[[Dict[str, Any]], str]] = None,
        model: Optional[str] = None,
        fallback_model: Optional[str] = None,
        cloud_provider: Optional[str] = None,
        role_id: Optional[str] = None,
        companion_id: Optional[str] = None,
        timeout: float = 120.0,
    ) -> Iterator[str]:
        """Dispatches a a turn to the daemon and yields text token deltas, handling duplex approvals."""
        self.connect()
        req_id = self._next_req_id()
        stream_deadline = (time.perf_counter() + float(timeout)) if timeout is not None else None

        params: Dict[str, Any] = {
            "prompt": prompt,
            "session_id": session_id,
            "routing_policy": routing_policy,
            "allow_cloud_fallback": allow_cloud_fallback,
        }
        if model is not None:
            params["model"] = model
        if fallback_model is not None:
            params["fallback_model"] = fallback_model
        if cloud_provider is not None:
            params["cloud_provider"] = cloud_provider
        if role_id is not None:
            params["role_id"] = role_id
        if companion_id is not None:
            params["companion_id"] = companion_id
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
        self._write_all(req_frame.serialize())

        while True:
            try:
                frame = self._read_frame_deadline(stream_deadline)
            except TimeoutError as exc:
                self.close()
                raise PipeConnectionError(f"Streaming turn timed out after {float(timeout):.1f}s") from exc
            if frame is None:
                raise PipeConnectionError("Pipe connection closed prematurely during streaming")

            if frame.frame_type in (FrameType.EVENT_PUSH, FrameType.HEARTBEAT):
                continue

            if frame.request_id not in (0, req_id) and frame.frame_type in (
                FrameType.STREAM_DELTA,
                FrameType.STREAM_END,
                FrameType.ERROR,
            ):
                continue

            if frame.frame_type == FrameType.APPROVAL_REQUEST:
                req_data = frame.payload_json() or {}
                approval_id = str(req_data.get("approval_id", ""))
                needs_double = bool(req_data.get("requires_double_confirmation", False))
                decision = "deny"
                double_confirmed = False
                try:
                    if approval_callback is not None:
                        decision = str(approval_callback(req_data) or "deny").strip().lower()
                        double_confirmed = decision in ("allow_once", "allow_session")
                    elif sys.stdin is not None and sys.stdin.isatty():
                        from caelus.security.audit_ledger import sanitize_audit_arguments
                        from caelus.security.log_scrubber import scrub_secrets_from_string
                        tool_n = req_data.get("tool_name", "unknown")
                        expl = scrub_secrets_from_string(str(req_data.get("explanation", "")))
                        safe_args = sanitize_audit_arguments(req_data.get("arguments") or {}, tool_name=tool_n)
                        args_preview = json.dumps(safe_args, ensure_ascii=False)
                        if len(args_preview) > 240:
                            args_preview = args_preview[:237] + "..."
                        if needs_double:
                            ans = input(f"\n[HIGH-RISK Approval Required] {tool_n}: {expl}\nArgs: {args_preview}\nType 'CONFIRM' to allow once (anything else denies): ").strip()
                            if ans == "CONFIRM":
                                decision = "allow_once"
                                double_confirmed = True
                        else:
                            ans = input(f"\n[Approval Required] {tool_n}: {expl}\nArgs: {args_preview}\nAllow? [y=once / s=session / N=deny]: ").strip().lower()
                            if ans in ("y", "yes"):
                                decision = "allow_once"
                                double_confirmed = True
                            elif ans in ("s", "session"):
                                decision = "allow_session"
                                double_confirmed = True
                except Exception:
                    decision = "deny"
                    double_confirmed = False
                resp = Frame(
                    frame_type=FrameType.APPROVAL_RESPONSE,
                    request_id=0,
                    payload={"approval_id": approval_id, "decision": decision, "double_confirmed": double_confirmed},
                )
                self._write_all(resp.serialize())
                continue

            if frame.frame_type == FrameType.STREAM_DELTA:
                data = frame.payload_json()
                if isinstance(data, dict):
                    evt = data.get("event")
                    if evt == "token":
                        token = data.get("text", "")
                        if token:
                            yield token
                    elif evt == "reset":
                        prov = data.get("failover_provider")
                        if prov:
                            yield f"\n[Notice: Switched to {prov}; restarting response]\n"
                        else:
                            yield "\n[Restarting response...]\n"
                    elif evt == "tool_requested":
                        yield f"\n[Tool] {data.get('tool', 'unknown')}...\n"
                    elif evt == "tool_executed":
                        if data.get("is_error"):
                            err_summary = str(data.get("summary") or data.get("result") or "failed")
                            yield f"\n[Tool Error] {data.get('tool', 'unknown')}: {err_summary}\n"
                    elif evt == "cancelled":
                        yield f"\n[Cancelled] {data.get('reason', 'stopped')}\n"
                    else:
                        token = data.get("text", "")
                        if token:
                            yield token
                elif isinstance(data, str):
                    yield data

            elif frame.frame_type == FrameType.STREAM_END:
                end_data = frame.payload_json() or {}
                if isinstance(end_data, dict):
                    for notice in end_data.get("notices") or []:
                        if notice:
                            yield f"\n[Notice: {notice}]\n"
                break

            elif frame.frame_type == FrameType.ERROR:
                err_data = frame.payload_json() or {}
                raise CaelusError(err_data.get("message", "Error during streaming turn"))

    def health_check(self) -> Dict[str, Any]:
        """Retrieves daemon health diagnostics."""
        return self.call("caelus.health_check")

    def cancel_turn(self, session_id: str = "default") -> bool:
        """Sends a CANCEL_TURN control frame to abort an active streaming turn on the daemon."""
        if self._stream is None:
            return False
        frame = Frame(
            frame_type=FrameType.CANCEL_TURN,
            request_id=0,
            payload={"session_id": session_id},
        )
        try:
            self._write_all(frame.serialize())
            return True
        except Exception as exc:
            logger.debug("Failed sending CANCEL_TURN frame: %s", exc)
            return False

    def list_proactive_rules(self, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
        res = self.call("caelus.list_proactive_rules", {"enabled_only": bool(enabled_only)})
        return list(res.get("rules") or [])

    def create_proactive_rule(self, **kwargs: Any) -> Dict[str, Any]:
        return self.call("caelus.create_proactive_rule", kwargs)

    def toggle_proactive_rule(self, rule_id: str, enabled: bool) -> Dict[str, Any]:
        return self.call("caelus.toggle_proactive_rule", {"rule_id": rule_id, "enabled": enabled})

    def delete_proactive_rule(self, rule_id: str) -> Dict[str, Any]:
        return self.call("caelus.delete_proactive_rule", {"rule_id": rule_id})

    def list_proactive_notifications(self, limit: int = 50, status: Optional[str] = None) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {"limit": int(limit)}
        if status is not None:
            params["status"] = status
        res = self.call("caelus.list_proactive_notifications", params)
        return list(res.get("notifications") or [])

    def ack_proactive_notification(self, notification_id: str, status: str = "read") -> Dict[str, Any]:
        return self.call("caelus.ack_proactive_notification", {"notification_id": notification_id, "status": status})

    def trigger_proactive_tick(self, *, force: bool = False) -> Dict[str, Any]:
        return self.call("caelus.trigger_proactive_tick", {"force": bool(force)})

    def list_mcp_servers(self) -> List[Dict[str, Any]]:
        res = self.call("caelus.list_mcp_servers")
        return list(res.get("servers") or [])

    def list_mcp_tools(self) -> List[Dict[str, Any]]:
        res = self.call("caelus.list_mcp_tools")
        return list(res.get("tools") or [])

    def connect_mcp_server(self, server_data: Dict[str, Any]) -> Dict[str, Any]:
        return self.call("caelus.connect_mcp_server", server_data)

    def disconnect_mcp_server(self, name: str) -> Dict[str, Any]:
        return self.call("caelus.disconnect_mcp_server", {"name": name})

    def query_knowledge_graph(self, query: str, max_hops: int = 2, limit: int = 12) -> Dict[str, Any]:
        return self.call("caelus.query_knowledge_graph", {"query": query, "max_hops": max_hops, "limit": limit})

    def list_procedural_skills(self, limit: int = 50) -> List[Dict[str, Any]]:
        res = self.call("caelus.list_procedural_skills", {"limit": int(limit)})
        return list(res.get("skills") or [])

    def replay_procedural_skill(self, skill_id: str, session_id: str = "procedural-ui") -> Dict[str, Any]:
        return self.call("caelus.replay_procedural_skill", {"skill_id": skill_id, "session_id": session_id})

    def query_ambient(
        self,
        query: str = "",
        limit: int = 10,
        app_filter: Optional[str] = None,
        since_hours: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {"query": query, "limit": int(limit)}
        if app_filter is not None:
            params["app_filter"] = app_filter
        if since_hours is not None:
            params["since_hours"] = float(since_hours)
        return self.call("caelus.query_ambient", params)

    def discover_workflows(
        self,
        min_occurrences: int = 3,
        since_hours: float = 168.0,
    ) -> Dict[str, Any]:
        return self.call(
            "caelus.discover_workflows",
            {"min_occurrences": int(min_occurrences), "since_hours": float(since_hours)},
        )

    def list_tts_providers(self) -> Dict[str, Any]:
        return self.call("caelus.list_tts_providers")

    def evaluate_os_event(
        self,
        kind: str,
        source_app: str,
        window_title: str = "",
        summary: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "kind": kind,
            "source_app": source_app,
            "window_title": window_title,
            "summary": summary,
        }
        if payload is not None:
            params["payload"] = payload
        return self.call("caelus.evaluate_os_event", params)
