"""Headless Caelus Core Service Daemon.

Decouples core intelligence capabilities (config, model gateway, memory store,
task planner, audit ledger) from any GUI event loop.
Enforces single-instance semantics via a global named mutex tied to the Windows user SID.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import math
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple, Union

import ctypes
from ctypes import wintypes

from caelus.agent.orchestrator import (
    AgentOrchestrator,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnCompleted,
    TurnError,
    TurnEvent,
    TurnReset,
)
from caelus.config import CaelusConfig, get_config
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.memory.consolidator import AutoDreamConsolidator
from caelus.memory.context_compactor import ContextCompactor
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import (
    HybridRetriever,
    assemble_user_message_content,
    extract_user_query,
    format_retrieved_context,
)
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.protocols import CaelusError, PermissionDeniedError
from caelus.security.audit_ledger import AuditIntegrityError, AuditLedger
from caelus.security.firewall import ExecutionFirewall
from caelus.telemetry import LatencyTelemetry, scrub_telemetry_metadata
from caelus.types import ChatMessage, Role
from caelus.win32_types import configure_advapi32, configure_kernel32, configure_shcore, configure_user32

logger = logging.getLogger(__name__)
_MAX_SESSION_SNAPSHOTS = 64
_MAX_BG_EXTRACT_TASKS = 16
_VALID_TTS_PROVIDERS: Tuple[str, ...] = ("builtin", "piper", "cosyvoice")
_LOOPBACK_TTS_HOSTS: frozenset[str] = frozenset({"127.0.0.1", "localhost", "::1"})
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
_PTT_STOP_GRACE_SEC = 2.0
_VOICE_STOP_CANCEL_TIMEOUT_SEC = 3.0


def _normalize_tts_provider(raw: Any) -> str:
    val = str(raw or "builtin").strip().lower()
    return val if val in _VALID_TTS_PROVIDERS else "builtin"


def _normalize_loopback_host(raw: Any) -> str:
    host = str(raw or "").strip().lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return host


def _decode_wav_to_int16(wav_bytes: bytes) -> tuple[bytes, int]:
    """Decode 16-bit PCM mono/stereo WAV bytes into mono int16 PCM and sample rate."""
    import array
    import io
    import wave

    if not wav_bytes:
        raise ValueError("Empty WAV audio payload.")
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            nchannels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except (wave.Error, EOFError) as exc:
        raise ValueError(f"Invalid WAV audio payload: {exc}") from exc
    if sampwidth != 2:
        raise ValueError(f"Unsupported WAV sample width: {sampwidth * 8}-bit (expected 16-bit PCM).")
    if sample_rate <= 0:
        raise ValueError(f"Invalid WAV sample rate: {sample_rate}")
    if nchannels == 1:
        return frames, int(sample_rate)
    if nchannels == 2:
        samples = array.array("h")
        samples.frombytes(frames)
        if sys.byteorder != "little":
            samples.byteswap()
        mono = array.array("h", ((samples[i] + samples[i + 1]) // 2 for i in range(0, len(samples) - 1, 2)))
        if sys.byteorder != "little":
            mono.byteswap()
        return mono.tobytes(), int(sample_rate)
    raise ValueError(f"Unsupported WAV channel count: {nchannels} (expected mono or stereo).")


def _callable_accepts_kwarg(fn: Any, name: str) -> bool:
    """Return True if callable (or its Mock side_effect) accepts keyword argument `name`."""
    import inspect

    side_effect = getattr(fn, "side_effect", None)
    target = side_effect if callable(side_effect) else fn
    try:
        params = inspect.signature(target).parameters
    except (TypeError, ValueError):
        return False
    if name in params:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
_ACTIVE_TURN_SESSION_ID: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "_ACTIVE_TURN_SESSION_ID",
    default=None,
)


_EXPLICIT_REMEMBER_SAVE_RE = re.compile(
    r"^\s*(?:(?:please|can\s+you|could\s+you)\s+)?"
    r"(?:remember\s+that|don'?t\s+forget\s+that|note\s+that)\s+(.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)

_PROJECT_ONLY_TOOLS = frozenset({
    "read_file",
    "write_file",
    "append_file",
    "edit_file",
    "delete_file",
    "list_directory",
    "grep_search",
    "glob_files",
    "find_symbols",
    "get_file_outline",
    "apply_multi_file_patch",
    "run_build_tests",
    "powershell_exec",
    "request_tools",
    "run_swarm",
})

_GENERAL_CHAT_EXCLUDED_TOOLS = _PROJECT_ONLY_TOOLS | frozenset({
    "write_obsidian_note",
    "browser_navigate",
    "browser_inspect",
    "browser_extract",
    "browser_click",
    "browser_type",
    "browser_close",
    "tool_search",
    "call_deferred_tool",
    "focus_application",
    "open_application",
    "kill_process",
    "screen_capture",
    "screen_som_annotate",
    "ocr_screen_region",
    "clipboard_read",
    "clipboard_write",
    "uia_inspect_window",
    "uia_click_element",
    "uia_type_field",
    "uia_scroll",
    "uia_drag",
    "uia_hotkey",
    "uia_click_mark",
})


def _extract_explicit_remember_statement(text: str) -> Optional[str]:
    """Extracts the fact body from an explicit 'remember that X' command (never questions)."""
    cleaned = (text or "").strip()
    if not cleaned or cleaned.endswith("?"):
        return None
    m = _EXPLICIT_REMEMBER_SAVE_RE.match(cleaned)
    if not m:
        return None
    body = m.group(1).strip().rstrip(".!")
    return body or None


from caelus.agent.instant_commands import InstantCommandMatcher, match_instant_desktop_command


def _get_cursor_position_or_center() -> Tuple[int, int]:
    """Returns current physical cursor coordinates on Windows, or (960, 540) fallback."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _POINT(ctypes.Structure):
                _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            configure_user32(user32, point=_POINT)
            pt = _POINT()
            if user32.GetCursorPos(ctypes.byref(pt)):
                return int(pt.x), int(pt.y)
        except Exception:
            pass
    return (960, 540)


def _match_instant_desktop_command(text: str) -> Optional[Tuple[str, Dict[str, Any], str]]:
    """Matches short, unambiguous imperative desktop commands (never questions)."""
    return match_instant_desktop_command(text, cursor_fn=_get_cursor_position_or_center)


def _build_user_message_content(text_content: str, image_data_url: Optional[str]) -> Any:
    """Builds either plain text or a multimodal content block list when a valid image data URL is provided."""
    if (
        isinstance(image_data_url, str)
        and image_data_url.startswith("data:image/")
        and ";base64," in image_data_url
    ):
        return [
            {"type": "text", "text": text_content},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ]
    return text_content


def _estimate_screen_context_hint(
    width: int, height: int, ocr_line_count: int, mark_count: int, num_ctx: Any
) -> Dict[str, Any]:
    """Rough payload estimate for an attached screen capture (~28px vision patches + ~12 tokens per mark/OCR line).

    Flags a warning when the capture alone would use more than half of the local context window,
    leaving too little room for the system prompt, tools, and chat history.
    """
    try:
        ctx = int(num_ctx)
    except (TypeError, ValueError):
        ctx = 4096
    w, h = max(0, int(width or 0)), max(0, int(height or 0))
    image_tokens = ((w + 27) // 28) * ((h + 27) // 28)
    approx_tokens = image_tokens + 12 * (int(ocr_line_count or 0) + int(mark_count or 0))
    return {
        "image_width": w,
        "image_height": h,
        "ocr_line_count": int(ocr_line_count or 0),
        "approx_tokens": approx_tokens,
        "num_ctx": ctx,
        "token_warning": approx_tokens > ctx // 2,
    }


class SingleInstanceError(CaelusError):
    """Raised when an attempt is made to start a duplicate daemon instance for the same user."""
    pass


def get_user_sid() -> str:
    """Retrieves current Windows user SID via Win32 Token API, falling back to whoami or username."""
    if sys.platform == "win32":
        try:
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            configure_advapi32(advapi32)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            configure_kernel32(kernel32)

            class SID_AND_ATTRIBUTES(ctypes.Structure):
                _fields_ = [("Sid", wintypes.LPVOID), ("Attributes", wintypes.DWORD)]

            class TOKEN_USER(ctypes.Structure):
                _fields_ = [("User", SID_AND_ATTRIBUTES)]


            h_proc = kernel32.GetCurrentProcess()
            h_token = wintypes.HANDLE()
            if advapi32.OpenProcessToken(h_proc, 0x0008, ctypes.byref(h_token)):  # TOKEN_QUERY = 0x0008
                try:
                    buf_size = wintypes.DWORD(0)
                    advapi32.GetTokenInformation(h_token, 1, None, 0, ctypes.byref(buf_size))  # TokenUser = 1
                    buf = ctypes.create_string_buffer(buf_size.value)
                    if advapi32.GetTokenInformation(h_token, 1, buf, buf_size.value, ctypes.byref(buf_size)):
                        token_user = ctypes.cast(buf, ctypes.POINTER(TOKEN_USER)).contents
                        p_str = wintypes.LPWSTR()
                        if advapi32.ConvertSidToStringSidW(token_user.User.Sid, ctypes.byref(p_str)):
                            sid_val = p_str.value
                            kernel32.LocalFree(p_str)
                            if sid_val:
                                return str(sid_val)
                finally:
                    kernel32.CloseHandle(h_token)
        except Exception as e:
            logger.debug("Win32 token SID retrieval failed: %s", e)

    # Subprocess fallback
    try:
        run_kwargs: Dict[str, Any] = {
            "text": True,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            run_kwargs["creationflags"] = _CREATE_NO_WINDOW
        out = subprocess.check_output(["whoami", "/user"], **run_kwargs)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].startswith("S-1-5-"):
                return parts[-1]
    except Exception:
        pass

    user = os.environ.get("USERNAME") or "default_user"
    return f"S-1-5-21-caelus-{user}"


def acquire_instance_mutex(user_sid: str) -> Tuple[Any, bool]:
    """Acquires Global\\CaelusCoreInstanceMutex-{user_sid}.

    Returns:
        (mutex_handle, is_primary_instance)
        If another instance holds the mutex, (None, False) is returned.
    """
    if sys.platform != "win32":
        return (None, True)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    configure_kernel32(kernel32)

    mutex_name = f"Global\\CaelusCoreInstanceMutex-{user_sid}"
    hMutex = kernel32.CreateMutexW(None, True, mutex_name)
    err = ctypes.get_last_error()
    if err == 183:  # ERROR_ALREADY_EXISTS
        if hMutex and hMutex != wintypes.HANDLE(-1).value:
            kernel32.CloseHandle(hMutex)
        return (None, False)

    if not hMutex or hMutex == wintypes.HANDLE(-1).value:
        # Fallback to Local\\ namespace if Global\\ requires elevation in this session
        local_name = f"Local\\CaelusCoreInstanceMutex-{user_sid}"
        hMutex = kernel32.CreateMutexW(None, True, local_name)
        err = ctypes.get_last_error()
        if err == 183:
            if hMutex and hMutex != wintypes.HANDLE(-1).value:
                kernel32.CloseHandle(hMutex)
            return (None, False)
        if not hMutex or hMutex == wintypes.HANDLE(-1).value:
            return (None, False)

    return (hMutex, True)


def release_instance_mutex(hMutex: Any) -> None:
    """Releases and closes the Win32 instance mutex handle."""
    if sys.platform == "win32" and hMutex and hMutex != wintypes.HANDLE(-1).value:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            configure_kernel32(kernel32)
            kernel32.ReleaseMutex(hMutex)
            kernel32.CloseHandle(hMutex)
        except Exception:
            pass


class _ScopedGatewayProxy:
    """Turn-scoped proxy preserving per-turn routing policy & model overrides without mutating shared ModelGateway."""

    def __init__(
        self,
        gateway: ModelGateway,
        policy: RoutingPolicy,
        allow_cloud_vision: bool = False,
        local_model_override: Optional[str] = None,
        fallback_model_override: Optional[str] = None,
        cloud_provider_override: Optional[str] = None,
        allow_cloud_vault: bool = False,
        task_tier: Optional[str] = None,
    ) -> None:
        self._gateway = gateway
        self.policy = policy
        self.allow_cloud_vision = allow_cloud_vision
        self.local_model_override = local_model_override
        self.fallback_model_override = fallback_model_override
        self.cloud_provider_override = cloud_provider_override
        self.allow_cloud_vault = allow_cloud_vault
        self.task_tier = task_tier

    @property
    def ollama(self):
        return getattr(self._gateway, "ollama", None)

    @property
    def openrouter(self):
        return getattr(self._gateway, "openrouter", None)

    def stream_chat(self, *args: Any, **kwargs: Any):
        if (
            hasattr(self._gateway, "_stream_chat_with_policy")
            and getattr(type(self._gateway), "stream_chat", None) is ModelGateway.stream_chat
        ):
            extra: Dict[str, Any] = {
                "allow_cloud_vision": self.allow_cloud_vision,
                "allow_cloud_vault": self.allow_cloud_vault,
            }
            if self.local_model_override is not None:
                extra["local_model_override"] = self.local_model_override
            if self.fallback_model_override is not None:
                extra["fallback_model_override"] = self.fallback_model_override
            if self.cloud_provider_override is not None:
                extra["cloud_provider_override"] = self.cloud_provider_override
            if self.task_tier is not None:
                extra["task_tier"] = self.task_tier
            return self._gateway._stream_chat_with_policy(
                self.policy,
                *args,
                **extra,
                **kwargs,
            )
        return self._gateway.stream_chat(*args, **kwargs)

    async def complete_chat(self, *args: Any, **kwargs: Any):
        if hasattr(self._gateway, "_complete_chat_with_policy"):
            return await self._gateway._complete_chat_with_policy(
                self.policy,
                *args,
                allow_cloud_vision=self.allow_cloud_vision,
                allow_cloud_vault=self.allow_cloud_vault,
                **kwargs,
            )
        return await self._gateway.complete_chat(*args, **kwargs)

    async def aclose(self) -> None:
        if hasattr(self._gateway, "aclose"):
            await self._gateway.aclose()


def _resolve_repo_git_commit() -> str:
    """Returns the short git commit hash of the CAELUS repository, or package version when frozen."""
    if getattr(sys, "frozen", False):
        from caelus import __version__
        return f"v{__version__}"
    try:
        repo_root = Path(__file__).resolve().parents[3]
        run_kwargs: Dict[str, Any] = {
            "cwd": str(repo_root),
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
            "text": True,
            "timeout": 1.5,
        }
        if sys.platform == "win32":
            run_kwargs["creationflags"] = _CREATE_NO_WINDOW
        out = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], **run_kwargs).strip()
        return out or "unknown"
    except Exception:
        return "unknown"


class CaelusCoreService:
    """Headless daemon managing intelligence subsystems, memory, gateway, and cognitive execution."""

    def __init__(
        self,
        cfg: Optional[CaelusConfig] = None,
        gateway: Optional[ModelGateway] = None,
        firewall: Optional[ExecutionFirewall] = None,
        audit_ledger: Optional[AuditLedger] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        user_sid: Optional[str] = None,
        enforce_mutex: bool = True,
        safe_mode: bool = False,
    ) -> None:
        self.cfg = cfg or get_config()
        self.user_sid = user_sid or get_user_sid()
        self.enforce_mutex = enforce_mutex
        self.safe_mode = bool(safe_mode)
        self._mutex_handle: Any = None
        self._running: bool = False
        self._git_commit: str = _resolve_repo_git_commit()
        self._started_at: Optional[str] = None
        from collections import deque
        self._recent_turn_timelines: deque = deque(maxlen=20)
        self._instant_matcher = InstantCommandMatcher()

        # Subsystems
        try:
            init_policy = RoutingPolicy(str(getattr(self.cfg, "gateway_policy", "local_only")).lower())
        except Exception:
            init_policy = RoutingPolicy.LOCAL_ONLY
        self.gateway = gateway or ModelGateway(
            policy=init_policy,
            defer_model_discovery=True,
            cfg=self.cfg,
        )
        self.cost_ledger: Optional[Any] = None
        if not self.safe_mode and getattr(self.gateway, "cost_ledger", None) is None:
            try:
                from caelus.gateway.cost_ledger import CostLedger
                self.cost_ledger = CostLedger(db_path=Path(self.cfg.data_dir) / "usage.db")
                if isinstance(self.gateway, ModelGateway):
                    self.gateway.cost_ledger = self.cost_ledger
            except Exception as cl_err:
                logger.debug("CostLedger initialization skipped: %s", cl_err)
        self.resource_governor = getattr(self.gateway, "resource_governor", None)
        if self.resource_governor is None:
            from caelus.gateway.resource_governor import ResourceGovernor
            self.resource_governor = ResourceGovernor()
        self.audit_ledger = audit_ledger or (getattr(firewall, "audit_ledger", None) if firewall is not None else None) or AuditLedger()
        self.firewall = firewall or ExecutionFirewall(
            workspace_root=self.cfg.workspace_root,
            audit_ledger=self.audit_ledger,
            user_sid=self.user_sid,
            config=self.cfg,
        )
        if getattr(self.firewall, "config", None) is None:
            self.firewall.config = self.cfg
        if self.firewall is not None and hasattr(self.firewall, "on_guide_annotation"):
            self.firewall.on_guide_annotation = lambda preview: self._emit_event(
                "overlay_guide",
                dict(preview) if isinstance(preview, dict) else {"preview": str(preview)},
            )
        if self.firewall is not None and hasattr(self.firewall, "set_swarm_handler"):
            self.firewall.set_swarm_handler(self.run_companion_swarm)

        self.memory_store = memory_store
        self.embedding_engine: Optional[EmbeddingEngine] = None
        self.retriever: Optional[HybridRetriever] = None
        self.compactor: Optional[ContextCompactor] = None
        self.obsidian_vault: Optional[Any] = None
        self.obsidian_sync: Optional[Any] = None
        self.vault_auditor: Optional[Any] = None
        self.graph_rag: Optional[Any] = None

        self.orchestrator: Optional[AgentOrchestrator] = None
        self.critique_gate: Optional[Any] = None
        self.tombstone_ledger: Optional[Any] = None
        self.consolidator: Optional[AutoDreamConsolidator] = None
        self.memory_extractor: Optional[Any] = None
        self.procedural_store: Optional[Any] = None
        self.learnings_ledger: Optional[Any] = None
        self.core_scratchpad: Optional[Any] = None
        self.skill_markdown_registry: Optional[Any] = None
        self._ui_som_engine: Optional[Any] = None
        self.task_storage: Optional[Any] = None
        from caelus.core.event_bus import EventBus
        self.event_bus = EventBus()
        self.proactive_engine: Optional[Any] = None
        self.mcp_host: Optional[Any] = None
        self.telegram_bridge: Optional[Any] = None
        self.recovered_plans: List[Any] = []
        self._active_plan_tasks: Dict[str, asyncio.Task[Any]] = {}
        self.telemetry = LatencyTelemetry()
        self._event_sink: Optional[Callable[[str, Dict[str, Any]], Any]] = None
        self._session_histories: Dict[str, List[ChatMessage]] = {}
        self._session_system_snapshots: Dict[str, str] = {}
        self._session_snapshot_meta: Dict[str, Tuple[str, str]] = {}
        self._bg_extract_tasks: Dict[asyncio.Task[None], str] = {}
        self._session_locks: Dict[str, asyncio.Lock] = {}
        self._maintenance_lock = asyncio.Lock()
        self._restoring: bool = False
        self._active_turns: int = 0
        self._warmup_state: Dict[str, str] = {"embeddings": "idle", "obsidian": "idle"}
        self._warmup_errors: Dict[str, str] = {}
        self._warmup_done: Optional[asyncio.Event] = None
        self._warmup_task: Optional[asyncio.Task[None]] = None
        self.quarantine_mode: bool = False
        self.quarantine_reason: str = ""
        comp_cfg = getattr(self.cfg, "companion", None)
        self.active_companion_id: str = (
            getattr(comp_cfg, "active_companion", None)
            or getattr(comp_cfg, "default_companion", None)
            or "satura"
        )
        self._companions: Dict[str, Any] = {}
        from caelus.companions.roles import DEFAULT_SPECIALIST_ROLE_ID, normalize_role_id
        raw_role = (
            getattr(comp_cfg, "active_role", None)
            or getattr(comp_cfg, "default_role", None)
            or DEFAULT_SPECIALIST_ROLE_ID
        )
        try:
            self.active_role_id: str = normalize_role_id(raw_role)
        except ValueError:
            self.active_role_id = DEFAULT_SPECIALIST_ROLE_ID
        self._session_roles: Dict[str, str] = {}
        self._session_cancel_tokens: Dict[str, Any] = {}
        self.subagent_supervisor: Optional[Any] = None
        self._v2_lock = threading.Lock()
        self._voice_status_cache: Optional[Tuple[float, Dict[str, Any]]] = None
        self._ambient_store: Optional[Any] = None
        self._workflow_miner: Optional[Any] = None
        self._tts_registry: Optional[Any] = None
        self._speak_test_tts: Optional[Any] = None
        self._speak_test_tts_key: Optional[Tuple[Any, Any, Any]] = None
        self._event_trigger_engine: Optional[Any] = None

    def _get_v2_lock(self) -> threading.Lock:
        lock = getattr(self, "_v2_lock", None)
        if lock is None:
            lock = threading.Lock()
            self._v2_lock = lock
        return lock

    def register_event_sink(self, sink: Callable[[str, Dict[str, Any]], Any]) -> None:
        """Registers a callback(event_name, data) for unsolicited daemon push events."""
        self._event_sink = sink

    def _emit_event(self, event_name: str, data: Dict[str, Any]) -> None:
        """Dispatches an unsolicited event to the registered IPC event sink if present."""
        if self._event_sink is not None:
            try:
                self._event_sink(event_name, data)
            except Exception as exc:
                logger.debug("Event sink failed for '%s': %s", event_name, exc)

    def _emit_turn_telemetry(
        self,
        tt: Any,
        event: TurnCompleted,
        session_id: str,
        ephemeral: bool,
    ) -> None:
        usage = event.usage or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        total_tokens = int(usage.get("total_tokens") or (prompt_tokens + completion_tokens))
        cached_tokens = int(usage.get("cached_tokens") or 0)
        cache_hit_ratio: Optional[float] = (
            round(cached_tokens / prompt_tokens, 4)
            if prompt_tokens > 0 and cached_tokens > 0
            else None
        )
        self.telemetry.end_turn(tt.turn_id, model=event.model)
        gen_ms = event.gen_duration_ms
        tps = tt.tokens_per_second
        if gen_ms and gen_ms > 1.0:
            tok_num = completion_tokens if completion_tokens > 0 else tt.token_count
            if tok_num > 0:
                tps = round(tok_num / (gen_ms / 1000.0), 2)
        raw_payload: Dict[str, Any] = {
            "session_id": session_id,
            "ephemeral": ephemeral,
            "model": event.model or getattr(self.gateway, "active_model", None),
            "ttft_ms": round(tt.ttft_ms, 1) if tt.ttft_ms is not None else None,
            "tokens_per_second": tps,
            "gen_duration_ms": gen_ms,
            "turn_latency_ms": round(tt.turn_latency_ms, 1) if tt.turn_latency_ms is not None else None,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
            "cached_tokens": cached_tokens if cached_tokens > 0 else None,
            "cache_hit_ratio": cache_hit_ratio,
            "tool_calls_executed": event.tool_calls_executed,
        }
        scrubbed = scrub_telemetry_metadata(raw_payload)
        if self._event_sink is not None:
            try:
                self._event_sink("telemetry", scrubbed)
            except Exception as exc:
                logger.debug("Telemetry event sink failed: %s", exc)

    def get_active_companion(self, companion_id: Optional[str] = None):
        """Returns the service-scoped CompanionPersonality (defaulting to Satura)."""
        from caelus.companions import get_companion
        target_id = (companion_id or self.active_companion_id or "satura").lower().strip()
        if target_id not in self._companions:
            self._companions[target_id] = get_companion(target_id)
        return self._companions[target_id]

    def set_active_companion(self, companion_id: str):
        """Switches the active companion, persists it, updates voice pipeline, and returns its CompanionPersonality."""
        from caelus.companions import get_companion
        companion = get_companion(companion_id)
        self.active_companion_id = companion.id
        comp_cfg = getattr(self.cfg, "companion", None)
        if comp_cfg is not None:
            comp_cfg.active_companion = companion.id
            self._save_config()
        vp = getattr(self, "_voice_pipeline", None)
        if vp is not None and hasattr(vp, "set_companion_voice"):
            try:
                vp.set_companion_voice(companion.id)
            except Exception as exc:
                logger.debug("Could not sync voice pipeline companion voice: %s", exc)
        logger.info("Companion switched: id=%s name=%s voice=%s", companion.id, companion.name, companion.voice_id)
        return companion

    def get_active_voice_id(self, companion_id: Optional[str] = None) -> str:
        """Returns the Kokoro voice ID for the active (or specified) companion."""
        return self.get_active_companion(companion_id).voice_id

    def get_active_role(
        self,
        session_id: Optional[str] = None,
        role_id: Optional[str] = None,
    ):
        """Returns the SpecialistRolePolicy for role_id, session_id, or service default."""
        from caelus.companions.roles import get_specialist_role
        if role_id is not None:
            return get_specialist_role(role_id)
        if session_id and session_id in self._session_roles:
            return get_specialist_role(self._session_roles[session_id])
        return get_specialist_role(self.active_role_id)

    def set_active_role(
        self,
        role_id: str,
        session_id: Optional[str] = None,
    ):
        """Validates and activates a functional SpecialistRole independently of CompanionIdentity."""
        from caelus.companions.roles import get_specialist_role
        policy = get_specialist_role(role_id)
        canonical = policy.id.value
        if session_id:
            self._session_roles[session_id] = canonical
        self.reload_session_snapshot(session_id)
        if not session_id or not str(session_id).startswith("telegram:"):
            self.active_role_id = canonical
            if not session_id:
                self._session_roles["default"] = canonical
            comp_cfg = getattr(self.cfg, "companion", None)
            if comp_cfg is not None:
                comp_cfg.active_role = canonical
                self._save_config()
        if self.firewall is not None and hasattr(self.firewall, "set_session_role"):
            target_sid = session_id or "default"
            self.firewall.set_session_role(target_sid, canonical)
        if self.memory_store is not None and not self.quarantine_mode and hasattr(self.memory_store, "_sync_set_session_role"):
            try:
                self.memory_store._sync_set_session_role(
                    session_id or "default",
                    canonical,
                    companion_id=self.active_companion_id,
                )
            except Exception as exc:
                logger.debug("Could not persist session role: %s", exc)
        return policy

    def list_roles(self) -> List[Dict[str, Any]]:
        """Returns metadata and RBAC summaries for all four specialist roles."""
        from caelus.companions.roles import list_specialist_roles
        return list_specialist_roles()

    def list_subagent_runs(
        self,
        limit: int = 50,
        parent_session_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Returns bounded subagent delegation audit trace records."""
        if self.subagent_supervisor is not None:
            return self.subagent_supervisor.list_runs(limit=limit, parent_session_id=parent_session_id)
        if self.task_storage is not None and hasattr(self.task_storage, "list_subagent_runs"):
            return self.task_storage.list_subagent_runs(limit=limit, parent_session_id=parent_session_id)
        return []

    async def delegate_subtasks(
        self,
        specs: List[Dict[str, Any]],
        parent_session_id: str = "default",
        parent_role_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Delegates one or more bounded specialist subtasks under parent_role_id supervision."""
        if self.subagent_supervisor is None:
            raise RuntimeError("SubagentSupervisor is not initialized. Call start() first.")
        from caelus.agent.supervisor import SubagentTaskSpec
        active_parent_role = parent_role_id or self.get_active_role(session_id=parent_session_id).id.value
        task_specs = [
            SubagentTaskSpec(
                target_role=str(s.get("target_role") or "scholar"),
                objective=str(s.get("objective") or ""),
                context_slice=str(s.get("context_slice") or ""),
                companion_id=s.get("companion_id") or self.active_companion_id,
                max_tool_turns=int(s.get("max_tool_turns", 4)),
                max_tokens=s.get("max_tokens", 1024),
                timeout_seconds=float(s.get("timeout_seconds", 90.0)),
                expected_format=s.get("expected_format"),
            )
            for s in specs
        ]
        parent_tok = getattr(self, "_session_cancel_tokens", {}).get(parent_session_id)
        return await self.subagent_supervisor.delegate_batch(
            task_specs,
            parent_session_id=parent_session_id,
            parent_role_id=active_parent_role,
            parent_cancel_token=parent_tok,
        )

    async def run_companion_swarm(
        self,
        tasks: List[Dict[str, Any]],
        max_concurrency: int = 3,
        parent_session_id: str = "swarm",
        on_event: Optional[Callable[[Dict[str, Any]], Any]] = None,
    ) -> Dict[str, Any]:
        """Executes a bounded parallel companion swarm and emits swarm_progress events."""
        if not isinstance(tasks, list) or not tasks:
            raise ValueError("tasks must be a non-empty list.")
        if len(tasks) > 6:
            raise ValueError(f"tasks count {len(tasks)} exceeds maximum allowed (6).")
        if self.subagent_supervisor is None:
            raise RuntimeError("SubagentSupervisor is not initialized. Call start() first.")

        from dataclasses import asdict
        from inspect import isawaitable
        from caelus.agent.swarm import CompanionSwarmCoordinator, SwarmWorkerSpec

        specs: List[SwarmWorkerSpec] = []
        for idx, item in enumerate(tasks):
            if not isinstance(item, dict):
                raise ValueError(f"tasks[{idx}] must be an object.")
            prompt = str(item.get("prompt") or "").strip()
            if not prompt:
                raise ValueError(f"tasks[{idx}].prompt must be a non-empty string.")
            raw_timeout = item.get("timeout_s", 90.0)
            if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, (int, float)):
                raise ValueError(f"tasks[{idx}].timeout_s must be a finite number.")
            timeout_s = float(raw_timeout)
            if not math.isfinite(timeout_s) or not (0.1 <= timeout_s <= 120.0):
                raise ValueError(f"tasks[{idx}].timeout_s must be finite and in [0.1, 120.0].")
            specs.append(
                SwarmWorkerSpec(
                    task_id=str(item.get("task_id") or f"task-{idx + 1}"),
                    companion_id=str(item.get("companion_id") or "satura"),
                    role_id=str(item.get("role_id") or "companion"),
                    prompt=prompt,
                    timeout_s=timeout_s,
                    allowed_tools=item.get("allowed_tools"),
                )
            )

        async def _forward_event(ev: Any) -> None:
            payload = asdict(ev)
            self._emit_event("swarm_progress", payload)
            if on_event is not None:
                res = on_event(payload)
                if isawaitable(res):
                    await res

        bounded_conc = max(1, min(int(max_concurrency), 4))
        coord = CompanionSwarmCoordinator(
            supervisor=self.subagent_supervisor,
            max_concurrency=bounded_conc,
            on_event=_forward_event,
            user_name=getattr(getattr(self, "cfg", None), "user_name", "") or "",
        )
        parent_tok = getattr(self, "_session_cancel_tokens", {}).get(parent_session_id)
        result = await coord.run(
            specs,
            parent_session_id=parent_session_id,
            parent_cancel_token=parent_tok,
        )
        return asdict(result)

    def cancel_active_turn(self, session_id: str, reason: str = "Turn cancelled by user") -> bool:
        """Cancels an active turn's CancellationToken and cascades immediately to child subagents."""
        cancelled_any = False
        tok = self._session_cancel_tokens.get(session_id)
        if tok is not None and not tok.is_cancelled:
            tok.cancel(reason)
            cancelled_any = True
        if self.subagent_supervisor is not None:
            if self.subagent_supervisor.cancel_children(session_id, reason=reason) > 0:
                cancelled_any = True
        return cancelled_any

    def list_local_models(self) -> Dict[str, Any]:
        """Returns installed Ollama models and the currently active local model."""
        from caelus.gateway.ollama_provider import get_installed_ollama_models
        models = get_installed_ollama_models(self.cfg.ollama_url)
        active = getattr(getattr(self.gateway, "ollama", None), "model", None) or self.cfg.local_model
        return {"active_model": active, "models": models}

    def _save_config(self) -> None:
        """Persists current CaelusConfig atomically to ~/.caelus/config.json."""
        try:
            cfg_path = (
                (self.cfg.data_dir / "config.json")
                if getattr(self.cfg, "data_dir", None)
                else (Path.home() / ".caelus" / "config.json")
            )
            self.cfg.save_to_file(cfg_path)
        except Exception as exc:
            logger.debug("Could not persist CaelusConfig: %s", exc)

    def set_local_model(self, model_name: str) -> str:
        """Switches the active local Ollama model and persists it to config.json."""
        if self._active_turns > 0:
            raise ValueError("Cannot switch local model while a turn is active")
        clean = (model_name or "").strip()
        if not clean:
            raise ValueError("Model name cannot be empty")
        self.cfg.local_model = clean
        if getattr(self.gateway, "ollama", None) is not None and hasattr(self.gateway.ollama, "model"):
            self.gateway.ollama.model = clean
        self._save_config()
        return clean

    def set_workspace_root(self, workspace_path: str) -> Dict[str, Any]:
        """Updates the active project workspace root across config, firewall, path/process guards, and critique gate."""
        raw = (workspace_path or "").strip()
        if not raw:
            raise ValueError("Workspace folder path cannot be empty.")
        ws_path = Path(raw).expanduser().resolve()
        if not ws_path.is_dir():
            raise ValueError(f"Workspace folder does not exist or is not a directory: {ws_path}")

        old_ws = getattr(self.cfg, "workspace_root", None)
        self.cfg.workspace_root = ws_path
        if self.firewall is not None:
            self.firewall.workspace_root = ws_path
            if getattr(self.firewall, "process_guard", None) is not None:
                self.firewall.process_guard.workspace_root = ws_path
            if hasattr(self.firewall, "path_guard"):
                if hasattr(self.firewall.path_guard, "workspace_root"):
                    self.firewall.path_guard.workspace_root = ws_path
                if hasattr(self.firewall.path_guard, "allowed_roots"):
                    roots = [
                        r for r in (self.firewall.path_guard.allowed_roots or [])
                        if old_ws is None or Path(r).resolve() != Path(old_ws).resolve()
                    ]
                    if ws_path not in roots:
                        roots.insert(0, ws_path)
                    self.firewall.path_guard.allowed_roots = roots
        if self.critique_gate is not None and hasattr(self.critique_gate, "workspace_root"):
            self.critique_gate.workspace_root = ws_path
        self.reload_session_snapshot(None)
        self._save_config()
        logger.info("Workspace root updated: %s", ws_path)
        return {"workspace_root": str(ws_path)}

    def get_desktop_control_settings(self) -> Dict[str, Any]:
        """Returns current desktop control mode, privacy exclusions, and instant-command flags."""
        dc = getattr(self.cfg, "desktop_control", None)
        mode = (
            self.firewall.get_desktop_control_mode()
            if (self.firewall is not None and hasattr(self.firewall, "get_desktop_control_mode"))
            else getattr(dc, "mode", "drive")
        )
        return {
            "mode": mode,
            "excluded_apps": list(getattr(dc, "excluded_apps", []) or []),
            "instant_commands_enabled": bool(getattr(dc, "instant_commands_enabled", True)),
            "double_esc_abort": bool(getattr(dc, "double_esc_abort", True)),
        }

    def update_desktop_control_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Updates and persists desktop control settings, syncing ExecutionFirewall mode live."""
        from caelus.config import DesktopControlConfig

        if getattr(self.cfg, "desktop_control", None) is None:
            self.cfg.desktop_control = DesktopControlConfig()
        dc = self.cfg.desktop_control

        if "mode" in updates and updates["mode"] is not None:
            clean_mode = str(updates["mode"]).strip().lower()
            if clean_mode not in ("drive", "guide", "dry_run"):
                raise ValueError(
                    f"Unsupported desktop control mode '{updates['mode']}'. Expected 'drive', 'guide', or 'dry_run'."
                )
            dc.mode = clean_mode
            if self.firewall is not None and hasattr(self.firewall, "set_desktop_control_mode"):
                self.firewall.set_desktop_control_mode(clean_mode)

        if "excluded_apps" in updates and updates["excluded_apps"] is not None:
            raw_excl = updates["excluded_apps"]
            if isinstance(raw_excl, str):
                items = [part.strip() for part in raw_excl.split(",")]
            elif isinstance(raw_excl, list):
                items = [str(part).strip() for part in raw_excl]
            else:
                raise ValueError("excluded_apps must be a list of strings or a comma-separated string.")
            seen_lower: set[str] = set()
            deduped: List[str] = []
            for item in items:
                if not item:
                    continue
                low = item.lower()
                if low not in seen_lower:
                    seen_lower.add(low)
                    deduped.append(item)
            dc.excluded_apps = deduped

        if "instant_commands_enabled" in updates and updates["instant_commands_enabled"] is not None:
            dc.instant_commands_enabled = bool(updates["instant_commands_enabled"])

        if "double_esc_abort" in updates and updates["double_esc_abort"] is not None:
            dc.double_esc_abort = bool(updates["double_esc_abort"])

        self._save_config()
        return self.get_desktop_control_settings()

    def set_policy(self, policy_str: str) -> str:
        """Updates the persistent ModelGateway routing policy."""
        clean = (policy_str or "").strip().lower()
        policy = RoutingPolicy(clean)
        if hasattr(self.gateway, "policy"):
            self.gateway.policy = policy
        self.cfg.gateway_policy = policy.value
        self._save_config()
        return policy.value

    def update_inference_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Updates inference sampling/context parameters and syncs local Ollama options."""
        inf = self.cfg.inference
        if "temperature" in updates and updates["temperature"] is not None:
            temp = float(updates["temperature"])
            inf.temperature = max(0.0, min(2.0, temp))
        if "num_ctx" in updates and updates["num_ctx"] is not None:
            inf.num_ctx = max(512, min(262144, int(updates["num_ctx"])))
        if "max_tokens" in updates:
            mt = updates["max_tokens"]
            inf.max_tokens = None if mt in (None, "", 0) else max(16, int(mt))
        if "keep_alive" in updates and updates["keep_alive"]:
            inf.keep_alive = str(updates["keep_alive"])
        if "flash_attention" in updates:
            inf.flash_attention = bool(updates["flash_attention"])
        if "allow_cloud_vision" in updates:
            self.cfg.allow_cloud_vision = bool(updates["allow_cloud_vision"])
        if "allow_cloud_vault" in updates:
            self.cfg.allow_cloud_vault = bool(updates["allow_cloud_vault"])
        if getattr(self.gateway, "ollama", None) is not None and hasattr(self.gateway.ollama, "inference_config"):
            self.gateway.ollama.inference_config = inf
        self._save_config()
        return {
            "temperature": inf.temperature,
            "num_ctx": inf.num_ctx,
            "max_tokens": inf.max_tokens,
            "keep_alive": inf.keep_alive,
            "flash_attention": inf.flash_attention,
            "allow_cloud_vision": self.cfg.allow_cloud_vision,
            "allow_cloud_vault": self.cfg.allow_cloud_vault,
        }

    def get_hardware_profile(self) -> Dict[str, Any]:
        """Detects RAM/GPU VRAM and returns adaptive tier recommendations."""
        from caelus.gateway.hardware import detect_hardware_profile
        return detect_hardware_profile(
            ollama_url=getattr(self.cfg, "ollama_url", "http://localhost:11434"),
            active_model=getattr(self.cfg, "local_model", "llama3.2:3b"),
        )

    def set_cloud_provider(
        self,
        provider_id: str,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Switches the active cloud provider preset and optional per-provider model/base URL."""
        from caelus.config import get_api_key
        from caelus.gateway.openai_compatible_provider import get_cloud_provider_spec

        spec = get_cloud_provider_spec(provider_id)
        self.cfg.cloud_provider = spec.provider_id
        if model and str(model).strip():
            clean_model = str(model).strip()
            self.cfg.cloud_models[spec.provider_id] = clean_model
            if spec.provider_id == "openrouter" or not getattr(self.cfg, "fallback_model", ""):
                self.cfg.fallback_model = clean_model
        else:
            clean_model = self.cfg.cloud_models.get(spec.provider_id) or spec.default_model

        if spec.provider_id == "freellmapi" and base_url and str(base_url).strip():
            self.cfg.freellmapi_base_url = str(base_url).strip().rstrip("/")

        if hasattr(self.gateway, "reload_cloud_provider"):
            self.gateway.reload_cloud_provider(self.cfg)
        self._save_config()
        active_url = self.cfg.freellmapi_base_url if spec.provider_id == "freellmapi" else spec.base_url
        return {
            "cloud_provider": spec.provider_id,
            "display_name": spec.display_name,
            "model": clean_model,
            "base_url": active_url,
            "configured": bool(get_api_key(spec.keyring_service)),
        }

    def set_api_key_secret(self, provider_id: str, api_key: str) -> Dict[str, Any]:
        """Stores or removes a cloud provider API key in Windows Credential Manager (never returns raw secret)."""
        from caelus.config import delete_api_key, set_api_key
        from caelus.gateway.openai_compatible_provider import get_cloud_provider_spec

        spec = get_cloud_provider_spec(provider_id)
        clean_key = (api_key or "").strip()
        if clean_key:
            set_api_key(spec.keyring_service, clean_key)
        else:
            delete_api_key(spec.keyring_service)

        if hasattr(self.gateway, "reload_cloud_provider") and getattr(self.cfg, "cloud_provider", "openrouter") == spec.provider_id:
            self.gateway.reload_cloud_provider(self.cfg)
        return {"provider": spec.provider_id, "configured": bool(clean_key)}

    async def test_cloud_provider(
        self,
        provider_id: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Tests live reachability & credentials for the specified or active cloud provider."""
        from caelus.gateway.router import build_cloud_provider_from_config

        prov = build_cloud_provider_from_config(
            self.cfg,
            provider_id=provider_id,
            model_override=model,
            base_url_override=base_url,
        )
        return await prov.test_connection()

    async def pull_local_model(
        self,
        model_name: str,
        progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Pulls an Ollama model cleanly via streaming POST /api/pull and reports progress."""
        import httpx
        from caelus.gateway.ollama_provider import aensure_ollama_running

        clean = (model_name or "").strip()
        if not clean:
            raise ValueError("Model name cannot be empty")
        base_url = getattr(self.cfg, "ollama_url", "http://localhost:11434").rstrip("/")
        await aensure_ollama_running(base_url)

        last_status = "starting"
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0), trust_env=False) as client:
            async with client.stream("POST", f"{base_url}/api/pull", json={"name": clean, "stream": True}) as resp:
                if resp.status_code != 200:
                    err_body = (await resp.aread()).decode("utf-8", errors="replace")
                    raise RuntimeError(f"Ollama pull failed (HTTP {resp.status_code}): {err_body}")
                async for line in resp.aiter_lines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        chunk = json.loads(line)
                    except Exception:
                        continue
                    if isinstance(chunk, dict) and chunk.get("error"):
                        raise RuntimeError(str(chunk["error"]))
                    last_status = str(chunk.get("status") or last_status)
                    total = chunk.get("total")
                    completed = chunk.get("completed")
                    pct = round((float(completed) / float(total)) * 100.0, 1) if (isinstance(total, (int, float)) and total > 0 and isinstance(completed, (int, float))) else None
                    if progress_cb is not None:
                        progress_cb({
                            "model": clean,
                            "status": last_status,
                            "completed": completed,
                            "total": total,
                            "percent": pct,
                        })
        return {"model": clean, "status": "success"}

    def get_onboarding_state(self) -> Dict[str, Any]:
        """Returns non-secret onboarding, workspace, Obsidian, and multi-provider configuration status."""
        from caelus.config import get_api_key
        from caelus.gateway.openai_compatible_provider import CLOUD_PROVIDER_SPECS

        configured_providers = {
            pid: bool(get_api_key(spec.keyring_service))
            for pid, spec in CLOUD_PROVIDER_SPECS.items()
        }
        obs_cfg = getattr(self.cfg, "obsidian", None)
        speech_cfg = getattr(self.cfg, "speech", None)
        comp_cfg = getattr(self.cfg, "companion", None)
        inf_cfg = getattr(self.cfg, "inference", None)
        kokoro_ready = bool(
            speech_cfg
            and speech_cfg.resolved_tts_model_path is not None
            and speech_cfg.resolved_tts_voices_path is not None
        )
        return {
            "user_name": getattr(self.cfg, "user_name", "") or "",
            "onboarding_completed": bool(getattr(self.cfg, "onboarding_completed", False)),
            "terms_version": getattr(self.cfg, "terms_version", None),
            "terms_accepted_at": getattr(self.cfg, "terms_accepted_at", None),
            "gateway_policy": self.gateway.policy.value if hasattr(self.gateway, "policy") else getattr(self.cfg, "gateway_policy", "local_only"),
            "local_model": getattr(self.cfg, "local_model", "llama3.2:3b"),
            "vision_model": getattr(self.cfg, "vision_model", None),
            "ollama_url": getattr(self.cfg, "ollama_url", "http://localhost:11434"),
            "allow_cloud_vision": bool(getattr(self.cfg, "allow_cloud_vision", False)),
            "allow_cloud_vault": bool(getattr(self.cfg, "allow_cloud_vault", False)),
            "cloud_provider": getattr(self.cfg, "cloud_provider", "openrouter"),
            "cloud_models": dict(getattr(self.cfg, "cloud_models", {}) or {}),
            "freellmapi_base_url": getattr(self.cfg, "freellmapi_base_url", "http://localhost:3001/v1"),
            "configured_providers": configured_providers,
            "inference": {
                "temperature": getattr(inf_cfg, "temperature", 0.7),
                "num_ctx": getattr(inf_cfg, "num_ctx", 4096),
                "max_tokens": getattr(inf_cfg, "max_tokens", None),
                "keep_alive": getattr(inf_cfg, "keep_alive", "5m"),
                "flash_attention": getattr(inf_cfg, "flash_attention", False),
            },
            "workspace_root": str(getattr(self.cfg, "workspace_root", Path.cwd())),
            "obsidian": {
                "enabled": bool(getattr(obs_cfg, "enabled", False)) if obs_cfg else False,
                "vault_path": str(obs_cfg.vault_path) if (obs_cfg and obs_cfg.vault_path) else "",
                "caelus_folder": getattr(obs_cfg, "caelus_folder", "_caelus") if obs_cfg else "_caelus",
                "sync_mode": getattr(obs_cfg, "sync_mode", "auto_watch") if obs_cfg else "auto_watch",
            },
            "active_companion": self.active_companion_id,
            "default_companion": getattr(comp_cfg, "default_companion", "satura") if comp_cfg else "satura",
            "active_role": self.active_role_id,
            "role_models": dict(getattr(comp_cfg, "role_models", {}) or {}) if comp_cfg else {},
            "voice_ready": {
                "kokoro_ready": kokoro_ready,
                "tts_model_path": str(speech_cfg.resolved_tts_model_path) if (speech_cfg and speech_cfg.resolved_tts_model_path) else None,
            },
            "desktop_control": self.get_desktop_control_settings(),
        }

    async def complete_onboarding(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Applies user profile, terms acceptance, provider credentials, workspace, Obsidian vault, and marks onboarding complete."""
        from datetime import datetime, timezone

        if "terms_accepted" in payload:
            if not bool(payload.get("terms_accepted")):
                raise ValueError("Terms & Conditions must be accepted to complete onboarding.")
        elif not getattr(self.cfg, "terms_accepted_at", None):
            raise ValueError("Terms & Conditions must be accepted to complete onboarding.")

        if "user_name" in payload and payload["user_name"] is not None:
            self.cfg.user_name = str(payload["user_name"]).strip()[:80]
        if "terms_version" in payload and payload["terms_version"]:
            self.cfg.terms_version = str(payload["terms_version"])
        elif not getattr(self.cfg, "terms_version", None):
            self.cfg.terms_version = "2026-12-v1.0"
        if "terms_accepted" in payload and bool(payload["terms_accepted"]) and not getattr(self.cfg, "terms_accepted_at", None):
            self.cfg.terms_accepted_at = datetime.now(timezone.utc).isoformat()

        api_keys = payload.get("api_keys")
        if isinstance(api_keys, dict):
            for pid, raw_key in api_keys.items():
                if raw_key is not None and str(raw_key).strip():
                    self.set_api_key_secret(str(pid), str(raw_key))

        if payload.get("freellmapi_base_url"):
            self.cfg.freellmapi_base_url = str(payload["freellmapi_base_url"]).strip().rstrip("/")

        if isinstance(payload.get("cloud_models"), dict):
            for pid, mod in payload["cloud_models"].items():
                if mod and str(mod).strip():
                    self.cfg.cloud_models[str(pid).lower()] = str(mod).strip()

        if payload.get("cloud_provider"):
            self.set_cloud_provider(
                str(payload["cloud_provider"]),
                model=self.cfg.cloud_models.get(str(payload["cloud_provider"]).lower()),
                base_url=self.cfg.freellmapi_base_url,
            )

        if payload.get("local_model") and self._active_turns == 0:
            clean_local = str(payload["local_model"]).strip()
            if clean_local:
                self.cfg.local_model = clean_local
                if getattr(self.gateway, "ollama", None) is not None and hasattr(self.gateway.ollama, "model"):
                    self.gateway.ollama.model = clean_local

        if payload.get("gateway_policy"):
            self.set_policy(str(payload["gateway_policy"]))

        if "allow_cloud_vision" in payload:
            self.cfg.allow_cloud_vision = bool(payload["allow_cloud_vision"])

        ws_raw = str(payload.get("workspace_root") or "").strip()
        if ws_raw:
            ws_path = Path(ws_raw).expanduser().resolve()
            if ws_path.is_dir():
                old_ws = getattr(self.cfg, "workspace_root", None)
                self.cfg.workspace_root = ws_path
                if self.firewall is not None:
                    self.firewall.workspace_root = ws_path
                    if getattr(self.firewall, "process_guard", None) is not None:
                        self.firewall.process_guard.workspace_root = ws_path
                    if hasattr(self.firewall, "path_guard"):
                        if hasattr(self.firewall.path_guard, "workspace_root"):
                            self.firewall.path_guard.workspace_root = ws_path
                        if hasattr(self.firewall.path_guard, "allowed_roots"):
                            roots = [
                                r for r in (self.firewall.path_guard.allowed_roots or [])
                                if old_ws is None or Path(r).resolve() != Path(old_ws).resolve()
                            ]
                            if ws_path not in roots:
                                roots.insert(0, ws_path)
                            self.firewall.path_guard.allowed_roots = roots

        obs_payload = payload.get("obsidian")
        if isinstance(obs_payload, dict):
            obs_enabled = bool(obs_payload.get("enabled", False))
            obs_path_raw = str(obs_payload.get("vault_path") or "").strip()
            self.cfg.obsidian.enabled = obs_enabled
            self.cfg.obsidian.vault_path = Path(obs_path_raw).expanduser() if obs_path_raw else None
            if obs_payload.get("caelus_folder"):
                self.cfg.obsidian.caelus_folder = str(obs_payload["caelus_folder"]).strip() or "_caelus"
            if obs_enabled and self.cfg.obsidian.resolved_vault_path is not None:
                try:
                    from caelus.memory.obsidian import ObsidianVault
                    vault = ObsidianVault(self.cfg.obsidian.resolved_vault_path, config=self.cfg.obsidian)
                    if vault.is_available():
                        self.obsidian_vault = vault
                        if self.firewall is not None:
                            self.firewall.obsidian_vault = vault
                        if self.consolidator is not None:
                            self.consolidator.obsidian_vault = vault
                        if self.memory_store is not None and not self.quarantine_mode:
                            await vault.sync_vault_to_store(self.memory_store)
                except Exception as obs_err:
                    logger.warning("Obsidian onboarding sync skipped: %s", obs_err)
            elif not obs_enabled:
                self.obsidian_vault = None
                if self.firewall is not None:
                    self.firewall.obsidian_vault = None
                if self.consolidator is not None:
                    self.consolidator.obsidian_vault = None

        comp_id = str(payload.get("companion_id") or "").strip().lower()
        if comp_id:
            try:
                comp = self.set_active_companion(comp_id)
                self.cfg.companion.default_companion = comp.id
                self.cfg.companion.active_companion = comp.id
            except Exception:
                pass

        if hasattr(self.gateway, "reload_cloud_provider"):
            self.gateway.reload_cloud_provider(self.cfg)
        self.cfg.onboarding_completed = True
        self._save_config()
        return self.get_onboarding_state()

    def set_quarantine_mode(self, enabled: bool, reason: str = "") -> None:
        """Enable or disable Core Quarantine Mode (blocks memory retrieval and pauses autoDream)."""
        if not enabled:
            if self._restoring:
                raise RuntimeError("Cannot exit Quarantine Mode while backup restore is in progress.")
            if self.memory_store is None or self.tombstone_ledger is None:
                raise RuntimeError("Cannot exit Quarantine Mode: memory_store or tombstone_ledger is not initialized.")
            if self.audit_ledger is not None:
                verif = self.audit_ledger.verify_integrity()
                if not verif.is_valid or getattr(self.audit_ledger, "is_locked", False):
                    raise RuntimeError(f"Cannot exit Quarantine Mode: audit ledger integrity invalid ({verif.violation_reason}).")
            self.tombstone_ledger.verify_integrity()
            with self.memory_store._lock:
                if self.memory_store._conn is None:
                    raise RuntimeError("Cannot exit Quarantine Mode: SQLite connection is closed.")
                chk = self.memory_store._conn.execute("PRAGMA integrity_check;").fetchone()
                if not chk or str(chk[0]).lower() != "ok":
                    raise RuntimeError(f"Cannot exit Quarantine Mode: SQLite integrity_check failed ({chk}).")
            if hasattr(self.memory_store, "_sync_reconcile_tombstones"):
                self.memory_store._sync_reconcile_tombstones()
            if self.audit_ledger is not None:
                self.audit_ledger.append_event(
                    session_id="system",
                    turn_id="quarantine",
                    tool_name="quarantine_control",
                    arguments={"action": "exit_quarantine"},
                    tier="TIER_3_HIGH_IMPACT",
                    decision="ALLOW",
                    action_type="QUARANTINE_EXIT",
                )
            self.quarantine_reason = ""
        else:
            self.quarantine_reason = reason or "manual_quarantine"
        self.quarantine_mode = bool(enabled)
        if self.firewall is not None:
            try:
                self.firewall.quarantine_mode = self.quarantine_mode
            except Exception:
                pass
        if self._event_sink is not None:
            try:
                self._event_sink(
                    "quarantine",
                    {
                        "quarantine_mode": self.quarantine_mode,
                        "quarantine_reason": self.quarantine_reason,
                    },
                )
            except Exception:
                pass

    @property
    def is_running(self) -> bool:
        """Returns True if the daemon service is currently running."""
        return self._running

    async def start(self) -> None:
        """Starts the core service daemon, acquiring mutex and validating audit integrity."""
        if self._running:
            return

        # 0. Ensure Per-Monitor V2 DPI awareness for headless UIA / Windows coordinate fidelity
        if sys.platform == "win32":
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                configure_user32(user32)
                # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4 (void*)
                if hasattr(user32, "SetProcessDpiAwarenessContext"):
                    user32.SetProcessDpiAwarenessContext(wintypes.HANDLE(-4))
                else:
                    shcore = ctypes.WinDLL("shcore", use_last_error=True)
                    configure_shcore(shcore)
                    shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass

        # 1. Enforce single-instance mutex
        if self.enforce_mutex:
            hMutex, is_primary = acquire_instance_mutex(self.user_sid)
            if not is_primary:
                msg = f"Another CaelusCoreService instance is already running for user {self.user_sid}."
                logger.error(msg)
                raise SingleInstanceError(msg)
            self._mutex_handle = hMutex

        # 2. DPAPI Audit Ledger fail-closed verification
        try:
            verif = self.audit_ledger.verify_integrity()
            if not verif.is_valid:
                raise AuditIntegrityError(
                    f"Audit ledger corrupted on startup (tail tampering or sequence gap): {verif.violation_reason}"
                )
        except Exception as e:
            logger.error("Audit ledger failed verification on service startup: %s", e)
            if self._mutex_handle:
                release_instance_mutex(self._mutex_handle)
                self._mutex_handle = None
            raise

        # 3. Initialize M3 Tombstone Ledger, HKCU Sync-Root & Memory Subsystems
        self.tombstone_ledger: Optional[Any] = None
        try:
            from caelus.memory.tombstones import DeletionTombstoneLedger, TombstoneIntegrityError

            tomb_path = self.cfg.data_dir / "security" / "memory_deletions.db"
            self.tombstone_ledger = DeletionTombstoneLedger(tomb_path)
            try:
                self.tombstone_ledger.verify_integrity()
            except TombstoneIntegrityError as tomb_err:
                logger.critical("Tombstone ledger integrity failure — entering Quarantine Mode: %s", tomb_err)
                self.quarantine_mode = True
                self.quarantine_reason = f"TombstoneIntegrityError: {tomb_err}"

            if self.safe_mode:
                self.quarantine_mode = True
                self.quarantine_reason = self.quarantine_reason or "Safe mode recovery active"
            else:
                if getattr(self.cfg, "memory", None) and self.memory_store is None:
                    self.memory_store = SQLiteMemoryStore(self.cfg.memory, tombstone_ledger=self.tombstone_ledger)
                elif self.memory_store is not None and getattr(self.memory_store, "tombstone_ledger", None) is None:
                    self.memory_store.tombstone_ledger = self.tombstone_ledger

                if getattr(self.cfg, "memory", None):
                    self.embedding_engine = EmbeddingEngine(self.cfg.memory, defer_init=True)
                    if self.memory_store:
                        self.retriever = HybridRetriever(
                            store=self.memory_store,
                            embedding_engine=self.embedding_engine,
                            config=self.cfg.memory,
                        )
                        self.compactor = ContextCompactor(
                            store=self.memory_store,
                            config=self.cfg.memory,
                        )
        except Exception as mem_err:
            logger.warning("Memory subsystem initialization failed (quarantine enabled): %s", mem_err)
            self.quarantine_mode = True
            self.quarantine_reason = f"MemoryInitError: {mem_err}"

        # 3b. Prepare Obsidian Vault & VaultAuditor (heavy initial sync runs asynchronously after pipe bind)
        try:
            obs_cfg = getattr(self.cfg, "obsidian", None)
            if obs_cfg is not None and obs_cfg.enabled and obs_cfg.resolved_vault_path is not None:
                from caelus.memory.obsidian import ObsidianVault
                from caelus.memory.obsidian_watcher import ObsidianSyncCoordinator
                from caelus.memory.vault_auditor import VaultAuditor
                vault = ObsidianVault(obs_cfg.resolved_vault_path, config=obs_cfg)
                if vault.is_available():
                    self.obsidian_vault = vault
                    self.vault_auditor = VaultAuditor(vault=vault, store=self.memory_store)
                    if self.memory_store is not None and not self.quarantine_mode:
                        self.obsidian_sync = ObsidianSyncCoordinator(
                            vault=vault,
                            store=self.memory_store,
                            sync_mode=getattr(obs_cfg, "sync_mode", "auto_watch"),
                            debounce_ms=int(getattr(obs_cfg, "debounce_ms", 500)),
                            is_busy_fn=lambda: (
                                self._active_turns > 0
                                or (self.resource_governor is not None and self.resource_governor.should_throttle_background())
                            ),
                            is_quarantined_fn=lambda: self.quarantine_mode,
                        )
        except Exception as obs_err:
            logger.warning("Obsidian vault initialization failed: %s", obs_err)

        if self.memory_store is not None and not self.quarantine_mode:
            from caelus.memory.graph_rag import GraphRAGEngine
            self.graph_rag = GraphRAGEngine(store=self.memory_store, retriever=self.retriever)

        # 4. Wire Firewall with memory & Obsidian references
        try:
            if self.firewall:
                if getattr(self.firewall, "memory_store", None) is None and self.memory_store:
                    self.firewall.memory_store = self.memory_store
                if getattr(self.firewall, "retriever", None) is None and self.retriever:
                    self.firewall.retriever = self.retriever
                if getattr(self.firewall, "audit_ledger", None) is None and self.audit_ledger:
                    self.firewall.audit_ledger = self.audit_ledger
                if getattr(self.firewall, "obsidian_vault", None) is None and self.obsidian_vault:
                    self.firewall.obsidian_vault = self.obsidian_vault
                if hasattr(self.firewall, "on_guide_annotation"):
                    self.firewall.on_guide_annotation = lambda preview: self._emit_event(
                        "overlay_guide",
                        dict(preview) if isinstance(preview, dict) else {"preview": str(preview)},
                    )
                if hasattr(self.firewall, "set_swarm_handler"):
                    self.firewall.set_swarm_handler(self.run_companion_swarm)
        except Exception:
            pass

        # 5. Initialize cognitive orchestrator with SelfCritiqueGate
        from caelus.agent.critique import SelfCritiqueGate
        self.critique_gate = SelfCritiqueGate(
            workspace_root=self.cfg.workspace_root,
            gateway=self.gateway,
        )
        self.orchestrator = AgentOrchestrator(
            gateway=self.gateway,
            firewall=self.firewall,
            compactor=self.compactor,
            critique_gate=self.critique_gate,
        )

        if self.firewall:
            try:
                self.firewall.quarantine_check = lambda: self.quarantine_mode
                self.firewall.quarantine_mode = self.quarantine_mode
            except Exception:
                pass

        # 6. Start in-daemon autoDream consolidator & TaskStorage on the persistent asyncio loop
        try:
            from caelus.tasks.storage import TaskStorage
            tasks_db_path = Path(self.cfg.data_dir) / "tasks.db"
            self.task_storage = TaskStorage(db_path=tasks_db_path)
            if not self.safe_mode:
                self.recovered_plans = await asyncio.to_thread(self.task_storage.recover_interrupted_plans)
                if self.recovered_plans:
                    logger.info(
                        "Recovered %d interrupted task plan(s) on daemon startup: %s",
                        len(self.recovered_plans),
                        [p.id for p in self.recovered_plans],
                    )
                    self._emit_event(
                        "task_event",
                        {
                            "event": "plans_recovered",
                            "count": len(self.recovered_plans),
                            "plan_ids": [p.id for p in self.recovered_plans],
                        },
                    )
        except Exception as exc:
            logger.warning("TaskStorage initialization failed: %s", exc)
            self.task_storage = None

        from caelus.memory.core_scratchpad import CoreScratchpad
        from caelus.memory.skill_markdown import SkillMarkdownRegistry
        self.core_scratchpad = CoreScratchpad(self.cfg.data_dir)
        self.core_scratchpad.ensure_dir()
        self.skill_markdown_registry = SkillMarkdownRegistry(self.cfg.data_dir / "skills")
        self.skill_markdown_registry.ensure_dir()

        if self.memory_store is not None:
            from caelus.memory.extractor import MemoryExtractor
            from caelus.memory.learnings import LearningsLedger
            from caelus.memory.procedural import ProceduralSkillStore
            self.procedural_store = ProceduralSkillStore(self.memory_store)
            self.learnings_ledger = LearningsLedger(self.memory_store, data_dir=self.cfg.data_dir)
            self.memory_extractor = MemoryExtractor(
                store=self.memory_store,
                embedding_engine=self.embedding_engine,
                gateway=self.gateway,
                use_llm_extraction=False,
            )
            self.consolidator = AutoDreamConsolidator(
                store=self.memory_store,
                audit_ledger=self.audit_ledger,
                embedding_engine=self.embedding_engine,
                gateway=self.gateway,
                is_busy_fn=lambda: (
                    self._active_turns > 0
                    or (self.resource_governor is not None and self.resource_governor.should_throttle_background())
                ),
                is_quarantined_fn=lambda: self.quarantine_mode,
                obsidian_vault=self.obsidian_vault,
            )
            self.consolidator.start()

        from caelus.agent.supervisor import SubagentSupervisor
        self.subagent_supervisor = SubagentSupervisor(
            gateway=self.gateway,
            firewall=self.firewall,
            storage=self.task_storage,
            compactor=self.compactor,
            user_name=getattr(self.cfg, "user_name", "") or "",
        )

        msg_cfg = getattr(self.cfg, "messaging", None)
        if msg_cfg is not None and getattr(msg_cfg, "telegram_enabled", False) and not self.safe_mode:
            from caelus.core.messaging_bridge import TelegramBridge
            self.telegram_bridge = TelegramBridge(self, msg_cfg)
            self.telegram_bridge.start()
            self._ensure_telegram_approval_handler()

        # 7. Wire MCP Host Manager & auto-connect enabled servers in Profile A
        if self.firewall is not None and not self.safe_mode:
            try:
                self.mcp_host = self.firewall.executor.get_mcp_host()
                for srv_cfg in getattr(self.cfg, "mcp_servers", []) or []:
                    if getattr(srv_cfg, "enabled", True):
                        try:
                            await self.mcp_host.connect_server(srv_cfg)
                            await self.event_bus.publish(
                                "mcp.server_connected",
                                {"name": srv_cfg.name},
                                source="core",
                            )
                        except Exception as mcp_err:
                            logger.warning("Failed to connect MCP server '%s': %s", srv_cfg.name, mcp_err)
            except Exception as exc:
                logger.debug("MCP host initialization skipped: %s", exc)

        # 8. Start ProactiveEngine if TaskStorage is ready
        pro_cfg = getattr(self.cfg, "proactive", None)
        if self.task_storage is not None and not self.safe_mode and (pro_cfg is None or pro_cfg.enabled):
            from caelus.core.proactive import ProactiveEngine
            max_ram = float(getattr(pro_cfg, "max_ram_percent", 85.0)) if pro_cfg is not None else 85.0
            tick_s = float(getattr(pro_cfg, "tick_interval_s", 30.0)) if pro_cfg is not None else 30.0

            def _should_throttle() -> bool:
                if self.resource_governor is not None and self.resource_governor.should_throttle_background():
                    return True
                try:
                    snap = self.resource_governor.get_snapshot() if self.resource_governor is not None else None
                    if snap is not None and getattr(snap, "ram_percent", 0.0) > max_ram:
                        return True
                except Exception:
                    pass
                return False

            self.proactive_engine = ProactiveEngine(
                event_bus=self.event_bus,
                task_storage=self.task_storage,
                approval_manager=getattr(self.firewall, "approval_manager", None) if self.firewall else None,
                ipc_push_fn=lambda et, d: self._emit_event(et, d),
                is_busy_fn=lambda: self._active_turns > 0,
                is_quarantined_fn=lambda: self.quarantine_mode,
                should_throttle_fn=_should_throttle,
                tick_interval_s=tick_s,
            )
            self.proactive_engine.start()

        self._running = True
        if self._started_at is None:
            from datetime import datetime, timezone
            self._started_at = datetime.now(timezone.utc).isoformat()
        self._warmup_errors.clear()
        self._warmup_done = asyncio.Event()
        if not self.quarantine_mode:
            self._warmup_task = asyncio.create_task(self._run_background_warmup())
        else:
            self._warmup_state = {"embeddings": "disabled", "obsidian": "disabled"}
            self._warmup_done.set()
        logger.info("CaelusCoreService started successfully (User SID: %s)", self.user_sid)

    async def wait_for_warmup(self, timeout: Optional[float] = 15.0) -> Dict[str, str]:
        """Waits for background embedding, Obsidian, and model warmup to complete."""
        t_start = time.monotonic()
        evt = self._warmup_done
        if evt is not None and not evt.is_set():
            if timeout is None:
                await evt.wait()
            else:
                await asyncio.wait_for(evt.wait(), timeout=timeout)
        mw_task = getattr(self, "_model_warmup_task", None)
        if mw_task is not None and not mw_task.done():
            if timeout is None:
                await mw_task
            else:
                remaining = max(0.1, float(timeout) - (time.monotonic() - t_start))
                await asyncio.wait_for(mw_task, timeout=remaining)
        return dict(self._warmup_state)

    async def _run_background_warmup(self) -> None:
        """Warms up model discovery, tombstone reconciliation, EmbeddingEngine, and Obsidian sync after IPC bind."""
        async def _bg_model_warmup() -> bool:
            if hasattr(self.gateway, "refresh_installed_model"):
                try:
                    await self.gateway.refresh_installed_model()
                except Exception as gm_exc:
                    logger.debug("Background Ollama model discovery skipped: %s", gm_exc)
            if self.gateway is not None:
                ol = getattr(self.gateway, "ollama", None)
                ok = False
                if ol is not None and hasattr(ol, "warmup_model"):
                    ok = bool(await ol.warmup_model())
                gov = getattr(self.gateway, "resource_governor", None)
                ol_url = getattr(ol, "base_url", None) if ol is not None else None
                if gov is not None and hasattr(gov, "aget_snapshot") and ol_url:
                    try:
                        await gov.aget_snapshot(ollama_url=ol_url)
                    except Exception:
                        pass
                return ok
            return False

        try:
            self._model_warmup_task = asyncio.create_task(_bg_model_warmup())

            if self.memory_store is not None and not self.quarantine_mode:
                if hasattr(self.memory_store, "reconcile_tombstones"):
                    self._warmup_state["tombstones"] = "reconciling"
                    try:
                        await self.memory_store.reconcile_tombstones()
                        self._warmup_state["tombstones"] = "ready"
                    except Exception as ts_exc:
                        logger.warning("Background tombstone reconciliation failed: %s", ts_exc, exc_info=True)
                        self._warmup_errors["tombstones"] = str(ts_exc)
                        self._warmup_state["tombstones"] = "degraded"

            if self.embedding_engine is not None and getattr(self.cfg.memory, "embedding_enabled", False):
                self._warmup_state["embeddings"] = "warming"
                try:
                    ok = await self.embedding_engine.warmup()
                    self._warmup_state["embeddings"] = "ready" if ok else "fallback_fts5"
                except Exception as emb_exc:
                    logger.warning("Embedding warmup failed: %s", emb_exc, exc_info=True)
                    self._warmup_errors["embeddings"] = str(emb_exc)
                    self._warmup_state["embeddings"] = "fallback_fts5"
            else:
                self._warmup_state["embeddings"] = "disabled"

            if self.obsidian_vault is not None and self.memory_store is not None and not self.quarantine_mode:
                self._warmup_state["obsidian"] = "warming"
                try:
                    await self.obsidian_vault.sync_vault_to_store(self.memory_store)
                    if self.obsidian_sync is not None and self._running:
                        self.obsidian_sync.start()
                    self._warmup_state["obsidian"] = "ready"
                except Exception as obs_exc:
                    logger.warning("Obsidian warmup failed: %s", obs_exc, exc_info=True)
                    self._warmup_errors["obsidian"] = str(obs_exc)
                    self._warmup_state["obsidian"] = "degraded"
            else:
                self._warmup_state["obsidian"] = "disabled"

            if self.memory_store is not None and not self.quarantine_mode:
                try:
                    comp = self.get_active_companion()
                    if comp is not None:
                        await comp.load_learned_traits(self.memory_store)
                except Exception:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Background warmup warning: %s", exc, exc_info=True)
            self._warmup_errors["warmup"] = str(exc)
            if self._warmup_state.get("embeddings") == "warming":
                self._warmup_state["embeddings"] = "fallback_fts5"
            if self._warmup_state.get("obsidian") == "warming":
                self._warmup_state["obsidian"] = "degraded"
        finally:
            if self._warmup_done is not None:
                self._warmup_done.set()

    async def stop(self) -> None:
        """Gracefully shuts down memory stores, audit ledgers, and releases mutex."""
        if not self._running:
            return

        self._running = False
        if self._warmup_task is not None and not self._warmup_task.done():
            try:
                cur_loop = asyncio.get_running_loop()
                task_loop = self._warmup_task.get_loop()
                if task_loop is cur_loop:
                    self._warmup_task.cancel()
                    try:
                        await self._warmup_task
                    except asyncio.CancelledError:
                        pass
                elif not task_loop.is_closed():
                    task_loop.call_soon_threadsafe(self._warmup_task.cancel)
            except Exception:
                pass
        self._warmup_task = None
        for task_obj in (
            getattr(self, "_model_warmup_task", None),
            getattr(self, "_ptt_task", None),
            *list(getattr(self, "_active_plan_tasks", {}).values()),
        ):
            if task_obj is None or task_obj.done():
                continue
            try:
                cur_loop = asyncio.get_running_loop()
                task_loop = task_obj.get_loop()
                if task_loop is cur_loop:
                    task_obj.cancel()
                    try:
                        await task_obj
                    except (asyncio.CancelledError, Exception):
                        pass
                elif not task_loop.is_closed():
                    task_loop.call_soon_threadsafe(task_obj.cancel)
            except Exception:
                pass
        self._model_warmup_task = None
        self._ptt_task = None
        self._ptt_session_id = None
        if hasattr(self, "_active_plan_tasks"):
            self._active_plan_tasks.clear()
        await self._cancel_bg_extract_tasks()
        self.reload_session_snapshot(None)

        if self.obsidian_sync is not None:
            try:
                await self.obsidian_sync.stop()
            except Exception as exc:
                logger.debug("ObsidianSyncCoordinator stop error: %s", exc)

        if self.consolidator is not None:
            try:
                await self.consolidator.stop()
            except Exception as exc:
                logger.debug("autoDream stop error: %s", exc)

        if self.telegram_bridge is not None:
            try:
                await self.telegram_bridge.stop()
            except Exception as exc:
                logger.debug("TelegramBridge stop error: %s", exc)
            self.telegram_bridge = None

        if self.proactive_engine is not None:
            try:
                await self.proactive_engine.stop()
            except Exception as exc:
                logger.debug("ProactiveEngine stop error: %s", exc)

        if self.mcp_host is not None:
            try:
                await self.mcp_host.close()
            except Exception as exc:
                logger.debug("McpHostManager close error: %s", exc)

        if getattr(self, "firewall", None) is not None:
            bm = getattr(getattr(self.firewall, "executor", None), "_browser_manager", None)
            if bm is not None:
                try:
                    await bm.close()
                except Exception as exc:
                    logger.debug("BrowserSessionManager close error: %s", exc)

        if self.task_storage is not None:
            try:
                await asyncio.to_thread(self.task_storage.close)
            except Exception as exc:
                logger.debug("TaskStorage close error: %s", exc)
            self.task_storage = None

        if self.cost_ledger is not None:
            try:
                await asyncio.to_thread(self.cost_ledger.close)
            except Exception as exc:
                logger.debug("CostLedger close error: %s", exc)

        if self.memory_store:
            try:
                await asyncio.to_thread(self.memory_store.close)
            except Exception as e:
                logger.debug("Memory store close error: %s", e)

        if getattr(self, "tombstone_ledger", None) is not None:
            try:
                self.tombstone_ledger.close()
            except Exception as exc:
                logger.debug("Tombstone ledger close error: %s", exc)

        with self._get_v2_lock():
            amb_store = self._ambient_store
            self._ambient_store = None
        if amb_store is not None:
            try:
                await asyncio.to_thread(amb_store.close)
            except Exception as exc:
                logger.debug("AmbientTimelineStore close error: %s", exc)

        if self.audit_ledger:
            try:
                self.audit_ledger.close()
            except Exception as e:
                logger.debug("Audit ledger close error: %s", e)

        if self._mutex_handle:
            release_instance_mutex(self._mutex_handle)
            self._mutex_handle = None

        logger.info("CaelusCoreService stopped cleanly.")

    def _get_session_lock(self, session_id: str) -> asyncio.Lock:
        lock = self._session_locks.get(session_id)
        if lock is None:
            lock = asyncio.Lock()
            self._session_locks[session_id] = lock
        return lock

    def reload_session_snapshot(self, session_id: Optional[str] = None) -> None:
        """Invalidates cached system prompt snapshot(s) so the next turn rebuilds from live state."""
        if session_id is None:
            self._session_system_snapshots.clear()
            self._session_snapshot_meta.clear()
        else:
            self._session_system_snapshots.pop(session_id, None)
            self._session_snapshot_meta.pop(session_id, None)

    async def _cancel_bg_extract_tasks(self, session_id: Optional[str] = None) -> None:
        """Cancels tracked post-turn extraction tasks (all or for one session)."""
        targets = [
            task for task, sid in list(self._bg_extract_tasks.items())
            if session_id is None or sid == session_id
        ]
        try:
            cur_loop = asyncio.get_running_loop()
        except RuntimeError:
            cur_loop = None
        for task in targets:
            self._bg_extract_tasks.pop(task, None)
            if task.done():
                continue
            task_loop = task.get_loop()
            if cur_loop is not None and task_loop is cur_loop:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass
            elif not task_loop.is_closed():
                task_loop.call_soon_threadsafe(task.cancel)

    def _schedule_post_turn_extraction(
        self,
        session_id: str,
        query: str,
        assistant_text: str,
    ) -> Optional[asyncio.Task[None]]:
        """Schedules bounded background post-turn extraction outside the session lock."""
        if self.memory_extractor is None or not query:
            return None
        if len(self._bg_extract_tasks) >= _MAX_BG_EXTRACT_TASKS:
            logger.debug(
                "Post-turn extraction skipped: background task cap (%d) reached.",
                _MAX_BG_EXTRACT_TASKS,
            )
            return None

        async def _run() -> None:
            try:
                if self.memory_extractor is None or self.quarantine_mode:
                    return
                extracted = await self.memory_extractor.extract_and_store(
                    user_text=query,
                    assistant_text=assistant_text,
                    session_id=session_id,
                )
                if extracted and self.graph_rag is not None:
                    for rec in extracted:
                        await self.graph_rag.index_text_entities(rec.content, provenance_id=rec.id)
            except asyncio.CancelledError:
                raise
            except Exception as ext_err:
                logger.debug("Post-turn semantic extraction skipped: %s", ext_err)

        try:
            task = asyncio.get_running_loop().create_task(_run())
        except RuntimeError:
            return None
        self._bg_extract_tasks[task] = session_id
        task.add_done_callback(lambda t: self._bg_extract_tasks.pop(t, None))
        return task

    async def clear_session(self, session_id: str = "default") -> None:
        """Clear in-memory history, SQLite session state, and per-session retrieval dedup."""
        if self._restoring:
            raise RuntimeError("Service is restoring backup; session operations temporarily paused.")
        await self._cancel_bg_extract_tasks(session_id)
        async with self._get_session_lock(session_id):
            self._session_histories.pop(session_id, None)
            self.reload_session_snapshot(session_id)
            if self.retriever is not None and hasattr(self.retriever, "reset_session_dedup"):
                self.retriever.reset_session_dedup(session_id)
            from caelus.memory.core_scratchpad import CoreScratchpad
            from caelus.memory.skill_markdown import SkillMarkdownRegistry
            self.core_scratchpad = CoreScratchpad(self.cfg.data_dir)
            self.core_scratchpad.ensure_dir()
            self.skill_markdown_registry = SkillMarkdownRegistry(self.cfg.data_dir / "skills")
            self.skill_markdown_registry.ensure_dir()

            if self.memory_store is not None:
                await self.memory_store.clear_session(session_id)

    def get_current_turn_session_id(self) -> Optional[str]:
        """Returns the session_id of the currently executing turn in this async context, if any."""
        return _ACTIVE_TURN_SESSION_ID.get()

    async def _core_approval_handler(self, request: Any) -> Any:
        """Fallback approval handler for non-IPC turns (e.g. headless TelegramBridge)."""
        from caelus.security.approval_manager import ApprovalResponse

        req_sid = getattr(request, "session_id", None) or _ACTIVE_TURN_SESSION_ID.get() or ""
        if isinstance(req_sid, str) and req_sid.startswith("telegram:") and self.telegram_bridge is not None:
            if not getattr(request, "session_id", None):
                try:
                    setattr(request, "session_id", req_sid)
                except Exception:
                    pass
            return await self.telegram_bridge.request_approval(request)
        return ApprovalResponse(
            request_id=getattr(request, "request_id", ""),
            approved=False,
            double_confirmed=False,
            reason="No interactive approval handler available for this session.",
        )

    def _ensure_telegram_approval_handler(self) -> None:
        """Registers _core_approval_handler on ApprovalManager when no IPC handler is attached."""
        if self.firewall is None:
            return
        am = getattr(self.firewall, "approval_manager", None)
        if am is not None and getattr(am, "handler", None) is None:
            am.register_handler(self._core_approval_handler)

    async def dispatch_turn(
        self,
        prompt: str,
        session_id: str = "default",
        routing_policy: Optional[RoutingPolicy] = None,
        allow_cloud_fallback: bool = False,
        companion_id: Optional[str] = None,
        ephemeral: bool = False,
        model: Optional[str] = None,
        fallback_model: Optional[str] = None,
        cloud_provider: Optional[str] = None,
        role_id: Optional[str] = None,
        image_data_url: Optional[str] = None,
        chat_mode: Optional[str] = None,
        workspace_root: Optional[str] = None,
    ) -> AsyncIterator[TurnEvent]:
        """Dispatches a user turn through the cognitive orchestrator, streaming TurnEvents."""
        if not self._running:
            raise RuntimeError("CaelusCoreService is not running. Call start() before dispatching turns.")
        if self._restoring:
            raise RuntimeError("Service is restoring an encrypted backup; please retry in a moment.")

        self._active_turns += 1
        try:
            async for _ev in self._dispatch_turn_inner(
                prompt=prompt,
                session_id=session_id,
                routing_policy=routing_policy,
                allow_cloud_fallback=allow_cloud_fallback,
                companion_id=companion_id,
                ephemeral=ephemeral,
                model=model,
                fallback_model=fallback_model,
                cloud_provider=cloud_provider,
                role_id=role_id,
                image_data_url=image_data_url,
                chat_mode=chat_mode,
                workspace_root=workspace_root,
            ):
                yield _ev
        finally:
            self._active_turns = max(0, self._active_turns - 1)

    def _compose_turn_system_prompt(
        self,
        companion: Any,
        role_policy: Any,
        query: str = "",
        include_tools: bool = True,
        chat_mode: Optional[str] = None,
    ) -> str:
        from caelus.companions.roles import compose_system_prompt

        user_name = (getattr(self.cfg, "user_name", "") or "").strip()
        parts = [
            compose_system_prompt(companion, role_policy, user_name=user_name),
            (
                f"Active companion identity: {companion.name}. "
                f"If asked your name or identity, always answer as {companion.name}, "
                "even if earlier messages or retrieved history mention another companion."
            ),
        ]
        if chat_mode == "chat":
            parts.append(
                "Mode: General Conversation Chat. Read-only web_search IS available to look up current information online, "
                "along with read-only memory, Obsidian search/knowledge graph, web fetch (http_fetch), and system metrics tools. "
                "Local project filesystem, shell coding, vault note writing, browser/UI automation, and tool discovery tools are disabled in this mode. "
                "If the user asks to inspect, create, or edit project files, write Obsidian vault notes, or drive a browser, "
                "tell them to start a Project Chat and select a folder (or use the Knowledge page)."
            )
        elif chat_mode == "project":
            parts.append(
                f"Mode: Project Workspace ({self.cfg.workspace_root}). "
                "You may use authorized file and coding tools inside this selected project folder. "
                "When the user asks for a swarm or parallel agents, call run_swarm to run parallel workers that have workspace file and web_search tools."
            )
        if include_tools:
            parts.append(
                "If the target of an action is not named, ask one clarifying question before using any tool."
            )
        if not self.quarantine_mode:
            if self.core_scratchpad is not None:
                try:
                    env = self.core_scratchpad.build_system_envelope()
                    if env:
                        parts.append(env)
                except Exception as exc:
                    logger.debug("CoreScratchpad injection skipped: %s", exc)
            if (
                include_tools
                and self.skill_markdown_registry is not None
                and bool(getattr(self.cfg, "enable_tools_in_chat", True))
            ):
                try:
                    index_block = self.skill_markdown_registry.build_index_prompt()
                    if index_block:
                        parts.append(index_block)
                except Exception as exc:
                    logger.debug("SkillMarkdownRegistry injection skipped: %s", exc)
        return "\n\n".join(parts)

    @staticmethod
    def _is_trivial_greeting(query: str) -> bool:
        """Return True only when the whole message is strict small talk (greeting, thanks, sum, or identity)."""
        from caelus.security.firewall import is_strict_small_talk

        return is_strict_small_talk(query)

    async def _dispatch_turn_inner(
        self,
        prompt: str,
        session_id: str = "default",
        routing_policy: Optional[RoutingPolicy] = None,
        allow_cloud_fallback: bool = False,
        companion_id: Optional[str] = None,
        ephemeral: bool = False,
        model: Optional[str] = None,
        fallback_model: Optional[str] = None,
        cloud_provider: Optional[str] = None,
        role_id: Optional[str] = None,
        image_data_url: Optional[str] = None,
        chat_mode: Optional[str] = None,
        workspace_root: Optional[str] = None,
    ) -> AsyncIterator[TurnEvent]:
        sid_tok = _ACTIVE_TURN_SESSION_ID.set(session_id)
        try:
            async for _inner_ev in self._dispatch_turn_body(
                prompt=prompt,
                session_id=session_id,
                routing_policy=routing_policy,
                allow_cloud_fallback=allow_cloud_fallback,
                companion_id=companion_id,
                ephemeral=ephemeral,
                model=model,
                fallback_model=fallback_model,
                cloud_provider=cloud_provider,
                role_id=role_id,
                image_data_url=image_data_url,
                chat_mode=chat_mode,
                workspace_root=workspace_root,
            ):
                yield _inner_ev
        finally:
            try:
                _ACTIVE_TURN_SESSION_ID.reset(sid_tok)
            except ValueError:
                pass

    async def _dispatch_turn_body(
        self,
        prompt: str,
        session_id: str = "default",
        routing_policy: Optional[RoutingPolicy] = None,
        allow_cloud_fallback: bool = False,
        companion_id: Optional[str] = None,
        ephemeral: bool = False,
        model: Optional[str] = None,
        fallback_model: Optional[str] = None,
        cloud_provider: Optional[str] = None,
        role_id: Optional[str] = None,
        image_data_url: Optional[str] = None,
        chat_mode: Optional[str] = None,
        workspace_root: Optional[str] = None,
    ) -> AsyncIterator[TurnEvent]:
        raw_chat_mode = (chat_mode or "").strip().lower() or None
        norm_chat_mode = raw_chat_mode if raw_chat_mode in ("chat", "project") else None
        if workspace_root and str(workspace_root).strip() and norm_chat_mode != "chat":
            target_ws = Path(workspace_root).expanduser().resolve()
            current_ws = Path(self.cfg.workspace_root).resolve()
            if target_ws != current_ws:
                self.set_workspace_root(str(target_ws))

        if not ephemeral and companion_id:
            self.set_active_companion(companion_id)
        companion = self.get_active_companion(companion_id)
        if not ephemeral and role_id:
            self.set_active_role(role_id, session_id=session_id)
        elif session_id not in self._session_roles and self.memory_store is not None and not self.quarantine_mode:
            try:
                saved_role = await self.memory_store.get_session_role(session_id)
                if saved_role:
                    self._session_roles[session_id] = saved_role
            except Exception:
                pass
        role_policy = self.get_active_role(session_id=session_id, role_id=role_id)
        if self.firewall is not None and hasattr(self.firewall, "set_session_role"):
            target_fw_sid = f"{session_id}:btw" if ephemeral else session_id
            self.firewall.set_session_role(target_fw_sid, role_policy.id.value)

        t_traits0 = time.perf_counter()
        if self.quarantine_mode:
            companion.learned_traits = []
        elif self.memory_store is not None:
            await companion.load_learned_traits(self.memory_store)
        learned_traits_ms = round((time.perf_counter() - t_traits0) * 1000.0, 2)

        if routing_policy is not None:
            turn_policy = routing_policy
        elif allow_cloud_fallback:
            turn_policy = RoutingPolicy.AUTO_FALLBACK
        else:
            turn_policy = getattr(self.gateway, "policy", RoutingPolicy.LOCAL_ONLY)

        comp_cfg = getattr(self.cfg, "companion", None)
        role_model_map = getattr(comp_cfg, "role_models", {}) if comp_cfg is not None else {}
        role_model_override = role_model_map.get(role_policy.id.value) if isinstance(role_model_map, dict) else None
        effective_local_model = model or (role_model_override if turn_policy != RoutingPolicy.CLOUD_ONLY else None)
        effective_fallback_model = fallback_model or (role_model_override if turn_policy == RoutingPolicy.CLOUD_ONLY else None)

        turn_gateway = _ScopedGatewayProxy(
            self.gateway,
            turn_policy,
            allow_cloud_vision=bool(getattr(self.cfg, "allow_cloud_vision", False)),
            local_model_override=effective_local_model,
            fallback_model_override=effective_fallback_model,
            cloud_provider_override=cloud_provider,
            allow_cloud_vault=bool(getattr(self.cfg, "allow_cloud_vault", False)),
        )
        try:
            from caelus.tools.uia import reset_abort_event
            reset_abort_event(self.user_sid)
        except Exception:
            pass

        if ephemeral:
            # Non-blocking read-only snapshot of session history + zero SQLite/dedup writes
            if session_id in self._session_histories:
                history = [m.model_copy(deep=True) for m in self._session_histories[session_id]]
            elif self.memory_store:
                try:
                    history = list(await self.memory_store.load_session(session_id) or [])
                except Exception:
                    history = []
            else:
                history = []

            query = extract_user_query(prompt)
            is_small_talk = self._is_trivial_greeting(query)
            persona_prompt = self._compose_turn_system_prompt(
                companion,
                role_policy,
                query=query,
                include_tools=not is_small_talk,
                chat_mode=norm_chat_mode,
            )
            logger.info(
                "Turn companion: session=%s companion_id=%s name=%s voice=%s",
                session_id,
                companion.id,
                companion.name,
                companion.voice_id,
            )
            if history and history[0].role == Role.SYSTEM:
                history[0] = ChatMessage(role=Role.SYSTEM, content=persona_prompt)
            else:
                history.insert(0, ChatMessage(role=Role.SYSTEM, content=persona_prompt))

            augmented_prompt = prompt
            if not self.quarantine_mode and self.retriever and query and not is_small_talk:
                try:
                    try:
                        retrieved = await self.retriever.retrieve(query, session_id=None, dedup_session=False)
                    except TypeError:
                        retrieved = await self.retriever.retrieve(query)
                    if retrieved:
                        augmented_prompt = assemble_user_message_content(prompt, retrieved)
                        from caelus.agent.orchestrator import ProvenanceAttached
                        yield ProvenanceAttached(
                            citations=[
                                {
                                    "id": r.id,
                                    "category": r.category,
                                    "trust_tier": getattr(r, "trust_tier", "local_verified"),
                                    "source_url": getattr(r, "source_url", None),
                                }
                                for r in retrieved
                            ]
                        )
                except Exception as ret_err:
                    logger.warning("Ephemeral hybrid retrieval error: %s", ret_err)

            if (
                not self.quarantine_mode
                and not is_small_talk
                and self.skill_markdown_registry is not None
                and bool(getattr(self.cfg, "enable_tools_in_chat", True))
                and query
            ):
                try:
                    matched_block = self.skill_markdown_registry.build_matched_prompt(query, limit=1)
                    if matched_block:
                        augmented_prompt = f"{matched_block}\n\n{augmented_prompt}"
                except Exception as exc:
                    logger.debug("SkillMarkdownRegistry matched prompt skipped: %s", exc)

            history.append(
                ChatMessage(
                    role=Role.USER,
                    content=_build_user_message_content(augmented_prompt, image_data_url),
                )
            )
            eph_compactor = (
                ContextCompactor(store=None, config=self.compactor.config)
                if self.compactor is not None
                else None
            )
            inf_cfg = getattr(self.cfg, "inference", None)
            turn_orch = AgentOrchestrator(
                gateway=turn_gateway,
                firewall=self.firewall,
                compactor=eph_compactor,
                critique_gate=self.critique_gate,
                temperature=getattr(inf_cfg, "temperature", None) if inf_cfg else None,
                max_tokens=getattr(inf_cfg, "max_tokens", None) if inf_cfg else None,
            )
            tt_btw = self.telemetry.start_turn(
                interaction_type="text",
                metadata={"session_id": session_id, "ephemeral": True},
            )
            try:
                async for event in turn_orch.run_turn(history, session_id=f"{session_id}:btw", tools=[]):
                    if isinstance(event, TokenChunk):
                        tt_btw.record_first_token()
                        tt_btw.increment_tokens()
                    elif isinstance(event, TurnCompleted):
                        self._emit_turn_telemetry(tt_btw, event, session_id=session_id, ephemeral=True)
                    yield event
            except asyncio.CancelledError:
                logger.info("Ephemeral turn cancelled: session=%s", session_id)
                raise
            finally:
                with self.telemetry._lock:
                    self.telemetry._active_turns.pop(tt_btw.turn_id, None)
                if self.firewall is not None and hasattr(self.firewall, "authorizer"):
                    try:
                        self.firewall.authorizer.clear_session_scope(f"{session_id}:btw")
                    except Exception:
                        pass
            return

        pending_extract: Optional[Tuple[str, str, str]] = None
        async with self._get_session_lock(session_id):
            # Load or initialize session history
            t_sess0 = time.perf_counter()
            if session_id not in self._session_histories:
                history: List[ChatMessage] = []
                if self.memory_store and not self.quarantine_mode:
                    try:
                        loaded = await self.memory_store.load_session(session_id)
                        if loaded:
                            history = loaded
                    except Exception as e:
                        logger.debug("Failed loading session history: %s", e)
                self._session_histories[session_id] = history
            else:
                history = self._session_histories[session_id]
            session_db_init_ms = round((time.perf_counter() - t_sess0) * 1000.0, 2)

            # Use frozen per-session system prompt snapshot to preserve Ollama KV cache prefix
            t_sys0 = time.perf_counter()
            query = extract_user_query(prompt)
            is_small_talk = self._is_trivial_greeting(query)
            snap_key = (
                companion.id,
                role_policy.id.value,
                not is_small_talk,
                norm_chat_mode or "",
                str(self.cfg.workspace_root) if norm_chat_mode == "project" else "",
            )
            cached_prompt = self._session_system_snapshots.get(session_id)
            if cached_prompt is not None and self._session_snapshot_meta.get(session_id) == snap_key:
                persona_prompt = cached_prompt
            else:
                persona_prompt = self._compose_turn_system_prompt(
                    companion,
                    role_policy,
                    query=query,
                    include_tools=not is_small_talk,
                    chat_mode=norm_chat_mode,
                )
                if (
                    session_id not in self._session_system_snapshots
                    and len(self._session_system_snapshots) >= _MAX_SESSION_SNAPSHOTS
                ):
                    oldest = next(iter(self._session_system_snapshots))
                    self._session_system_snapshots.pop(oldest, None)
                    self._session_snapshot_meta.pop(oldest, None)
                self._session_system_snapshots[session_id] = persona_prompt
                self._session_snapshot_meta[session_id] = snap_key
            logger.info(
                "Turn companion: session=%s companion_id=%s name=%s voice=%s",
                session_id,
                companion.id,
                companion.name,
                companion.voice_id,
            )
            if history and history[0].role == Role.SYSTEM:
                if history[0].content != persona_prompt:
                    history[0] = ChatMessage(role=Role.SYSTEM, content=persona_prompt)
            else:
                history.insert(0, ChatMessage(role=Role.SYSTEM, content=persona_prompt))
            system_prompt_build_ms = round((time.perf_counter() - t_sys0) * 1000.0, 2)

            # Hybrid retrieval augmentation (blocked in Quarantine Mode)
            t_ret0 = time.perf_counter()

            # Deterministic fast-path for explicit "remember that X" across all roles/companions
            remember_fact = None if image_data_url else _extract_explicit_remember_statement(query)
            if remember_fact:
                if self.quarantine_mode:
                    confirmation = "Memory saving is disabled while Core Quarantine Mode is active."
                elif self.memory_store is None or self.memory_extractor is None:
                    confirmation = "Memory store is currently unavailable; I could not save that."
                else:
                    saved = await self.memory_extractor.extract_and_store(
                        user_text=query,
                        assistant_text="",
                        session_id=session_id,
                    )
                    if saved and self.graph_rag is not None:
                        for rec in saved:
                            await self.graph_rag.index_text_entities(rec.content, provenance_id=rec.id)
                    confirmation = f'Got it — I saved that to memory: "{remember_fact}".'
                    history.append(ChatMessage(role=Role.USER, content=query))
                    history.append(ChatMessage(role=Role.ASSISTANT, content=confirmation))
                    try:
                        await self.memory_store.save_session(session_id, history, role_id=role_policy.id.value)
                    except TypeError:
                        await self.memory_store.save_session(session_id, history)
                    except Exception as s_err:
                        logger.warning("Failed saving session history: %s", s_err)
                yield TokenChunk(text=confirmation)
                yield TurnCompleted(
                    final_text=confirmation,
                    tool_calls_executed=0,
                    turn_counter=1,
                    model="local_memory",
                )
                return

            instant_enabled = bool(
                getattr(getattr(self.cfg, "desktop_control", None), "instant_commands_enabled", True)
            )
            instant_cmd = (
                self._instant_matcher.match(query, cursor_fn=_get_cursor_position_or_center)
                if (
                    not image_data_url
                    and not self.quarantine_mode
                    and instant_enabled
                    and bool(getattr(self.cfg, "enable_tools_in_chat", True))
                    and self.firewall is not None
                )
                else None
            )
            if instant_cmd is not None:
                tool_name, tool_args, friendly_label = instant_cmd
                tool_count = 0
                try:
                    inst_res = await self.firewall.execute_tool(
                        tool_name,
                        dict(tool_args),
                        session_id=session_id,
                        turn_id="instant",
                        role_id=role_policy.id.value,
                    )
                    self._instant_matcher.record_last(instant_cmd)
                    tool_count = 1
                    reply_text = f"{friendly_label}."
                    if isinstance(inst_res, str):
                        try:
                            parsed = json.loads(inst_res)
                            if isinstance(parsed, dict) and parsed.get("executed") is False and "preview" in parsed:
                                preview_mode = str(parsed.get("mode") or "dry_run")
                                preview_label = (
                                    (parsed.get("preview") or {}).get("label") or friendly_label
                                )
                                if preview_mode == "guide":
                                    reply_text = (
                                        f"[Guide Mode] {preview_label} (highlighted on screen, no input sent)."
                                    )
                                else:
                                    reply_text = (
                                        f"[Dry-Run] {preview_label} (preview only, no input sent)."
                                    )
                        except (json.JSONDecodeError, TypeError):
                            pass
                except PermissionDeniedError as exc:
                    tool_count = 0
                    reply_text = f"Action blocked: {exc}"

                history.append(ChatMessage(role=Role.USER, content=query))
                history.append(ChatMessage(role=Role.ASSISTANT, content=reply_text))
                if self.memory_store and not self.quarantine_mode:
                    try:
                        await self.memory_store.save_session(session_id, history, role_id=role_policy.id.value)
                    except TypeError:
                        await self.memory_store.save_session(session_id, history)
                    except Exception as s_err:
                        logger.warning("Failed saving session history: %s", s_err)
                yield TokenChunk(text=reply_text)
                yield TurnCompleted(
                    final_text=reply_text,
                    tool_calls_executed=tool_count,
                    turn_counter=1,
                    model="instant_router",
                )
                return

            augmented_prompt = prompt
            retrieved = []
            if not self.quarantine_mode and self.retriever and query and not is_small_talk:
                try:
                    try:
                        retrieved = await self.retriever.retrieve(query, session_id=session_id, dedup_session=True)
                    except TypeError:
                        retrieved = await self.retriever.retrieve(query)
                    if retrieved:
                        augmented_prompt = assemble_user_message_content(prompt, retrieved)
                        from caelus.agent.orchestrator import ProvenanceAttached
                        yield ProvenanceAttached(
                            citations=[
                                {
                                    "id": r.id,
                                    "category": r.category,
                                    "trust_tier": getattr(r, "trust_tier", "local_verified"),
                                    "source_url": getattr(r, "source_url", None),
                                }
                                for r in retrieved
                            ]
                        )
                except Exception as ret_err:
                    logger.warning("Hybrid retrieval error: %s", ret_err)
            retrieval_ms = round((time.perf_counter() - t_ret0) * 1000.0, 2)

            if (
                not self.quarantine_mode
                and not is_small_talk
                and self.skill_markdown_registry is not None
                and bool(getattr(self.cfg, "enable_tools_in_chat", True))
                and query
            ):
                try:
                    matched_block = self.skill_markdown_registry.build_matched_prompt(query, limit=1)
                    if matched_block:
                        augmented_prompt = f"{matched_block}\n\n{augmented_prompt}"
                except Exception as exc:
                    logger.debug("SkillMarkdownRegistry matched prompt skipped: %s", exc)

            user_msg = ChatMessage(
                role=Role.USER,
                content=_build_user_message_content(augmented_prompt, image_data_url),
            )
            history.append(user_msg)

            turn_compactor = (
                ContextCompactor(store=None, config=self.compactor.config)
                if (self.quarantine_mode and self.compactor is not None)
                else self.compactor
            )
            inf_cfg = getattr(self.cfg, "inference", None)
            use_injected_orch = self.orchestrator is not None and "run_turn" in self.orchestrator.__dict__
            turn_orch = (
                self.orchestrator
                if use_injected_orch
                else AgentOrchestrator(
                    gateway=turn_gateway,
                    firewall=self.firewall,
                    compactor=turn_compactor,
                    critique_gate=self.critique_gate,
                    temperature=getattr(inf_cfg, "temperature", None) if inf_cfg else None,
                    max_tokens=getattr(inf_cfg, "max_tokens", None) if inf_cfg else None,
                )
            )

            had_error = False
            was_cancelled = False
            assistant_final_text = ""
            from caelus.agent.orchestrator import CancellationToken
            turn_cancel_token = CancellationToken()
            self._session_cancel_tokens[session_id] = turn_cancel_token
            tt_main = self.telemetry.start_turn(
                interaction_type="text",
                metadata={"session_id": session_id, "ephemeral": False},
            )
            try:
                from caelus.security.firewall import classify_tool_intent

                t_turn_start = time.perf_counter()
                chosen_tier = (
                    self.gateway.classify_task_tier(query, role_id=role_policy.id.value)
                    if hasattr(self.gateway, "classify_task_tier")
                    else "local"
                )
                turn_gateway.task_tier = chosen_tier
                tool_intent = classify_tool_intent(query, role_id=role_policy.id.value)
                if bool(getattr(self.cfg, "enable_tools_in_chat", True)) and self.firewall is not None:
                    selected_tools = self.firewall.get_tool_definitions(
                        session_id=session_id,
                        role_id=role_policy.id.value,
                        task_intent=tool_intent,
                    )
                    if norm_chat_mode == "chat":
                        selected_tools = [
                            t for t in selected_tools
                            if (t.get("name", "") if isinstance(t, dict) else getattr(t, "name", "")) not in _GENERAL_CHAT_EXCLUDED_TOOLS
                        ]
                    if chosen_tier == "local" or turn_policy == RoutingPolicy.LOCAL_ONLY:
                        from caelus.companions.roles import cap_tools_for_local_tier
                        selected_tools = cap_tools_for_local_tier(
                            selected_tools,
                            tier="local",
                            task_intent=tool_intent,
                        )
                    turn_tools_kw: Dict[str, Any] = {"tools": selected_tools}
                else:
                    selected_tools = []
                    turn_tools_kw = {"tools": []}
                run_kw = dict(turn_tools_kw)
                if not use_injected_orch:
                    run_kw["cancellation_token"] = turn_cancel_token
                if turn_policy != RoutingPolicy.CLOUD_ONLY and getattr(self.gateway, "ollama", None) is not None:
                    try:
                        from caelus.gateway.ollama_provider import OllamaProvider
                        if isinstance(self.gateway.ollama, OllamaProvider):
                            ol_url = getattr(self.gateway.ollama, "base_url", None)
                            active_local = str(effective_local_model or getattr(self.gateway.ollama, "model", "") or "")
                            gov = getattr(self.gateway, "resource_governor", None)
                            if ol_url and active_local:
                                if gov is not None and hasattr(gov, "aget_snapshot"):
                                    snap = await gov.aget_snapshot(ollama_url=ol_url)
                                    running_models = snap.running_ollama_models
                                else:
                                    from caelus.gateway.resource_governor import get_ollama_running_models
                                    running_models = await asyncio.to_thread(get_ollama_running_models, ol_url)
                                loaded_names = {str(rm.get("name") or "").strip().lower() for rm in running_models}
                                if active_local.lower() not in loaded_names:
                                    from caelus.agent.orchestrator import ModelLoading
                                    yield ModelLoading(model=active_local, message="Waking up the local model...")
                    except Exception:
                        pass
                async for event in turn_orch.run_turn(history, session_id=session_id, **run_kw):
                    if isinstance(event, TokenChunk):
                        tt_main.record_first_token()
                        tt_main.increment_tokens()
                    elif isinstance(event, TurnCompleted):
                        assistant_final_text = event.final_text or ""
                        self._emit_turn_telemetry(tt_main, event, session_id=session_id, ephemeral=False)
                        elapsed_ms = (time.perf_counter() - t_turn_start) * 1000.0
                        logger.info(
                            "Turn summary: session=%s role=%s tier=%s tool_set=%s(%d) latency_ms=%.1f tool_calls=%d",
                            session_id,
                            role_policy.id.value,
                            chosen_tier,
                            tool_intent,
                            len(selected_tools),
                            elapsed_ms,
                            int(getattr(event, "tool_calls_executed", 0) or 0),
                        )
                    elif isinstance(event, TurnError):
                        had_error = True
                    yield event
            except asyncio.CancelledError:
                had_error = True
                was_cancelled = True
                if not turn_cancel_token.is_cancelled:
                    turn_cancel_token.cancel("Turn cancelled")
                if self.subagent_supervisor is not None and hasattr(self.subagent_supervisor, "cancel_children"):
                    try:
                        self.subagent_supervisor.cancel_children(session_id, reason="Turn cancelled")
                    except Exception as cancel_err:
                        logger.debug("Subagent cancel cascade failed: %s", cancel_err)
                logger.info("Turn cancelled: session=%s", session_id)
                raise
            except Exception:
                had_error = True
                raise
            finally:
                if self._session_cancel_tokens.get(session_id) is turn_cancel_token:
                    self._session_cancel_tokens.pop(session_id, None)
                with self.telemetry._lock:
                    self.telemetry._active_turns.pop(tt_main.turn_id, None)
                if was_cancelled:
                    for idx in range(len(history) - 1, -1, -1):
                        if history[idx] is user_msg:
                            del history[idx:]
                            break
                elif had_error and history and history[-1] is user_msg:
                    history.pop()
                if had_error and retrieved and self.retriever is not None and hasattr(self.retriever, "unmark_surfaced"):
                    self.retriever.unmark_surfaced(session_id, retrieved)

            # Strip retrieved context envelope from persisted history so turns never stack envelopes
            if not had_error and retrieved:
                for idx in range(len(history) - 1, -1, -1):
                    if history[idx] is user_msg:
                        history[idx] = ChatMessage(
                            role=Role.USER,
                            content=_build_user_message_content(prompt, image_data_url),
                        )
                        break

            # Persist session & personality growth if completed without error
            t_pers0 = time.perf_counter()
            if not had_error and self.memory_store and not self.quarantine_mode:
                try:
                    await self.memory_store.save_session(session_id, history, role_id=role_policy.id.value)
                except TypeError:
                    await self.memory_store.save_session(session_id, history)
                except Exception as s_err:
                    logger.warning("Failed saving session history: %s", s_err)
                comp_cfg = getattr(self.cfg, "companion", None)
                growth_on = getattr(comp_cfg, "personality_growth_enabled", True) if comp_cfg is not None else True
                if not self.quarantine_mode and growth_on and query:
                    from caelus.companions import extract_interaction_trait
                    trait = extract_interaction_trait(query, companion.id)
                    if trait and trait not in companion.learned_traits:
                        await companion.record_interaction_trait(self.memory_store, trait)
                        companion.learned_traits.append(trait)
                if (
                    not self.quarantine_mode
                    and self.memory_extractor is not None
                    and query
                ):
                    pending_extract = (session_id, query, assistant_final_text)
            persistence_ms = round((time.perf_counter() - t_pers0) * 1000.0, 2)
            gw_timings = dict(getattr(self.gateway, "last_phase_timings", {}) or {})
            orch_timings = dict(getattr(turn_orch, "last_phase_timings", {}) or {})
            ol_tel = dict(getattr(getattr(self.gateway, "ollama", None), "last_stream_telemetry", {}) or {})
            self.last_turn_phase_timings = {
                "resource_governor_ms": gw_timings.get("resource_governor_ms", 0.0),
                "aensure_ollama_running_ms": getattr(getattr(self.gateway, "ollama", None), "last_auto_start_ms", 0.0),
                "learned_traits_ms": learned_traits_ms,
                "session_db_init_ms": session_db_init_ms,
                "retrieval_ms": retrieval_ms,
                "system_prompt_build_ms": system_prompt_build_ms,
                "model_call_ms": orch_timings.get("model_call_ms", 0.0),
                "critique_gate_ms": orch_timings.get("critique_gate_ms", 0.0),
                "persistence_ms": persistence_ms,
                "event_emission_ms": orch_timings.get("event_emission_ms", 0.0),
                "prompt_tokens": ol_tel.get("prompt_tokens"),
                "tool_set": tool_intent,
            }
            logger.info("Turn phase timings: %s", self.last_turn_phase_timings)

        if pending_extract is not None:
            self._schedule_post_turn_extraction(*pending_extract)

    async def get_kg_subgraph(self, entity: str, depth: int = 2, limit: int = 25) -> Dict[str, Any]:
        """Queries the Knowledge Graph / GraphRAG subgraph for an entity or query string."""
        if self.quarantine_mode:
            raise RuntimeError("Knowledge Graph access is disabled while Core Quarantine Mode is active.")
        if self.memory_store is None:
            return {"root": entity, "nodes": [], "edges": []}
        clean_entity = (entity or "").strip()
        if not clean_entity:
            def _fetch_overview() -> Dict[str, Any]:
                max_items = max(1, min(int(limit), 100))
                with self.memory_store._reader_conn() as rconn:
                    cur = rconn.cursor()
                    try:
                        cur.execute(
                            "SELECT id, title, node_type, vault_rel_path, tags FROM kg_nodes ORDER BY updated_at DESC LIMIT ?;",
                            (max_items,),
                        )
                        nodes = [
                            {
                                "id": r[0],
                                "title": r[1],
                                "node_type": r[2],
                                "vault_rel_path": r[3],
                                "tags": json.loads(r[4] or "[]"),
                            }
                            for r in cur.fetchall()
                        ]
                        cur.execute(
                            "SELECT source_id, target_id, relation FROM kg_edges WHERE valid_until IS NULL LIMIT ?;",
                            (max_items,),
                        )
                        edges = [
                            {"source": r[0], "target": r[1], "relation": r[2]}
                            for r in cur.fetchall()
                        ]
                        return {"root": "", "nodes": nodes, "edges": edges}
                    finally:
                        cur.close()
            return await asyncio.to_thread(_fetch_overview)
        if self.graph_rag is not None and " " in clean_entity:
            res = await self.graph_rag.retrieve_with_graph(entity, limit=5, graph_depth=depth, max_graph_edges=limit)
            return {
                "root": entity,
                "rewritten_query": res.rewritten_query,
                "nodes": res.nodes,
                "edges": res.edges,
                "citations": res.citations,
            }
        return await self.memory_store.get_kg_neighbors(entity, depth=depth, limit=limit)

    async def audit_obsidian_vault(self) -> Dict[str, Any]:
        """Runs read-only Obsidian vault structural audit (broken links, orphans, duplicates, stale)."""
        if self.quarantine_mode:
            raise RuntimeError("Obsidian vault audit is disabled while Core Quarantine Mode is active.")
        if self._warmup_state.get("obsidian") == "warming":
            return {
                "status": "warming_up",
                "total_notes": 0,
                "broken_links": [],
                "orphan_notes": [],
                "duplicate_titles": {},
                "stale_notes": [],
            }
        if self.vault_auditor is None:
            return {"total_notes": 0, "broken_links": [], "orphan_notes": [], "duplicate_titles": {}, "stale_notes": []}
        report = await self.vault_auditor.audit()
        return report.model_dump(mode="json")

    def health_check(self) -> Dict[str, Any]:
        """Returns structured health diagnostics for the running service daemon."""
        from caelus import __version__

        kg_stats: Dict[str, Any] = {"nodes": 0, "edges": 0}
        if (
            self.memory_store is not None
            and not getattr(self.memory_store, "_closed", False)
            and hasattr(self.memory_store, "get_kg_stats_sync")
        ):
            try:
                kg_stats = dict(self.memory_store.get_kg_stats_sync())
            except Exception:
                kg_stats = {"nodes": 0, "edges": 0}
        if self._warmup_state.get("obsidian") == "warming" or self._warmup_state.get("embeddings") == "warming":
            kg_stats["warming_up"] = True
        return {
            "status": "running" if self._running else "stopped",
            "safe_mode": self.safe_mode,
            "user_sid": self.user_sid,
            "mutex_held": self._mutex_handle is not None,
            "gateway_policy": self.gateway.policy.value if hasattr(self.gateway, "policy") else "unknown",
            "memory_active": self.memory_store is not None,
            "active_turns": self._active_turns,
            "quarantine_mode": self.quarantine_mode,
            "quarantine_reason": self.quarantine_reason,
            "autodream_cycles": getattr(self.consolidator, "cycles_completed", 0),
            "audit_ledger_locked": getattr(self.audit_ledger, "is_locked", False),
            "obsidian_enabled": self.obsidian_vault is not None,
            "local_model": getattr(getattr(self.gateway, "ollama", None), "model", None) or getattr(self.cfg, "local_model", "llama3.2:3b"),
            "fallback_model": getattr(getattr(self.gateway, "openrouter", None), "model", None) or getattr(self.cfg, "fallback_model", "google/gemini-2.5-flash"),
            "cloud_provider": getattr(self.cfg, "cloud_provider", "openrouter"),
            "cloud_models": dict(getattr(self.cfg, "cloud_models", {}) or {}),
            "user_name": getattr(self.cfg, "user_name", "") or "",
            "onboarding_completed": bool(getattr(self.cfg, "onboarding_completed", False)),
            "recovered_plans_count": len(self.recovered_plans),
            "active_companion": self.active_companion_id,
            "active_role": self.active_role_id,
            "subagent_runs_count": len(self.list_subagent_runs(limit=100)) if self._running else 0,
            "kg_stats": kg_stats,
            "warmup": dict(self._warmup_state),
            "warmup_errors": dict(self._warmup_errors),
            "last_cloud_fallback_reason": getattr(self.gateway, "last_cloud_fallback_reason", None),
            "git_commit": getattr(self, "_git_commit", "unknown"),
            "repo_head": getattr(self, "_git_commit", "unknown"),
            "started_at": getattr(self, "_started_at", None),
            "recent_turn_timelines": list(getattr(self, "_recent_turn_timelines", [])),
            "version": __version__,
        }

    def record_turn_timeline(self, timeline: Dict[str, Any]) -> None:
        """Records a real-path IPC per-turn latency timeline in memory and bounded JSONL."""
        entry = dict(timeline)
        if hasattr(self, "_recent_turn_timelines"):
            self._recent_turn_timelines.append(entry)
        try:
            logs_dir = Path(self.cfg.data_dir) / "logs"
            logs_dir.mkdir(parents=True, exist_ok=True)
            log_path = logs_dir / "turn_timeline.jsonl"
            if log_path.exists() and log_path.stat().st_size > 2 * 1024 * 1024:
                rotated = logs_dir / "turn_timeline.jsonl.old"
                try:
                    if rotated.exists():
                        rotated.unlink()
                    log_path.replace(rotated)
                except OSError:
                    pass
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def _rebind_memory_store(self, new_store: SQLiteMemoryStore) -> None:
        """Rebinds all downstream subsystem references after a live backup restore."""
        self.memory_store = new_store
        self._session_histories.clear()
        self.reload_session_snapshot(None)
        self._companions.clear()
        if self.retriever is not None:
            self.retriever.store = new_store
            if hasattr(self.retriever, "reset_session_dedup"):
                self.retriever.reset_session_dedup()
        if self.compactor is not None:
            self.compactor.store = new_store
        if self.firewall is not None:
            self.firewall._memory_store = new_store
            if hasattr(self.firewall, "executor") and self.firewall.executor is not None:
                self.firewall.executor._memory_store = new_store
                self.firewall.executor._retriever = self.retriever
        if self.consolidator is not None:
            self.consolidator.store = new_store
        if self.memory_extractor is not None:
            self.memory_extractor.store = new_store
        if self.obsidian_sync is not None:
            self.obsidian_sync.store = new_store
        if self.vault_auditor is not None:
            self.vault_auditor.store = new_store
        if self.graph_rag is not None:
            self.graph_rag.store = new_store
        if self.procedural_store is not None:
            self.procedural_store.memory_store = new_store
        if self.learnings_ledger is not None:
            self.learnings_ledger.memory_store = new_store

    def _rebind_task_storage(self, new_storage: Optional[Any]) -> None:
        """Rebinds all downstream TaskStorage consumers after a live backup restore."""
        self.task_storage = new_storage
        if self.proactive_engine is not None:
            self.proactive_engine.task_storage = new_storage
        if self.subagent_supervisor is not None:
            self.subagent_supervisor.storage = new_storage

    def list_backups(self) -> List[Dict[str, Any]]:
        """Lists .cbak encrypted backups in data_dir/backups sorted newest first."""
        backup_dir = Path(self.cfg.data_dir) / "backups"
        if not backup_dir.exists():
            return []
        entries: List[Dict[str, Any]] = []
        for p in sorted(backup_dir.glob("*.cbak"), key=lambda f: f.stat().st_mtime, reverse=True):
            try:
                st = p.stat()
                entries.append({
                    "name": p.name,
                    "path": str(p),
                    "bytes": st.st_size,
                    "modified_at": st.st_mtime,
                })
            except OSError:
                continue
        return entries

    async def backup_create(
        self,
        passphrase: str,
        dest_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Creates a passphrase-encrypted backup of memory.db (+ tasks.db if present)."""
        from caelus.memory.backup import create_encrypted_backup
        import time as _time

        if self.memory_store is None:
            raise RuntimeError("Memory store is not initialized.")
        if dest_path and str(dest_path).strip():
            target = Path(str(dest_path).strip())
        else:
            bkp_dir = Path(self.cfg.data_dir) / "backups"
            bkp_dir.mkdir(parents=True, exist_ok=True)
            target = bkp_dir / f"caelus-backup-{int(_time.time())}.cbak"

        tasks_db = Path(self.cfg.data_dir) / "tasks.db"

        async with self._maintenance_lock:
            return await asyncio.to_thread(
                create_encrypted_backup,
                self.memory_store,
                passphrase,
                target,
                tasks_db if tasks_db.exists() else None,
            )

    async def backup_verify(self, backup_path: str, passphrase: str) -> Dict[str, Any]:
        """Dry-run verification of encrypted backup archive integrity."""
        from caelus.memory.backup import verify_backup

        return await asyncio.to_thread(verify_backup, Path(backup_path), passphrase)

    async def backup_restore(self, backup_path: str, passphrase: str) -> Dict[str, Any]:
        """Safely restores memory.db (+ optional tasks.db) with sync/worker pause and live rebind."""
        from caelus.memory.backup import restore_encrypted_backup

        if self.tombstone_ledger is None:
            raise RuntimeError("Tombstone ledger is not initialized; cannot verify safe restore.")

        old_store = self.memory_store
        target_mem = (
            Path(old_store.db_path).resolve()
            if old_store is not None
            else self.cfg.memory.resolved_db_path
        )
        restore_cfg = old_store.config if old_store is not None else self.cfg.memory
        tasks_db = Path(self.cfg.data_dir) / "tasks.db"

        async with self._maintenance_lock:
            self._restoring = True
            obs_sync = self.obsidian_sync
            obs_was_watching = bool(
                obs_sync is not None
                and (getattr(obs_sync, "_observer", None) is not None or getattr(obs_sync, "_running", False))
            )
            obs_prev_mode = getattr(obs_sync, "sync_mode", None) if obs_sync is not None else None
            obs_paused = False
            proactive_was_running = bool(
                self.proactive_engine is not None and getattr(self.proactive_engine, "is_running", False)
            )
            proactive_stopped = False
            consolidator_stopped = False
            restore_attempted = False
            mem_rebind_ok = False
            new_tasks: Optional[Any] = None
            try:
                for _ in range(50):
                    if self._active_turns == 0 and not self._active_plan_tasks:
                        break
                    await asyncio.sleep(0.1)
                if self._active_turns > 0 or self._active_plan_tasks:
                    raise RuntimeError("Cannot restore while turns or task plans are still active.")

                if obs_sync is not None:
                    obs_paused = True
                    if hasattr(obs_sync, "sync_mode"):
                        obs_sync.sync_mode = "paused"
                    if hasattr(obs_sync, "stop"):
                        stop_res = obs_sync.stop()
                        if asyncio.iscoroutine(stop_res) or hasattr(stop_res, "__await__"):
                            await stop_res
                    sync_lock = getattr(obs_sync, "_sync_lock", None)
                    if isinstance(sync_lock, asyncio.Lock):
                        try:
                            await asyncio.wait_for(sync_lock.acquire(), timeout=5.0)
                        except asyncio.TimeoutError as exc:
                            raise RuntimeError("Cannot restore while Obsidian sync is still running.") from exc
                        else:
                            sync_lock.release()

                if proactive_was_running and hasattr(self.proactive_engine, "stop"):
                    proactive_stopped = True
                    await self.proactive_engine.stop()

                if self.consolidator is not None and hasattr(self.consolidator, "stop"):
                    consolidator_stopped = True
                    await self.consolidator.stop()

                restore_attempted = True
                if old_store is not None:
                    await asyncio.to_thread(old_store.close)
                if self.task_storage is not None:
                    await asyncio.to_thread(self.task_storage.close)
                    self.task_storage = None

                return await asyncio.to_thread(
                    restore_encrypted_backup,
                    Path(backup_path),
                    passphrase,
                    target_mem,
                    self.tombstone_ledger,
                    tasks_db,
                )
            finally:
                try:
                    if restore_attempted:
                        try:
                            new_store = SQLiteMemoryStore(
                                restore_cfg,
                                tombstone_ledger=self.tombstone_ledger,
                            )
                            self._rebind_memory_store(new_store)
                            mem_rebind_ok = True
                        except Exception as exc:
                            logger.critical("MemoryStore rebind failed after restore: %s", exc)
                        try:
                            from caelus.tasks.storage import TaskStorage
                            new_tasks = TaskStorage(db_path=tasks_db)
                            self._rebind_task_storage(new_tasks)
                        except Exception as exc:
                            logger.warning("TaskStorage rebind failed after restore: %s", exc)
                            self._rebind_task_storage(None)
                    else:
                        mem_rebind_ok = True
                        new_tasks = self.task_storage

                    if obs_paused and obs_sync is not None and mem_rebind_ok:
                        if obs_prev_mode is not None and hasattr(obs_sync, "sync_mode"):
                            obs_sync.sync_mode = obs_prev_mode
                        if obs_was_watching and hasattr(obs_sync, "start"):
                            try:
                                obs_sync.start()
                            except Exception as exc:
                                logger.warning("ObsidianSyncCoordinator restart failed after restore: %s", exc)

                    if (
                        proactive_stopped
                        and new_tasks is not None
                        and self.proactive_engine is not None
                        and hasattr(self.proactive_engine, "start")
                    ):
                        try:
                            self.proactive_engine.start()
                        except Exception as exc:
                            logger.warning("ProactiveEngine restart failed after restore: %s", exc)

                    if (
                        consolidator_stopped
                        and mem_rebind_ok
                        and self.consolidator is not None
                        and hasattr(self.consolidator, "start")
                    ):
                        try:
                            self.consolidator.start()
                        except Exception as exc:
                            logger.warning("Consolidator restart failed after restore: %s", exc)
                finally:
                    self._restoring = False

    def _ensure_task_storage(self) -> Any:
        """Returns active TaskStorage anchored to data_dir / tasks.db."""
        if self.task_storage is None:
            from caelus.tasks.storage import TaskStorage
            self.task_storage = TaskStorage(db_path=Path(self.cfg.data_dir) / "tasks.db")
        return self.task_storage

    def list_plans(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Lists persisted TaskPlans ordered by most recently updated."""
        storage = self._ensure_task_storage()
        plans = storage.list_plans(limit=limit)
        return [p.model_dump(mode="json") for p in plans]

    async def plan_task(self, objective: str) -> Dict[str, Any]:
        """Generates a structured TaskPlan DAG (unapproved) and persists it."""
        clean_obj = (objective or "").strip()
        if not clean_obj:
            raise ValueError("Task objective cannot be empty.")
        from caelus.tasks.planner import TaskPlanner

        planner = TaskPlanner(
            gateway=self.gateway,
            firewall=self.firewall,
            retriever=None if self.quarantine_mode else self.retriever,
        )
        plan = await planner.create_plan(clean_obj)
        plan.approved = False
        storage = self._ensure_task_storage()
        await asyncio.to_thread(storage.save_plan, plan)
        serialized = plan.model_dump(mode="json")
        self._emit_event("task_event", {"event": "plan_created", "plan": serialized})
        return serialized

    async def execute_plan(
        self,
        plan_id: str,
        session_id: str = "task-runner",
        approve: bool = True,
    ) -> Dict[str, Any]:
        """Approves (if requested) and executes a persisted TaskPlan through TaskExecutor."""
        from caelus.tasks.executor import TaskExecutor
        from caelus.tasks.models import TaskStatus

        storage = self._ensure_task_storage()
        plan = await asyncio.to_thread(storage.get_plan, plan_id)
        if plan is None:
            raise ValueError(f"Task plan '{plan_id}' not found.")

        if approve and not plan.approved:
            plan.approved = True
            await asyncio.to_thread(storage.save_plan, plan)
        if not plan.approved:
            raise PermissionError("Task plan must be approved before execution.")

        from caelus.tasks.planner import TaskPlanner
        plan_retriever = None if self.quarantine_mode else self.retriever
        plan_store = None if self.quarantine_mode else self.memory_store
        plan_proc = None if self.quarantine_mode else self.procedural_store
        planner = TaskPlanner(
            gateway=self.gateway,
            firewall=self.firewall,
            retriever=plan_retriever,
        )
        executor = TaskExecutor(
            firewall=self.firewall,
            approval_manager=getattr(self.firewall, "approval_manager", None),
            workspace_root=self.cfg.workspace_root,
            memory_store=plan_store,
            embedding_engine=None if self.quarantine_mode else self.embedding_engine,
            storage=storage,
            default_max_retries=1,
            planner=planner,
            max_replan_attempts=2,
            procedural_store=plan_proc,
            learnings_ledger=None if self.quarantine_mode else self.learnings_ledger,
        )

        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._active_plan_tasks[plan.id] = cur_task

        def _on_task_event(evt: Any) -> None:
            try:
                storage.save_plan(plan)
            except Exception as exc:
                logger.debug("TaskStorage save during event failed: %s", exc)
            payload = (
                evt.model_dump(mode="json")
                if hasattr(evt, "model_dump")
                else {"plan_id": plan.id, "type": type(evt).__name__}
            )
            payload["plan"] = plan.model_dump(mode="json")
            self._emit_event("task_event", payload)

        try:
            report = await executor.execute(plan, on_event=_on_task_event, session_id=session_id)
            await asyncio.to_thread(storage.save_plan, plan)
            return {
                "plan": plan.model_dump(mode="json"),
                "report": report.model_dump(mode="json"),
            }
        except asyncio.CancelledError:
            plan.status = TaskStatus.CANCELLED
            plan.updated_at = time.time()
            plan.execution_log.append("Plan execution cancelled by operator.")
            await asyncio.to_thread(storage.save_plan, plan)
            self._emit_event(
                "task_event",
                {"event": "plan_cancelled", "plan_id": plan.id, "plan": plan.model_dump(mode="json")},
            )
            raise
        finally:
            self._active_plan_tasks.pop(plan.id, None)

    async def cancel_plan(self, plan_id: str) -> Dict[str, Any]:
        """Cancels an actively executing TaskPlan or marks a pending plan cancelled."""
        from caelus.tasks.models import TaskStatus

        task = self._active_plan_tasks.get(plan_id)
        if task is not None and not task.done():
            task.cancel()
            return {"plan_id": plan_id, "cancelled": True}

        storage = self._ensure_task_storage()
        plan = await asyncio.to_thread(storage.get_plan, plan_id)
        if plan is None:
            raise ValueError(f"Task plan '{plan_id}' not found.")
        plan.status = TaskStatus.CANCELLED
        plan.updated_at = time.time()
        await asyncio.to_thread(storage.save_plan, plan)
        self._emit_event(
            "task_event",
            {"event": "plan_cancelled", "plan_id": plan.id, "plan": plan.model_dump(mode="json")},
        )
        return {"plan_id": plan_id, "cancelled": True}

    def get_security_telemetry(self, limit: int = 30) -> Dict[str, Any]:
        """Returns live audit ledger verification state, recent events, tombstones, and shadow rules."""
        from caelus.security.audit_ledger import AuditIntegrityError

        audit_valid = False
        audit_records = 0
        audit_error: Optional[str] = None
        if self.audit_ledger is not None:
            try:
                verif = self.audit_ledger.verify_integrity()
                audit_valid = bool(verif.is_valid)
                audit_records = int(verif.verified_records)
                audit_error = verif.violation_reason
            except AuditIntegrityError as exc:
                audit_valid = False
                audit_error = str(exc)
            except Exception as exc:
                audit_valid = False
                audit_error = str(exc)

        recent_events = (
            self.audit_ledger.get_recent_events(limit=limit)
            if self.audit_ledger is not None and hasattr(self.audit_ledger, "get_recent_events")
            else []
        )
        tomb_ledger = getattr(self, "tombstone_ledger", None)
        tombstone_count = 0
        if tomb_ledger is not None and hasattr(tomb_ledger, "count"):
            try:
                tombstone_count = int(tomb_ledger.count())
            except Exception:
                tombstone_count = 0

        shadow_rules = []
        if self.firewall is not None and hasattr(self.firewall, "get_shadowed_rules"):
            try:
                shadow_rules = self.firewall.get_shadowed_rules()
            except Exception:
                shadow_rules = []

        gw_pol = getattr(self.gateway, "policy", "local_only")
        return {
            "audit_valid": audit_valid,
            "audit_locked": bool(getattr(self.audit_ledger, "is_locked", False)),
            "audit_records": audit_records,
            "audit_error": audit_error,
            "recent_events": recent_events,
            "tombstone_count": tombstone_count,
            "tombstone_locked": bool(getattr(tomb_ledger, "is_locked", False)),
            "quarantine_mode": self.quarantine_mode,
            "quarantine_reason": self.quarantine_reason,
            "shadow_rules": shadow_rules,
            "gateway_policy": gw_pol.value if hasattr(gw_pol, "value") else str(gw_pol),
            "mutex_held": self._mutex_handle is not None,
        }

    def _ensure_memory_read_allowed(self) -> None:
        tomb_ledger = getattr(self, "tombstone_ledger", None)
        if self.quarantine_mode or bool(getattr(tomb_ledger, "is_locked", False)):
            raise PermissionError(
                "Memory access is blocked while quarantine mode or tombstone integrity lock is active."
            )
        if self.memory_store is None:
            raise RuntimeError("Memory store is not initialized.")

    async def query_memory(
        self,
        query: str = "",
        category: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Queries live episodic/semantic memory records (blocked under quarantine)."""
        self._ensure_memory_read_allowed()
        lim = max(1, min(int(limit), 100))
        q = (query or "").strip()
        if q:
            records = await self.memory_store.search_lexical(q, limit=lim)
        else:
            list_fn = self.memory_store.async_list_recent_memories
            list_kwargs: Dict[str, Any] = {"category": category, "limit": lim}
            if category is None and _callable_accepts_kwarg(list_fn, "exclude_categories"):
                list_kwargs["exclude_categories"] = ["conversation_history"]
            records = await list_fn(**list_kwargs)
        out: List[Dict[str, Any]] = []
        for r in records:
            out.append({
                "id": r.id,
                "content": r.content,
                "category": getattr(r.category, "value", str(r.category)),
                "source": r.source,
                "created_at": r.created_at,
                "trust_tier": getattr(getattr(r, "trust_tier", None), "value", str(getattr(r, "trust_tier", "trusted"))),
                "memory_type": getattr(r, "memory_type", "semantic"),
                "confidence": getattr(r, "confidence", 1.0),
                "salience": getattr(r, "salience", 0.5),
                "valid_from": getattr(r, "valid_from", None),
                "valid_until": getattr(r, "valid_until", None),
                "superseded_by": getattr(r, "superseded_by", None),
            })
        return out

    def get_usage_summary(self, since_ts: Optional[float] = None) -> Dict[str, Any]:
        """Returns aggregated token usage and estimated USD cost from CostLedger."""
        if self.cost_ledger is None or not hasattr(self.cost_ledger, "get_summary"):
            return {"calls": 0, "prompt_tokens": 0, "completion_tokens": 0, "cached_tokens": 0, "estimated_cost_usd": 0.0}
        return self.cost_ledger.get_summary(since_ts=since_ts)

    def get_resource_status(self) -> Dict[str, Any]:
        """Returns live RAM, VRAM, pressure level, and running Ollama model status."""
        if self.resource_governor is None or not hasattr(self.resource_governor, "get_snapshot"):
            return {"pressure_level": "unknown", "ram_used_percent": 0.0, "vram_total_gb": 0.0, "vram_free_gb": 0.0, "running_models": []}
        snap = self.resource_governor.get_snapshot(ollama_url=getattr(self.cfg, "ollama_url", "http://localhost:11434"))
        data = snap.model_dump(mode="json") if hasattr(snap, "model_dump") else dict(snap)
        data["active_gpu_model"] = getattr(self.resource_governor, "active_gpu_model", None)
        return data

    async def unload_local_model(self, model: Optional[str] = None) -> Dict[str, Any]:
        """Explicitly unloads the local Ollama model from VRAM (keep_alive=0)."""
        ollama = getattr(self.gateway, "ollama", None)
        target = model or getattr(ollama, "model", None) or getattr(self.cfg, "local_model", "llama3.2:3b")
        unloaded = False
        if ollama is not None and hasattr(ollama, "unload_model"):
            unloaded = bool(await ollama.unload_model(model_name=target))
        if self.resource_governor is not None and hasattr(self.resource_governor, "_active_gpu_model"):
            self.resource_governor._active_gpu_model = None
        return {"model": target, "unloaded": unloaded}

    def get_obsidian_status(self) -> Dict[str, Any]:
        """Returns Obsidian live watcher state, sync_mode, and KG node/edge counts."""
        obs_cfg = getattr(self.cfg, "obsidian", None)
        kg_stats = {"nodes": 0, "edges": 0}
        if self.memory_store is not None and not getattr(self.memory_store, "_closed", False) and hasattr(self.memory_store, "get_kg_stats_sync"):
            try:
                kg_stats = self.memory_store.get_kg_stats_sync()
            except Exception:
                pass
        watching = bool(self.obsidian_sync is not None and getattr(self.obsidian_sync, "_observer", None) is not None)
        return {
            "enabled": bool(getattr(obs_cfg, "enabled", False)) if obs_cfg else False,
            "vault_path": str(obs_cfg.vault_path) if (obs_cfg and obs_cfg.vault_path) else "",
            "sync_mode": getattr(obs_cfg, "sync_mode", "auto_watch") if obs_cfg else "auto_watch",
            "debounce_ms": int(getattr(obs_cfg, "debounce_ms", 500)) if obs_cfg else 500,
            "watching": watching,
            "kg_stats": kg_stats,
        }

    async def set_obsidian_sync_mode(self, sync_mode: str) -> Dict[str, Any]:
        """Switches Obsidian sync_mode between auto_watch, manual_only, and paused."""
        clean = (sync_mode or "").strip().lower()
        if clean not in ("auto_watch", "manual_only", "paused"):
            raise ValueError("sync_mode must be 'auto_watch', 'manual_only', or 'paused'.")
        obs_cfg = getattr(self.cfg, "obsidian", None)
        if obs_cfg is not None:
            obs_cfg.sync_mode = clean  # type: ignore[assignment]
            self._save_config()
        if self.obsidian_sync is not None:
            self.obsidian_sync.sync_mode = clean
            if clean == "auto_watch":
                try:
                    self.obsidian_sync.start(loop=asyncio.get_running_loop())
                except Exception as exc:
                    logger.debug("Obsidian watcher start warning: %s", exc)
            else:
                try:
                    await self.obsidian_sync.stop()
                except Exception as exc:
                    logger.debug("Obsidian watcher stop warning: %s", exc)
        return self.get_obsidian_status()

    def set_role_model(self, role_id: str, model: Optional[str]) -> Dict[str, Any]:
        """Sets or clears a per-specialist-role local/cloud model override."""
        from caelus.companions.roles import normalize_role_id
        canonical = normalize_role_id(role_id)
        comp_cfg = getattr(self.cfg, "companion", None)
        if comp_cfg is not None:
            if not isinstance(getattr(comp_cfg, "role_models", None), dict):
                comp_cfg.role_models = {}
            clean_m = (model or "").strip()
            if clean_m:
                comp_cfg.role_models[canonical] = clean_m
            else:
                comp_cfg.role_models.pop(canonical, None)
            self._save_config()
            return {"role_id": canonical, "role_models": dict(comp_cfg.role_models)}
        return {"role_id": canonical, "role_models": {}}

    async def run_memory_consolidation(self) -> Dict[str, Any]:
        """Triggers an immediate autoDream consolidation pass (blocked under quarantine)."""
        self._ensure_memory_read_allowed()
        if self.consolidator is None:
            raise RuntimeError("AutoDreamConsolidator is not initialized.")
        res = await self.consolidator.run_once()
        return {
            "result": res if isinstance(res, dict) else {"status": "completed"},
            "autodream_cycles": getattr(self.consolidator, "cycles_completed", 0),
        }

    async def delete_memory(self, record_id: str) -> Dict[str, Any]:
        """Deletes a memory record and appends a cryptographic deletion tombstone."""
        self._ensure_memory_read_allowed()
        rid = (record_id or "").strip()
        if not rid:
            raise ValueError("Memory record ID cannot be empty.")
        tomb_ledger = getattr(self, "tombstone_ledger", None)
        store_has_tombstone_ledger = getattr(self.memory_store, "tombstone_ledger", None) is not None
        if tomb_ledger is not None and not store_has_tombstone_ledger:
            recs = await self.memory_store.get_records_by_ids([rid])
            rec = recs[0] if recs else None
            if rec is not None:
                meta = getattr(rec, "metadata", None)
                vault_rel = str(meta.get("vault_rel_path", "")) if isinstance(meta, dict) else ""
                source_uri = (getattr(rec, "source_url", None) or "") or vault_rel
                await asyncio.to_thread(tomb_ledger.record_deletion, rid, rec.content, source_uri)
        deleted = await self.memory_store.delete(rid)
        return {"record_id": rid, "deleted": bool(deleted)}

    async def export_memories(self) -> Dict[str, Any]:
        """Exports all memory records cleanly as JSON (AC-14, blocked under quarantine)."""
        self._ensure_memory_read_allowed()
        records = await self.memory_store.get_all()
        items = [
            {
                "id": r.id,
                "content": r.content,
                "category": getattr(r.category, "value", str(r.category)),
                "source": r.source,
                "created_at": r.created_at,
                "trust_tier": getattr(getattr(r, "trust_tier", None), "value", str(getattr(r, "trust_tier", "trusted"))),
            }
            for r in records
        ]
        return {
            "exported_at": time.time(),
            "count": len(items),
            "records": items,
        }

    def _ensure_voice_pipeline(self) -> Any:
        vp = getattr(self, "_voice_pipeline", None)
        if vp is None:
            from caelus.speech.pipeline import VoicePipeline
            vp = VoicePipeline(
                gateway=self.gateway,
                retriever=None if self.quarantine_mode else self.retriever,
                compactor=self.compactor,
                firewall=self.firewall,
                orchestrator=self.orchestrator,
                speech_config=getattr(self.cfg, "speech", None),
            )
            try:
                vp.set_companion_voice(self.active_companion_id)
            except Exception:
                pass
            self._voice_pipeline = vp
        return vp

    def get_voice_status(self) -> Dict[str, Any]:
        """Returns speech subsystem availability (Kokoro ONNX, Whisper STT, PortAudio), cached 15s."""
        now = time.monotonic()
        with self._get_v2_lock():
            cached = getattr(self, "_voice_status_cache", None)
            if cached is not None and (now - cached[0]) < 15.0:
                res = dict(cached[1])
                res["active_companion"] = self.active_companion_id
                res["voice_id"] = self.get_active_voice_id()
                res["ptt_active"] = bool(getattr(self, "_ptt_active", False))
                return res
        try:
            from caelus.speech.tts import TextToSpeech
            tts = TextToSpeech(
                voice=getattr(self.cfg.speech, "tts_voice", "af_heart"),
                model_path=getattr(self.cfg.speech, "tts_model_path", None),
                voices_path=getattr(self.cfg.speech, "tts_voices_path", None),
            )
            diag = tts.get_diagnostics()
        except Exception as exc:
            diag = {"kokoro_available": False, "error": str(exc)}
        res = {
            "active_companion": self.active_companion_id,
            "voice_id": self.get_active_voice_id(),
            "ptt_active": bool(getattr(self, "_ptt_active", False)),
            "tts": diag,
        }
        with self._get_v2_lock():
            self._voice_status_cache = (now, dict(res))
        return res

    async def voice_doctor(self, record_seconds: float = 3.0) -> Dict[str, Any]:
        """Runs end-to-end voice pipeline diagnostics (devices, mic, VAD, STT, TTS, voices)."""
        from caelus.speech.doctor import run_voice_doctor
        return await run_voice_doctor(cfg=self.cfg, record_seconds=record_seconds)

    def list_audio_devices(self) -> Dict[str, Any]:
        """Lists input and output audio devices."""
        from caelus.speech.doctor import list_audio_devices_info
        return list_audio_devices_info()

    def list_voices(self) -> Dict[str, Any]:
        """Lists available Kokoro and SAPI5 voices."""
        from caelus.speech.doctor import list_available_voices_info
        return list_available_voices_info(self.cfg)

    def get_voice_settings(self) -> Dict[str, Any]:
        """Returns persistent speech/voice configuration."""
        from caelus.speech.stt import WHISPER_DEVICES, WHISPER_MODEL_SIZES, is_cuda_available, is_whisper_model_cached
        sp = self.cfg.speech
        model_size = getattr(sp, "stt_model_size", "base")
        raw_cosy_port = getattr(sp, "cosyvoice_port", 50000)
        try:
            cosy_port = int(raw_cosy_port) if raw_cosy_port is not None and not isinstance(raw_cosy_port, bool) else 50000
        except (TypeError, ValueError):
            cosy_port = 50000
        if not (1 <= cosy_port <= 65535):
            cosy_port = 50000
        return {
            "input_device": getattr(sp, "input_device", None),
            "output_device": getattr(sp, "output_device", None),
            "tts_voice": getattr(sp, "tts_voice", "af_heart"),
            "tts_speed": float(getattr(sp, "tts_speed", 1.0)),
            "tts_provider": _normalize_tts_provider(getattr(sp, "tts_provider", "builtin")),
            "tts_providers": list(_VALID_TTS_PROVIDERS),
            "piper_binary_path": str(getattr(sp, "piper_binary_path", "piper") or "piper"),
            "piper_model_path": str(getattr(sp, "piper_model_path", "") or ""),
            "cosyvoice_host": str(getattr(sp, "cosyvoice_host", "127.0.0.1") or "127.0.0.1"),
            "cosyvoice_port": cosy_port,
            "stt_model_size": model_size,
            "stt_device": getattr(sp, "stt_device", "cpu"),
            "stt_model_cached": is_whisper_model_cached(model_size),
            "stt_model_sizes": list(WHISPER_MODEL_SIZES),
            "stt_devices": list(WHISPER_DEVICES),
            "cuda_available": is_cuda_available(),
            "companion_voices": dict(getattr(sp, "companion_voices", {}) or {}),
        }

    def update_voice_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Updates and persists voice settings and applies them to any live VoicePipeline."""
        sp = self.cfg.speech
        # Validate before mutating so a bad request leaves the config untouched.
        dev = str(updates.get("stt_device") or "").strip().lower()
        if dev and dev not in ("cpu", "cuda"):
            raise ValueError(f"Unsupported stt_device '{dev}' (expected cpu or cuda)")

        tts_provider_val: Optional[str] = None
        raw_provider = updates.get("tts_provider")
        if raw_provider is not None and str(raw_provider).strip() != "":
            tts_provider_val = str(raw_provider).strip().lower()
            if tts_provider_val not in _VALID_TTS_PROVIDERS:
                raise ValueError(
                    f"Unsupported tts_provider '{tts_provider_val}' (expected one of {', '.join(_VALID_TTS_PROVIDERS)})"
                )

        cosy_host_val: Optional[str] = None
        if "cosyvoice_host" in updates and updates["cosyvoice_host"] is not None:
            raw_host = str(updates["cosyvoice_host"]).strip()
            if raw_host:
                norm_host = _normalize_loopback_host(raw_host)
                if norm_host not in _LOOPBACK_TTS_HOSTS:
                    raise ValueError(
                        f"CosyVoice host '{raw_host}' must be loopback (127.0.0.1, localhost, or ::1)"
                    )
                cosy_host_val = norm_host

        cosy_port_val: Optional[int] = None
        if "cosyvoice_port" in updates and updates["cosyvoice_port"] is not None:
            raw_port = updates["cosyvoice_port"]
            if isinstance(raw_port, bool):
                raise ValueError(f"Invalid cosyvoice_port '{raw_port}'")
            try:
                cosy_port_val = int(raw_port)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid cosyvoice_port '{raw_port}'") from exc
            if not (1 <= cosy_port_val <= 65535):
                raise ValueError(f"cosyvoice_port out of range: {cosy_port_val} (expected 1..65535)")

        if "input_device" in updates:
            val = updates["input_device"]
            sp.input_device = None if val in (None, "", -1) else int(val)
        if "output_device" in updates:
            val = updates["output_device"]
            sp.output_device = None if val in (None, "", -1) else int(val)
        if "tts_voice" in updates and updates["tts_voice"]:
            sp.tts_voice = str(updates["tts_voice"]).strip()
        if "tts_speed" in updates and updates["tts_speed"] is not None:
            sp.tts_speed = max(0.5, min(2.0, float(updates["tts_speed"])))
        if tts_provider_val is not None:
            sp.tts_provider = tts_provider_val
        if "piper_binary_path" in updates:
            sp.piper_binary_path = str(updates["piper_binary_path"] or "").strip() or "piper"
        if "piper_model_path" in updates:
            sp.piper_model_path = str(updates["piper_model_path"] or "").strip()
        if cosy_host_val is not None:
            sp.cosyvoice_host = cosy_host_val
        if cosy_port_val is not None:
            sp.cosyvoice_port = cosy_port_val
        if "stt_model_size" in updates and updates["stt_model_size"]:
            sp.stt_model_size = str(updates["stt_model_size"]).strip()
        if dev:
            sp.stt_device = dev
        if "companion_voices" in updates and isinstance(updates["companion_voices"], dict):
            merged = dict(getattr(sp, "companion_voices", {}) or {})
            for k, v in updates["companion_voices"].items():
                if v:
                    merged[str(k).lower()] = str(v).strip()
            sp.companion_voices = merged
        self._save_config()
        with self._get_v2_lock():
            self._voice_status_cache = None
            self._tts_registry = None
            self._speak_test_tts = None
            self._speak_test_tts_key = None

        vp = getattr(self, "_voice_pipeline", None)
        if vp is not None:
            if hasattr(vp, "capture") and vp.capture is not None:
                vp.capture.device = sp.input_device
            if hasattr(vp, "tts") and vp.tts is not None:
                vp.tts.voice = sp.tts_voice
                vp.tts.speed = sp.tts_speed
            # Whisper settings apply on the next lazy model load.
            from caelus.speech.stt import FasterWhisperSTT
            stt = getattr(vp, "stt", None)
            for eng in (stt, getattr(stt, "fallback_engine", None)):
                if isinstance(eng, FasterWhisperSTT) and (
                    eng.model_size != sp.stt_model_size or eng.device != sp.stt_device
                ):
                    eng.model_size = sp.stt_model_size
                    eng.device = sp.stt_device
                    eng.close()
        return self.get_voice_settings()

    async def speak_test(
        self,
        text: str = "Hello, this is a Caelus voice test.",
        voice: Optional[str] = None,
        speed: Optional[float] = None,
        output_device: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Synthesizes and plays a short test phrase on the configured output device."""
        from caelus.speech.tts import TextToSpeech
        sp = self.cfg.speech
        phrase = text or "Hello, this is a Caelus voice test."
        use_voice = (voice or sp.tts_voice or "af_heart").strip()
        use_speed = float(speed if speed is not None else sp.tts_speed)
        use_dev = output_device if output_device is not None else getattr(sp, "output_device", None)
        active_provider = _normalize_tts_provider(getattr(sp, "tts_provider", "builtin"))
        t0 = time.perf_counter()
        fallback_used = False
        fallback_detail = ""

        if active_provider != "builtin":
            registry = self._ensure_tts_registry()
            provider = registry.get_provider(active_provider)
            synth_voice = "" if (active_provider == "piper" and not use_voice.isdigit()) else use_voice
            if provider is not None and provider.is_available():
                try:
                    synth_res = await asyncio.to_thread(provider.synthesize, phrase, synth_voice, use_speed)
                    pcm_bytes, sample_rate = _decode_wav_to_int16(synth_res.audio_bytes)
                    if pcm_bytes:
                        import numpy as np
                        import sounddevice as sd
                        arr = np.frombuffer(pcm_bytes, dtype=np.int16)
                        await asyncio.to_thread(sd.play, arr, samplerate=sample_rate, device=use_dev, blocking=True)
                    return {
                        "ok": True,
                        "voice": use_voice,
                        "speed": use_speed,
                        "output_device": use_dev,
                        "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                        "provider_used": active_provider,
                        "fallback_used": False,
                        "detail": "",
                    }
                except Exception as exc:
                    fallback_used = True
                    fallback_detail = f"TTS provider '{active_provider}' failed ({exc}); fell back to built-in TTS."
                    logger.warning(fallback_detail)
            else:
                fallback_used = True
                fallback_detail = f"TTS provider '{active_provider}' is not available; fell back to built-in TTS."
                logger.warning(fallback_detail)

        model_path_cfg = getattr(sp, "tts_model_path", None)
        voices_path_cfg = getattr(sp, "tts_voices_path", None)
        sample_rate_cfg = getattr(sp, "tts_sample_rate", 24000)
        cache_key = (model_path_cfg, voices_path_cfg, sample_rate_cfg)
        with self._get_v2_lock():
            cached_tts = getattr(self, "_speak_test_tts", None)
            if cached_tts is not None and getattr(self, "_speak_test_tts_key", None) == cache_key:
                tts = cached_tts
                tts.voice = use_voice
                tts.speed = use_speed
            else:
                tts = TextToSpeech(
                    voice=use_voice,
                    speed=use_speed,
                    sample_rate=sample_rate_cfg,
                    model_path=model_path_cfg,
                    voices_path=voices_path_cfg,
                )
                self._speak_test_tts = tts
                self._speak_test_tts_key = cache_key
        chunks: List[bytes] = []
        async for ch in tts.synthesize_stream(phrase):
            if ch:
                chunks.append(ch)
        audio_bytes = b"".join(chunks)
        if audio_bytes:
            import numpy as np
            import sounddevice as sd
            arr = np.frombuffer(audio_bytes, dtype=np.int16)
            await asyncio.to_thread(sd.play, arr, samplerate=tts.sample_rate, device=use_dev, blocking=True)
        return {
            "ok": True,
            "voice": use_voice,
            "speed": use_speed,
            "output_device": use_dev,
            "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "provider_used": "builtin",
            "fallback_used": fallback_used,
            "detail": fallback_detail,
        }

    async def _run_ptt_capture(self, session_id: str) -> None:
        """Background PTT capture: listens (with level meter), transcribes, thinks, and speaks per-sentence."""
        from caelus.speech.sentence_splitter import SentenceSplitter
        from caelus.speech.voice_commands import VoiceCommandRouter, VoiceStopGuard

        vp = self._ensure_voice_pipeline()
        if hasattr(vp, "capture") and vp.capture is not None:
            vp.capture.device = getattr(self.cfg.speech, "input_device", None)
        stage = "listening"
        had_error = False
        t_turn0 = time.perf_counter()
        timings: Dict[str, float] = {}
        try:
            if hasattr(vp, "capture") and vp.capture is not None:
                vp.capture.on_level = lambda lvl: self._emit_event(
                    "voice_state", {"state": "listening", "level": round(float(lvl), 3), "session_id": session_id}
                )
            self._emit_event("voice_state", {"state": "listening", "level": 0.0, "session_id": session_id})

            # Listen until VAD/PTT stop, then emit transcribing right before STT
            t_cap0 = time.perf_counter()
            if hasattr(vp, "capture") and hasattr(vp, "stt") and hasattr(vp.capture, "start_recording"):
                vp.capture.start_recording()
                t_wait0 = time.monotonic()
                while self._ptt_active and (time.monotonic() - t_wait0) < 10.0:
                    await asyncio.sleep(0.02)
                pcm_bytes = vp.capture.stop_recording()
                timings["capture_ms"] = round((time.perf_counter() - t_cap0) * 1000.0, 2)
                stage = "transcribing"
                self._emit_event("voice_state", {"state": "transcribing", "session_id": session_id})
                t_stt0 = time.perf_counter()
                stt_prompt = None
                lex = getattr(vp, "lexicon", None)
                if lex is not None and hasattr(lex, "build_initial_prompt"):
                    try:
                        stt_prompt = lex.build_initial_prompt()
                    except Exception:
                        stt_prompt = None
                sr = getattr(vp.capture, "sample_rate", 16000)
                if stt_prompt:
                    try:
                        transcript = await vp.stt.transcribe(pcm_bytes, sample_rate=sr, initial_prompt=stt_prompt)
                    except TypeError:
                        transcript = await vp.stt.transcribe(pcm_bytes, sample_rate=sr)
                else:
                    transcript = await vp.stt.transcribe(pcm_bytes, sample_rate=sr)
                timings["stt_ms"] = round((time.perf_counter() - t_stt0) * 1000.0, 2)
            else:
                stage = "transcribing"
                self._emit_event("voice_state", {"state": "transcribing", "session_id": session_id})
                t_stt0 = time.perf_counter()
                transcript = await vp.listen_and_transcribe(timeout_sec=10.0)
                timings["stt_ms"] = round((time.perf_counter() - t_stt0) * 1000.0, 2)

            clean = (transcript or "").strip()
            if not clean:
                logger.warning("Voice PTT (%s): No speech detected in microphone recording. | timings=%s", stage, timings)
                self._emit_event(
                    "voice_state",
                    {"state": "idle", "note": "No speech detected in microphone recording.", "session_id": session_id},
                )
                return

            self._emit_event(
                "voice_transcript",
                {"transcript": clean, "session_id": session_id, "auto_sent": True},
            )
            effective_session_id = (
                f"voice-ptt:{self.active_companion_id}" if session_id == "voice-ptt" else session_id
            )
            stage = "thinking"
            self._emit_event("voice_state", {"state": "thinking", "transcript": clean, "session_id": session_id})

            if VoiceStopGuard.is_stop_phrase(clean):
                VoiceStopGuard.trigger_abort(self.user_sid, vp)
                self._emit_event("voice_state", {"state": "aborted", "session_id": session_id})
                return

            if self.firewall is not None:
                routed = await VoiceCommandRouter.try_execute(
                    clean,
                    firewall=self.firewall,
                    session_id=session_id,
                    role_id=self.active_role_id,
                )
                if routed is not None:
                    spoken_ack = f"Executed {routed['tool_name']}."
                    stage = "speaking"
                    self._emit_event("voice_state", {"state": "speaking", "session_id": session_id})
                    if hasattr(vp, "speak"):
                        await vp.speak(spoken_ack)
                    return

            splitter = SentenceSplitter(min_clause_words=4, sentences_only=False)
            if hasattr(vp, "set_companion_voice"):
                try:
                    vp.set_companion_voice(self.active_companion_id)
                except Exception:
                    pass
            logger.info(
                "Voice PTT turn: session=%s companion_id=%s voice=%s",
                effective_session_id,
                self.active_companion_id,
                self.get_active_voice_id(),
            )
            sp_cfg = getattr(self.cfg, "speech", None)
            active_provider = _normalize_tts_provider(getattr(sp_cfg, "tts_provider", "builtin"))
            use_voice = (self.get_active_voice_id() or str(getattr(sp_cfg, "tts_voice", "") or "")).strip()
            use_speed = float(getattr(sp_cfg, "tts_speed", 1.0))
            synth_voice = "" if (active_provider == "piper" and not use_voice.isdigit()) else use_voice
            speaking_started = False
            t_llm0 = time.perf_counter()
            can_stream_tts = hasattr(vp, "tts") and hasattr(vp, "enqueue_audio")
            enqueue_accepts_sr = can_stream_tts and _callable_accepts_kwarg(vp.enqueue_audio, "sample_rate")

            async def _enqueue_pcm(pcm: bytes, sr: Optional[int] = None) -> None:
                if sr is not None and enqueue_accepts_sr:
                    await vp.enqueue_audio(pcm, sample_rate=sr)
                else:
                    await vp.enqueue_audio(pcm)

            async def _speak_sentence(sentence_text: str) -> None:
                nonlocal speaking_started, stage
                cleaned = sentence_text.strip()
                if not cleaned:
                    return
                if not speaking_started:
                    speaking_started = True
                    stage = "speaking"
                    timings["llm_first_sentence_ms"] = round((time.perf_counter() - t_llm0) * 1000.0, 2)
                    self._emit_event("voice_state", {"state": "speaking", "session_id": session_id})
                t_tts0 = time.perf_counter()
                if active_provider != "builtin" and can_stream_tts:
                    from caelus.speech.tts import sanitize_for_speech
                    spoken_text = sanitize_for_speech(cleaned)
                    if not spoken_text:
                        return
                    try:
                        provider = self._ensure_tts_registry().get_provider(active_provider)
                        if provider is not None and provider.is_available():
                            synth_res = await asyncio.to_thread(provider.synthesize, spoken_text, synth_voice, use_speed)
                            pcm_bytes, sample_rate = _decode_wav_to_int16(synth_res.audio_bytes)
                            if pcm_bytes:
                                if "tts_first_chunk_ms" not in timings:
                                    timings["tts_first_chunk_ms"] = round((time.perf_counter() - t_tts0) * 1000.0, 2)
                                await _enqueue_pcm(pcm_bytes, sample_rate)
                            return
                        logger.warning(
                            "TTS provider '%s' unavailable in PTT; falling back to built-in TTS.",
                            active_provider,
                        )
                    except Exception as exc:
                        logger.warning(
                            "TTS provider '%s' failed in PTT (%s); falling back to built-in TTS.",
                            active_provider,
                            exc,
                        )
                if can_stream_tts:
                    async for audio_chunk in vp.tts.synthesize_stream(cleaned):
                        if audio_chunk:
                            if "tts_first_chunk_ms" not in timings:
                                timings["tts_first_chunk_ms"] = round((time.perf_counter() - t_tts0) * 1000.0, 2)
                            await _enqueue_pcm(audio_chunk)
                elif hasattr(vp, "speak"):
                    from caelus.speech.tts import sanitize_for_speech
                    spoken = sanitize_for_speech(cleaned)
                    if spoken:
                        await vp.speak(spoken)

            tts_queue: asyncio.Queue[Optional[str]] = asyncio.Queue(maxsize=32)

            async def _tts_worker() -> None:
                while True:
                    queued = await tts_queue.get()
                    try:
                        if queued is None:
                            return
                        await _speak_sentence(queued)
                    finally:
                        tts_queue.task_done()

            dispatch_kwargs: Dict[str, Any] = {"session_id": effective_session_id, "prompt": clean}
            if _callable_accepts_kwarg(self.dispatch_turn, "chat_mode"):
                dispatch_kwargs["chat_mode"] = "chat"

            tts_task: asyncio.Task[None] = asyncio.create_task(_tts_worker())
            try:
                reply_parts: List[str] = []
                final_text_fallback = ""
                async for evt in self.dispatch_turn(**dispatch_kwargs):
                    chunk = getattr(evt, "text", None) or ""
                    if chunk:
                        reply_parts.append(str(chunk))
                        for sent in splitter.feed(str(chunk)):
                            if sent.strip() and not tts_task.done():
                                await tts_queue.put(sent)
                    elif getattr(evt, "final_text", None) and not reply_parts:
                        final_text_fallback = str(evt.final_text)
                        for sent in splitter.feed(final_text_fallback):
                            if sent.strip() and not tts_task.done():
                                await tts_queue.put(sent)

                full_reply = ("".join(reply_parts) or final_text_fallback).strip()
                if full_reply:
                    self._emit_event(
                        "voice_reply",
                        {"session_id": session_id, "transcript": clean, "reply": full_reply, "done": True},
                    )

                for sent in splitter.flush():
                    if sent.strip() and not tts_task.done():
                        await tts_queue.put(sent)
                if not tts_task.done():
                    await tts_queue.put(None)
                await tts_task
                if can_stream_tts and hasattr(vp, "wait_for_playback"):
                    await vp.wait_for_playback()
            finally:
                if not tts_task.done():
                    tts_task.cancel()
                    try:
                        await tts_task
                    except asyncio.CancelledError:
                        pass
            timings["total_ms"] = round((time.perf_counter() - t_turn0) * 1000.0, 2)
            self._last_voice_timings = dict(timings)
            logger.info("Voice PTT turn completed: %s", timings)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            had_error = True
            logger.error("PTT voice error at stage '%s': %s | timings=%s", stage, exc, timings, exc_info=True)
            self._emit_event(
                "voice_state",
                {"state": "error", "stage": stage, "error": str(exc), "session_id": session_id},
            )
        finally:
            self._ptt_active = False
            if not had_error:
                self._emit_event("voice_state", {"state": "idle", "session_id": session_id})

    async def capture_screen_context(self, monitor_index: int = 0) -> Dict[str, Any]:
        """Captures non-CAELUS screen context (UIA + OCR + SoM PNG data URL) for 'Look at My Screen'."""
        if self.quarantine_mode:
            raise PermissionDeniedError("Screen context capture is disabled while Core Quarantine Mode is active.")
        import base64
        import tempfile
        from caelus.tools.ocr import WindowsOcrEngine
        from caelus.tools.som_grounding import SomGroundingEngine
        from caelus.tools.uia import uia_inspect_window
        from caelus.tools.vision_capture import capture_screen

        def _capture() -> Dict[str, Any]:
            excluded = (
                self.firewall.get_excluded_apps()
                if (self.firewall is not None and hasattr(self.firewall, "get_excluded_apps"))
                else []
            )
            try:
                cap = capture_screen(int(monitor_index), excluded_apps=excluded)
            except TypeError:
                cap = capture_screen(int(monitor_index))
            b64 = cap.get("image_base64") or ""
            if not b64:
                data_url = str(cap.get("_multimodal_image_url") or "")
                if "," in data_url:
                    b64 = data_url.split(",", 1)[1]
            png_bytes = base64.b64decode(b64)
            try:
                raw_uia = uia_inspect_window(max_elements=25, excluded_apps=excluded)
            except TypeError:
                raw_uia = uia_inspect_window(max_elements=25)
            if isinstance(raw_uia, str):
                try:
                    uia_res = json.loads(raw_uia)
                except Exception:
                    uia_res = {}
            elif isinstance(raw_uia, dict):
                uia_res = raw_uia
            else:
                uia_res = {}
            if not isinstance(uia_res, dict):
                uia_res = {}
            uia_els = uia_res.get("elements") or []
            ocr = WindowsOcrEngine()
            ocr_boxes: List[Dict[str, Any]] = []
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tf.write(png_bytes)
                tmp_path = Path(tf.name)
            try:
                ocr_boxes = ocr.extract_boxes_from_image(tmp_path)
            finally:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
            som_engine = getattr(self, "_ui_som_engine", None)
            if som_engine is None:
                som_engine = SomGroundingEngine()
                self._ui_som_engine = som_engine
            transform = cap.get("transform") or {}
            som = som_engine.annotate(
                png_bytes,
                uia_elements=uia_els,
                ocr_boxes=ocr_boxes,
                max_marks=30,
                origin_x=int(transform.get("origin_x", cap.get("origin_x", 0))),
                origin_y=int(transform.get("origin_y", cap.get("origin_y", 0))),
            )
            win_title = str(uia_res.get("window_title") or "Active Screen")
            summary = f"Window: {win_title} ({len(som.marks)} SoM marks, {len(ocr_boxes)} OCR lines)"
            out_data_url = som.image_data_url
            out_w, out_h = som.width, som.height
            try:
                import io
                from PIL import Image

                if out_data_url.startswith("data:image/") and ";base64," in out_data_url:
                    raw_img_bytes = base64.b64decode(out_data_url.split(";base64,", 1)[1])
                    with Image.open(io.BytesIO(raw_img_bytes)) as im:
                        if max(im.size) > 1024:
                            im_copy = im.convert("RGB")
                            im_copy.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                            buf = io.BytesIO()
                            im_copy.save(buf, format="JPEG", quality=82, optimize=True)
                            out_data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                            out_w, out_h = im_copy.size
            except Exception as img_err:
                logger.debug("Screen context downscale skipped: %s", img_err)
            return {
                "window_title": win_title,
                "summary": summary,
                "image_data_url": out_data_url,
                "marks": {str(k): v for k, v in som.marks.items()},
                "width": som.width,
                "height": som.height,
                "context_hint": _estimate_screen_context_hint(
                    out_w,
                    out_h,
                    len(ocr_boxes),
                    len(som.marks),
                    getattr(getattr(self.cfg, "inference", None), "num_ctx", 4096),
                ),
            }

        return await asyncio.to_thread(_capture)

    def _on_ptt_task_done(self, task: asyncio.Task[Any]) -> None:
        """Logs unexpected failures and clears stale `_ptt_task` state after background completion."""
        if getattr(self, "_ptt_task", None) is task:
            self._ptt_task = None
            self._ptt_session_id = None
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("Background PTT task failed: %s", exc, exc_info=exc)

    async def _cancel_ptt_task(self, reason: str, timeout: float = _VOICE_STOP_CANCEL_TIMEOUT_SEC) -> None:
        """Cancels any active voice turn token and awaits `_ptt_task` teardown within `timeout`."""
        sid = getattr(self, "_ptt_session_id", None)
        if sid:
            self.cancel_active_turn(sid, reason=reason)
        task = getattr(self, "_ptt_task", None)
        if task is not None and not task.done():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=timeout)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            except Exception as exc:
                logger.debug("PTT task cancel await error: %s", exc)
        if getattr(self, "_ptt_task", None) is task:
            self._ptt_task = None
            self._ptt_session_id = None

    async def voice_ptt_start(self, session_id: str = "voice-ptt") -> Dict[str, Any]:
        """Begins a Push-to-Talk voice capture / turn, cancelling any prior in-flight PTT turn."""
        if getattr(self, "_ptt_active", False):
            return {"status": "already_active"}
        prev_task = getattr(self, "_ptt_task", None)
        if prev_task is not None and not prev_task.done():
            await self._cancel_ptt_task(reason="Interrupted by new voice PTT turn")
            if getattr(self, "_ptt_active", False):
                return {"status": "already_active"}
        self._ptt_active = True
        self._ptt_session_id = (
            f"voice-ptt:{self.active_companion_id}" if session_id == "voice-ptt" else session_id
        )
        vp = self._ensure_voice_pipeline()
        vp._interrupted = False
        try:
            await vp.stop_playback()
        except Exception:
            pass
        self._emit_event("voice_state", {"state": "listening", "session_id": session_id})
        task = asyncio.create_task(self._run_ptt_capture(session_id))
        self._ptt_task = task
        task.add_done_callback(self._on_ptt_task_done)
        return {"status": "listening", "session_id": session_id}

    async def voice_ptt_stop(self) -> Dict[str, Any]:
        """Ends active Push-to-Talk capture without cancelling an in-flight voice turn."""
        self._ptt_active = False
        vp = getattr(self, "_voice_pipeline", None)
        task = getattr(self, "_ptt_task", None)
        if vp is not None and (task is None or task.done()):
            capture = getattr(vp, "capture", None)
            if capture is not None and hasattr(capture, "stop_and_flush"):
                try:
                    capture.stop_and_flush()
                except Exception as exc:
                    logger.debug("voice_ptt_stop capture flush error: %s", exc)
        if task is not None and not task.done():
            done, _ = await asyncio.wait({task}, timeout=_PTT_STOP_GRACE_SEC)
            if not done:
                return {"status": "processing"}
            try:
                task.result()
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                logger.debug("voice_ptt_stop task await error: %s", exc)
        if getattr(self, "_ptt_task", None) is task:
            self._ptt_task = None
            self._ptt_session_id = None
        if vp is not None and task is None:
            try:
                res = vp.interrupt()
                if asyncio.iscoroutine(res):
                    await res
                await vp.stop_playback()
            except Exception as exc:
                logger.debug("voice_ptt_stop playback halt error: %s", exc)
        self._emit_event("voice_state", {"state": "idle"})
        return {"status": "idle"}

    async def voice_speak(self, text: str) -> Dict[str, Any]:
        """Synthesizes and plays text through the configured voice pipeline."""
        clean = (text or "").strip()
        if not clean:
            return {"spoken": False}
        sp = getattr(self.cfg, "speech", None)
        active_provider = _normalize_tts_provider(getattr(sp, "tts_provider", "builtin"))
        if active_provider != "builtin":
            registry = self._ensure_tts_registry()
            provider = registry.get_provider(active_provider)
            use_voice = str(getattr(sp, "tts_voice", "") or "").strip()
            use_speed = float(getattr(sp, "tts_speed", 1.0))
            use_dev = getattr(sp, "output_device", None)
            synth_voice = "" if (active_provider == "piper" and not use_voice.isdigit()) else use_voice
            if provider is not None and provider.is_available():
                try:
                    synth_res = await asyncio.to_thread(provider.synthesize, clean, synth_voice, use_speed)
                    pcm_bytes, sample_rate = _decode_wav_to_int16(synth_res.audio_bytes)
                    if pcm_bytes:
                        import numpy as np
                        import sounddevice as sd
                        arr = np.frombuffer(pcm_bytes, dtype=np.int16)
                        await asyncio.to_thread(sd.play, arr, samplerate=sample_rate, device=use_dev, blocking=True)
                    return {"spoken": True, "provider_used": active_provider, "fallback_used": False}
                except Exception as exc:
                    logger.warning(
                        "TTS provider '%s' failed in voice_speak (%s); falling back to built-in TTS.",
                        active_provider,
                        exc,
                    )
            else:
                logger.warning(
                    "TTS provider '%s' unavailable in voice_speak; falling back to built-in TTS.",
                    active_provider,
                )
        vp = self._ensure_voice_pipeline()
        async for chunk in vp.tts.synthesize_stream(clean):
            if chunk:
                await vp.enqueue_audio(chunk)
        await vp.wait_for_playback()
        return {"spoken": True}

    async def voice_listen_once(self, session_id: str = "voice-ptt", timeout_sec: float = 10.0) -> Dict[str, Any]:
        """Captures one utterance via microphone VAD and returns its transcript."""
        vp = self._ensure_voice_pipeline()
        self._emit_event("voice_state", {"state": "listening", "session_id": session_id})
        try:
            transcript = await vp.listen_and_transcribe(timeout_sec=timeout_sec)
        finally:
            self._emit_event("voice_state", {"state": "idle", "session_id": session_id})
        return {"transcript": transcript or "", "session_id": session_id}

    async def voice_stop(self) -> Dict[str, Any]:
        """Interrupts any active voice capture, LLM turn, synthesis, or playback immediately."""
        self._ptt_active = False
        vp = getattr(self, "_voice_pipeline", None)
        if vp is not None:
            capture = getattr(vp, "capture", None)
            if capture is not None and hasattr(capture, "stop_and_flush"):
                try:
                    capture.stop_and_flush()
                except Exception as exc:
                    logger.debug("voice_stop capture flush error: %s", exc)
            try:
                res = vp.interrupt()
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:
                logger.debug("voice_stop interrupt error: %s", exc)
            if hasattr(vp, "stop_playback"):
                try:
                    await vp.stop_playback()
                except Exception as exc:
                    logger.debug("voice_stop playback halt error: %s", exc)
        if not getattr(self, "_ptt_session_id", None):
            self.cancel_active_turn(f"voice-ptt:{self.active_companion_id}", reason="Voice stopped by user")
        await self._cancel_ptt_task(reason="Voice stopped by user")
        self._emit_event("voice_state", {"state": "idle"})
        return {"status": "idle"}

    def export_diagnostics(self, output_path: Optional[str] = None) -> Dict[str, Any]:
        """Creates a secret-scrubbed diagnostics zip bundle (logs, health, security, manifest)."""
        import platform
        import zipfile
        from caelus import __version__
        from caelus.security.log_scrubber import scrub_secrets_from_string

        diag_dir = Path(self.cfg.data_dir) / "diagnostics"
        diag_dir.mkdir(parents=True, exist_ok=True)
        ts = time.strftime("%Y%m%d_%H%M%S")
        dest = Path(output_path).expanduser().resolve() if output_path else (diag_dir / f"caelus-diag-{ts}.zip")
        dest.parent.mkdir(parents=True, exist_ok=True)

        manifest = {
            "schema_version": "1.0",
            "caelus_version": __version__,
            "exported_at": time.time(),
            "platform": platform.platform(),
            "safe_mode": self.safe_mode,
        }
        health = self.health_check()
        security = self.get_security_telemetry(limit=50)

        files_included: List[str] = ["manifest.json", "health.json", "security.json"]
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))
            zf.writestr("health.json", json.dumps(health, indent=2, default=str))
            zf.writestr("security.json", json.dumps(security, indent=2, default=str))

            logs_dir = Path(self.cfg.data_dir) / "logs"
            if logs_dir.is_dir():
                for log_file in sorted(logs_dir.glob("*.log*")):
                    if log_file.is_file():
                        try:
                            raw = log_file.read_text(encoding="utf-8", errors="replace")
                            scrubbed = scrub_secrets_from_string(raw[-200_000:])
                            arcname = f"logs/{log_file.name}"
                            zf.writestr(arcname, scrubbed)
                            files_included.append(arcname)
                        except OSError:
                            continue

        return {
            "path": str(dest),
            "files": files_included,
            "size_bytes": dest.stat().st_size if dest.exists() else 0,
        }

    # ── Phase 6: Proactive Intelligence, MCP Host & GraphRAG ────────────

    def list_proactive_rules(self, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
        if self.task_storage is None:
            return []
        return self.task_storage.list_proactive_rules(enabled_only=enabled_only)

    def create_proactive_rule(
        self,
        *,
        name: str,
        trigger_type: str,
        trigger_spec: Optional[Dict[str, Any]] = None,
        action_type: str = "notify",
        action_spec: Optional[Dict[str, Any]] = None,
        autonomy_level: int = 2,
        permission_tier: int = 1,
        user_signed: bool = False,
        enabled: bool = True,
    ) -> Dict[str, Any]:
        if self.task_storage is None:
            raise CaelusError("TaskStorage unavailable for proactive rules.")
        return self.task_storage.create_proactive_rule(
            name=name,
            trigger_type=trigger_type,
            trigger_spec=trigger_spec,
            action_type=action_type,
            action_spec=action_spec,
            autonomy_level=autonomy_level,
            permission_tier=permission_tier,
            user_signed=user_signed,
            enabled=enabled,
        )

    def set_proactive_rule_enabled(self, rule_id: str, enabled: bool) -> bool:
        if self.task_storage is None:
            return False
        return self.task_storage.set_proactive_rule_enabled(rule_id, enabled)

    def delete_proactive_rule(self, rule_id: str) -> bool:
        if self.task_storage is None:
            return False
        return self.task_storage.delete_proactive_rule(rule_id)

    def list_proactive_notifications(self, limit: int = 50, status: Optional[str] = None) -> List[Dict[str, Any]]:
        if self.task_storage is None:
            return []
        return self.task_storage.list_proactive_notifications(limit=limit, status=status)

    def ack_proactive_notification(self, notification_id: str, status: str = "read") -> bool:
        if self.task_storage is None:
            return False
        return self.task_storage.update_proactive_notification_status(notification_id, status=status)

    async def trigger_proactive_tick(self, *, force: bool = False) -> Dict[str, Any]:
        if self.proactive_engine is None:
            return {"yielded": True, "reason": "proactive_engine_unavailable", "evaluated": 0, "results": []}
        return await self.proactive_engine.run_tick(force=force)

    def list_mcp_servers(self) -> List[Dict[str, Any]]:
        host = self.mcp_host or (self.firewall.executor.get_mcp_host() if self.firewall else None)
        if host is None:
            return []
        return host.list_servers()

    def list_mcp_tools(self) -> List[Dict[str, Any]]:
        host = self.mcp_host or (self.firewall.executor.get_mcp_host() if self.firewall else None)
        if host is None:
            return []
        return host.list_tools()

    async def connect_mcp_server(self, server_data: Dict[str, Any]) -> Dict[str, Any]:
        if self.quarantine_mode:
            raise PermissionDeniedError("Cannot connect MCP servers while Core Quarantine Mode is active.")
        from caelus.config import McpServerConfig
        srv_cfg = McpServerConfig(**server_data)
        host = self.mcp_host or (self.firewall.executor.get_mcp_host() if self.firewall else None)
        if host is None:
            raise CaelusError("MCP host manager unavailable.")
        self.mcp_host = host
        specs = await host.connect_server(srv_cfg)
        await self.event_bus.publish("mcp.server_connected", {"name": srv_cfg.name, "tools": len(specs)}, source="core")
        return {
            "name": srv_cfg.name,
            "connected": True,
            "tools": [s.to_dict() for s in specs],
        }

    async def disconnect_mcp_server(self, name: str) -> Dict[str, Any]:
        host = self.mcp_host or (self.firewall.executor.get_mcp_host() if self.firewall else None)
        if host is None:
            return {"name": name, "disconnected": False}
        ok = await host.disconnect_server(name)
        return {"name": name, "disconnected": ok}

    async def query_knowledge_graph(self, query: str, max_hops: int = 2, limit: int = 12) -> Dict[str, Any]:
        if self.graph_rag is None:
            return {"query": query, "entities": [], "edges": [], "evidence": [], "summary": ""}
        res = await self.graph_rag.retrieve_with_graph(query, limit=limit, graph_depth=max_hops)
        if isinstance(res, dict):
            return res
        nodes = list(getattr(res, "nodes", None) or [])
        raw_edges = list(getattr(res, "edges", None) or [])
        memories = list(getattr(res, "memories", None) or [])
        evidence = [getattr(m, "content", str(m)) for m in memories]
        entities = nodes if nodes else [
            {"id": e.get("source") or e.get("source_id", "")}
            for e in raw_edges
            if isinstance(e, dict)
        ]
        edges = [
            {
                "source": e.get("source") if e.get("source") is not None else e.get("source_id"),
                "target": e.get("target") if e.get("target") is not None else e.get("target_id"),
                "relation": e.get("relation"),
            }
            for e in raw_edges
            if isinstance(e, dict)
        ]
        summary = getattr(res, "formatted_context", None) or ""
        warming = self._warmup_state.get("obsidian") == "warming" or self._warmup_state.get("embeddings") == "warming"
        return {
            "status": "warming_up" if warming else "ready",
            "warming_up": warming,
            "query": query,
            "entities": entities,
            "edges": edges,
            "evidence": evidence,
            "summary": summary,
        }

    def list_procedural_skills(self, limit: int = 50) -> List[Dict[str, Any]]:
        if self.procedural_store is None:
            return []
        return [s.to_dict() for s in self.procedural_store.list_skills(limit=limit)]

    async def replay_procedural_skill(self, skill_id: str, session_id: str = "procedural-ui") -> Dict[str, Any]:
        if self.quarantine_mode:
            raise PermissionDeniedError("Cannot replay procedural skills while Core Quarantine Mode is active.")
        if self.procedural_store is None or self.firewall is None:
            raise CaelusError("ProceduralSkillStore or ExecutionFirewall unavailable.")
        steps_out = await self.procedural_store.replay_skill(
            skill_id,
            firewall=self.firewall,
            session_id=session_id,
            role_id=self.active_role_id,
        )
        return {"skill_id": skill_id, "replayed_steps": len(steps_out), "results": steps_out}

    def list_learnings(self, kind: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        if self.learnings_ledger is None:
            return []
        return [e.to_dict() for e in self.learnings_ledger.list_learnings(kind=kind, limit=limit)]

    def export_trajectories(self, limit: int = 50) -> Dict[str, Any]:
        return {
            "skills": self.procedural_store.export_trajectories(limit=limit) if self.procedural_store is not None else [],
            "learnings": self.learnings_ledger.export_trajectories(limit=limit) if self.learnings_ledger is not None else [],
        }

    def get_telegram_settings(self) -> Dict[str, Any]:
        from caelus.core.messaging_bridge import load_telegram_bot_token

        msg_cfg = getattr(self.cfg, "messaging", None)
        return {
            "telegram_enabled": bool(getattr(msg_cfg, "telegram_enabled", False)),
            "allowed_chat_ids": list(getattr(msg_cfg, "allowed_chat_ids", []) or []),
            "token_configured": bool(load_telegram_bot_token()),
            "running": bool(self.telegram_bridge is not None and getattr(self.telegram_bridge, "_running", False)),
        }

    async def update_telegram_settings(
        self,
        *,
        telegram_enabled: Optional[bool] = None,
        allowed_chat_ids: Optional[List[int]] = None,
        bot_token: Optional[str] = None,
    ) -> Dict[str, Any]:
        from caelus.config import MessagingBridgeConfig, delete_api_key, set_api_key

        msg_cfg = getattr(self.cfg, "messaging", None) or MessagingBridgeConfig()
        if telegram_enabled is not None:
            msg_cfg.telegram_enabled = bool(telegram_enabled)
        if allowed_chat_ids is not None:
            msg_cfg.allowed_chat_ids = [int(x) for x in allowed_chat_ids if isinstance(x, int) and x > 0]
        self.cfg.messaging = msg_cfg

        if bot_token is not None:
            clean_tok = bot_token.strip()
            if clean_tok:
                set_api_key("telegram_bot", clean_tok)
            else:
                delete_api_key("telegram_bot")

        cfg_path = Path(self.cfg.data_dir) / "config.json"
        try:
            self.cfg.save_to_file(cfg_path)
        except Exception as exc:
            logger.debug("Failed to persist telegram config: %s", exc)

        if self.telegram_bridge is not None:
            await self.telegram_bridge.stop()
            self.telegram_bridge = None
        if msg_cfg.telegram_enabled and not self.safe_mode:
            from caelus.core.messaging_bridge import TelegramBridge
            self.telegram_bridge = TelegramBridge(self, msg_cfg)
            self.telegram_bridge.start()
            self._ensure_telegram_approval_handler()

        return self.get_telegram_settings()

    def _ensure_ambient_store(self) -> Any:
        """Lazily opens AmbientTimelineStore at data_dir/ambient_timeline.db (thread-safe)."""
        with self._get_v2_lock():
            if self._ambient_store is None:
                from caelus.memory.ambient_timeline import AmbientPrivacyFilter, AmbientTimelineStore

                dc = getattr(self.cfg, "desktop_control", None)
                excluded = getattr(dc, "excluded_apps", None) if dc is not None else None
                pf = AmbientPrivacyFilter(excluded_apps=excluded)
                self._ambient_store = AmbientTimelineStore(
                    db_path=Path(self.cfg.data_dir) / "ambient_timeline.db",
                    privacy_filter=pf,
                )
            return self._ambient_store

    def query_ambient(
        self,
        query: str = "",
        limit: int = 10,
        app_filter: Optional[str] = None,
        since_hours: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Queries the lazy-initialized privacy-filtered ambient timeline."""
        from dataclasses import asdict

        capped_limit = max(1, min(int(limit), 100))
        with self._get_v2_lock():
            store = self._ambient_store
        if store is None:
            store = self._ensure_ambient_store()
        with self._get_v2_lock():
            events = store.search(
                query=query,
                limit=capped_limit,
                app_filter=app_filter,
                since_hours=since_hours,
            )
        return {"events": [asdict(ev) for ev in events], "count": len(events)}

    def discover_workflows(
        self,
        min_occurrences: int = 3,
        since_hours: float = 168.0,
    ) -> Dict[str, Any]:
        """Mines recurring multi-step workflows from recent ambient timeline events."""
        from dataclasses import asdict

        store = self._ensure_ambient_store()
        with self._get_v2_lock():
            if self._workflow_miner is None:
                from caelus.memory.workflow_miner import WorkflowMiner

                self._workflow_miner = WorkflowMiner()
            miner = self._workflow_miner
            events = store.recent(limit=500, since_hours=since_hours)
        suggestions = miner.discover(
            events,
            min_occurrences=max(1, int(min_occurrences)),
        )
        return {"suggestions": [asdict(s) for s in suggestions], "count": len(suggestions)}

    def _ensure_tts_registry(self) -> Any:
        """Lazily builds and caches TTSProviderRegistry using dedicated SpeechConfig fields."""
        with self._get_v2_lock():
            if getattr(self, "_tts_registry", None) is None:
                from caelus.speech.tts_providers import (
                    BuiltinTTSProvider,
                    CosyVoiceTTSProvider,
                    PiperTTSProvider,
                    TTSProviderRegistry,
                )

                sp = getattr(self.cfg, "speech", None)
                piper_bin = str(getattr(sp, "piper_binary_path", "piper") or "piper")
                piper_model = str(getattr(sp, "piper_model_path", "") or "")
                raw_host = str(getattr(sp, "cosyvoice_host", "127.0.0.1") or "127.0.0.1")
                raw_port = getattr(sp, "cosyvoice_port", 50000)
                try:
                    cosy_port = int(raw_port) if raw_port is not None and not isinstance(raw_port, bool) else 50000
                    cosy_provider = CosyVoiceTTSProvider(host=raw_host, port=cosy_port)
                except Exception as exc:
                    logger.warning(
                        "Invalid CosyVoice config (%r:%r): %s; using loopback defaults.",
                        raw_host,
                        raw_port,
                        exc,
                    )
                    cosy_provider = CosyVoiceTTSProvider()
                self._tts_registry = TTSProviderRegistry(
                    providers=[
                        BuiltinTTSProvider(),
                        PiperTTSProvider(binary_path=piper_bin, model_path=piper_model),
                        cosy_provider,
                    ]
                )
            return self._tts_registry

    def list_tts_providers(self) -> Dict[str, Any]:
        """Lists availability of pluggable TTS backends via lazy TTSProviderRegistry."""
        registry = self._ensure_tts_registry()
        sp = getattr(self.cfg, "speech", None)
        active_provider = _normalize_tts_provider(getattr(sp, "tts_provider", "builtin"))
        return {
            "providers": registry.list_providers(),
            "active_provider": active_provider,
        }

    def _models_dir(self) -> Path:
        data_dir = getattr(getattr(self, "cfg", None), "data_dir", None)
        return (Path(data_dir) / "models") if data_dir else (Path.home() / ".caelus" / "models")

    def list_voice_packs(self) -> Dict[str, Any]:
        """Lists opt-in voice packs and their live installation status."""
        from caelus.speech import voice_packs

        cosy_avail = False
        try:
            registry = self._ensure_tts_registry()
            cosy = registry.get_provider("cosyvoice")
            if cosy is not None and hasattr(cosy, "is_available"):
                cosy_avail = bool(cosy.is_available())
        except Exception as exc:
            logger.debug("Could not probe CosyVoice availability: %s", exc)
        sp = getattr(self.cfg, "speech", None)
        active_provider = _normalize_tts_provider(getattr(sp, "tts_provider", "builtin"))
        models_dir = self._models_dir()
        packs = voice_packs.list_voice_packs(
            models_dir,
            cfg_speech=sp,
            cosyvoice_available=cosy_avail,
        )
        return {
            "packs": packs,
            "active_provider": active_provider,
            "models_dir": str(models_dir),
        }

    async def install_voice_pack(
        self,
        pack_id: str,
        activate: bool = True,
        progress_cb: Optional[Callable[[Dict[str, Any]], None]] = None,
        *,
        transport: Any = None,
    ) -> Dict[str, Any]:
        """Downloads and installs an opt-in voice pack, persisting paths into SpeechConfig."""
        from caelus.speech import voice_packs

        with self._get_v2_lock():
            if getattr(self, "_voice_pack_installing", False):
                raise RuntimeError("A voice pack installation is already in progress.")
            self._voice_pack_installing = True

        try:
            install_res = await voice_packs.install_voice_pack(
                pack_id,
                self._models_dir(),
                progress_cb=progress_cb,
                transport=transport,
            )
            sp = getattr(self.cfg, "speech", None)
            paths = install_res.get("paths") or {}
            clean_id = install_res["pack_id"]
            if sp is not None:
                if clean_id == "kokoro_neural":
                    if paths.get("tts_model_path"):
                        sp.tts_model_path = paths["tts_model_path"]
                    if paths.get("tts_voices_path"):
                        sp.tts_voices_path = paths["tts_voices_path"]
                    if activate:
                        sp.tts_provider = "builtin"
                elif clean_id == "piper_en_us":
                    if paths.get("piper_binary_path"):
                        sp.piper_binary_path = paths["piper_binary_path"]
                    if paths.get("piper_model_path"):
                        sp.piper_model_path = paths["piper_model_path"]
                    if activate:
                        sp.tts_provider = "piper"
            self._save_config()
            with self._get_v2_lock():
                self._voice_status_cache = None
                self._tts_registry = None
                self._speak_test_tts = None
                self._speak_test_tts_key = None
            return {
                "pack_id": clean_id,
                "status": "installed",
                "provider": install_res["provider"],
                "paths": paths,
                "voice_settings": self.get_voice_settings(),
                "packs": self.list_voice_packs()["packs"],
                "providers": self.list_tts_providers()["providers"],
            }
        finally:
            with self._get_v2_lock():
                self._voice_pack_installing = False

    def evaluate_os_event(
        self,
        kind: str,
        source_app: str,
        window_title: str = "",
        summary: str = "",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Evaluates a privacy-gated OS event against lazy EventTriggerEngine rules."""
        from dataclasses import asdict
        from caelus.automation.event_triggers import EventTriggerEngine, OSEvent

        with self._get_v2_lock():
            if self._event_trigger_engine is None:
                from caelus.memory.ambient_timeline import AmbientPrivacyFilter

                dc = getattr(self.cfg, "desktop_control", None)
                excluded = getattr(dc, "excluded_apps", None) if dc is not None else None
                pf = AmbientPrivacyFilter(excluded_apps=excluded)

                def _on_trigger(action: Any) -> None:
                    logger.info(
                        "OS trigger fired: rule=%s companion=%s role=%s",
                        getattr(action, "rule_id", ""),
                        getattr(action, "companion_id", ""),
                        getattr(action, "role_id", ""),
                    )
                    self._emit_event("os_trigger", asdict(action))

                self._event_trigger_engine = EventTriggerEngine(
                    privacy_filter=pf,
                    on_trigger=_on_trigger,
                )
            engine = self._event_trigger_engine
        event = OSEvent(
            kind=str(kind or ""),
            source_app=str(source_app or ""),
            window_title=str(window_title or ""),
            summary=str(summary or ""),
            payload=dict(payload) if isinstance(payload, dict) else {},
        )
        actions = engine.evaluate(event)
        return {"actions": [asdict(a) for a in actions], "count": len(actions)}
