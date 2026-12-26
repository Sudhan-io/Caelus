"""Unified agent cognitive loop orchestrator service.

Extracts multi-turn tool calling, streaming chunk delta reassembly,
tool response formatting, deduplication, error dispatching, cancellation token handling,
turn state reporting, and loop termination into an uncoupled domain service emitting pure TurnEvents.
"""

from __future__ import annotations

import ast
import asyncio
from enum import Enum
import inspect
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, List, Optional, Tuple, Union

from caelus.gateway.router import ModelGateway
from caelus.memory.context_compactor import (
    ContextCompactor,
    estimate_history_tokens,
    estimate_tools_tokens,
)
from caelus.protocols import ContextWindowExceededError, PermissionDeniedError
from caelus.security.firewall import ExecutionFirewall
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.types import ChatChunk, ChatMessage, PermissionTier, Role, ToolCall

logger = logging.getLogger(__name__)

_SECRET_PATTERNS = [
    re.compile(r"sk-[a-zA-Z0-9_\-]{16,}", re.IGNORECASE),
    re.compile(r"bearer\s+[a-zA-Z0-9_\-\.]{16,}", re.IGNORECASE),
    re.compile(r"gh[pousr]_[a-zA-Z0-9]{36}", re.IGNORECASE),
    re.compile(r"(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[^\s'\"]+['\"]?", re.IGNORECASE),
]

_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9_.\s-]+", re.IGNORECASE),
    re.compile(r"[\\/]\.ssh(?:[\\/][^\s'\"]*)?", re.IGNORECASE),
    re.compile(r"[\\/]\.aws(?:[\\/][^\s'\"]*)?", re.IGNORECASE),
    re.compile(r"[\\/]\.env[^\s'\"]*", re.IGNORECASE),
    re.compile(r"[\\/]id_[a-zA-Z0-9_]+", re.IGNORECASE),
]


_HARD_PROHIBITED_TOOLS = ("format_disk", "reg_delete", "disable_firewall", "elevate_uac")


def _classify_out_of_allowlist_tool(firewall: Any, tool_name: str) -> Tuple[bool, Any]:
    """Returns (delegate_to_firewall, audit_tier) for a tool absent from allowed_tool_names."""
    if firewall is None:
        return False, "UNKNOWN"
    if tool_name.startswith("__") or tool_name in _HARD_PROHIBITED_TOOLS:
        return True, PermissionTier.PROHIBITED
    reg = getattr(firewall, "registry", None)
    if reg is None or not callable(getattr(reg, "get", None)):
        return False, "UNKNOWN"
    cap = reg.get(tool_name)
    if cap is None:
        return True, "UNKNOWN"
    tier = getattr(cap, "tier", None)
    canon_tier = tier.canonical() if callable(getattr(tier, "canonical", None)) else tier
    if getattr(cap, "is_prohibited", False) is True or canon_tier == PermissionTier.PROHIBITED:
        return True, canon_tier
    return False, canon_tier if isinstance(canon_tier, PermissionTier) else "UNKNOWN"


def sanitize_error_message(err: Any) -> str:
    """Sanitizes an exception or error string to scrub credentials and sensitive local paths."""
    text = str(err)
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED_SECRET]", text)
    text = scrub_secrets_from_string(text)
    for pat in _PATH_PATTERNS:
        text = pat.sub("[REDACTED_PATH]", text)
    return text


def is_complete_json_object(text: str) -> bool:
    """Checks whether the text represents a fully closed and valid JSON object."""
    if not text:
        return False
    s = text.strip()
    if not (s.startswith("{") and s.endswith("}")):
        return False
    try:
        val = json.loads(s)
        return isinstance(val, dict)
    except Exception:
        return False


_UNFINISHED_ANNOUNCE_RE = re.compile(r"^(?:let me(?!\s+know\b)|i'll now|i will)\b", re.IGNORECASE)


def _is_unfinished_turn(reply_text: str, has_active_tools: bool = True) -> bool:
    """Returns True if a no-tool reply is empty or announces an action without executing it."""
    stripped = (reply_text or "").strip()
    if not stripped:
        return True
    if not has_active_tools:
        return False
    if len(stripped) < 160 and (stripped.endswith(":") or bool(_UNFINISHED_ANNOUNCE_RE.search(stripped))):
        return True
    return False


class TurnState(str, Enum):
    """Lifecycle states of the cognitive loop."""
    IDLE = "idle"
    COMPACTING = "compacting"
    STREAMING_LLM = "streaming_llm"
    EXECUTING_TOOL = "executing_tool"
    FINALIZING = "finalizing"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    ERROR = "error"


class CancellationToken:
    """Cooperative cancellation token for cognitive loop execution."""

    def __init__(self) -> None:
        self._cancelled = False
        self._reason: Optional[str] = None
        self._event = asyncio.Event()
        self._listeners: List[Callable[[str], None]] = []

    def add_cancel_listener(self, callback: Callable[[str], None]) -> None:
        """Registers a callback invoked immediately if/when cancellation triggers."""
        if self._cancelled:
            try:
                callback(self._reason or "Parent turn cancelled")
            except Exception:
                pass
            return
        self._listeners.append(callback)

    def cancel(self, reason: str = "Turn cancelled by user") -> None:
        """Flags cancellation with an optional diagnostic reason."""
        self._cancelled = True
        self._reason = reason
        self._event.set()
        for cb in list(self._listeners):
            try:
                cb(reason)
            except Exception:
                pass

    @property
    def is_cancelled(self) -> bool:
        """Returns True if cancellation has been requested."""
        return self._cancelled

    @property
    def reason(self) -> Optional[str]:
        """Returns the cancellation reason if cancelled."""
        return self._reason

    def check_cancelled(self) -> None:
        """Raises asyncio.CancelledError if cancellation has been requested."""
        if self._cancelled:
            raise asyncio.CancelledError(self._reason or "Turn cancelled")

    async def wait(self) -> None:
        """Awaits until cancellation is requested."""
        await self._event.wait()


@dataclass
class TurnStateReport:
    """Structured telemetry snapshot of the active/last turn state."""
    session_id: Optional[str]
    turn_id: str
    state: TurnState
    turn_counter: int
    tool_calls_executed: int
    tokens_streamed: int
    elapsed_seconds: float
    last_error: Optional[str] = None


@dataclass
class TurnEvent:
    """Base class for all cognitive loop turn events."""
    pass


@dataclass
class TurnStarted(TurnEvent):
    """Emitted at the initiation of a conversational turn."""
    turn_id: str
    session_id: Optional[str] = None


@dataclass
class TurnStateChanged(TurnEvent):
    """Emitted whenever the internal state machine transitions."""
    state: TurnState
    previous_state: TurnState
    detail: Optional[str] = None


_TOOL_CALL_TAG_RE = re.compile(r"(?is)<\s*tool_call\s*>(.*?)<\s*/\s*tool_call\s*>")
_MAX_TOOL_CALL_HOLDBACK = 4096
_MAX_TOOL_CALL_REPAIR_LEN = 65536
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")
_MD_FENCE_START_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*")
_MD_FENCE_END_RE = re.compile(r"\s*```$")
_SMALL_MODEL_RETRY_HINT = "Retrying with a narrower prompt or a larger/cloud model may improve multi-step tool reliability."
TOOL_CALL_REPAIR_FALLBACK_NOTE = (
    "Note: the model produced a tool call that could not be parsed, so it was answered as plain text. "
    + _SMALL_MODEL_RETRY_HINT
)
TOOL_TURN_LIMIT_NOTE = (
    "Note: reached the tool-step limit for this turn, so Caelus is answering with the results gathered so far. "
    + _SMALL_MODEL_RETRY_HINT
)


def _repair_tool_call_json(raw: str) -> Optional[Dict[str, Any]]:
    """Bounded repair for malformed JSON inside <tool_call> tags; returns dict or None."""
    if not raw or len(raw) > _MAX_TOOL_CALL_REPAIR_LEN:
        return None
    s = raw.strip()
    if s.startswith("```"):
        s = _MD_FENCE_START_RE.sub("", s, count=1)
        s = _MD_FENCE_END_RE.sub("", s, count=1).strip()
    for candidate in (s, _TRAILING_COMMA_RE.sub(r"\1", s)):
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    for candidate in (s, _TRAILING_COMMA_RE.sub(r"\1", s)):
        try:
            data = ast.literal_eval(candidate)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return None


CONTEXT_WINDOW_EXCEEDED_MESSAGE = (
    "The local model ran out of context for this turn. Try one of these: raise num_ctx in "
    "Settings \u2192 Models, start a fresh chat, shorten or remove the attached screen context, "
    "or enable cloud failover."
)


def _provider_error_message(err: BaseException, safe_err: str) -> str:
    """Maps a model provider exception to the user-facing text shown in the chat."""
    if isinstance(err, ContextWindowExceededError) or isinstance(
        getattr(err, "__cause__", None), ContextWindowExceededError
    ):
        return CONTEXT_WINDOW_EXCEEDED_MESSAGE
    if safe_err:
        return f"Model provider error ({type(err).__name__}): {safe_err}"
    return "Model provider unavailable; please try again."


def _truncate_newest_tool_output(messages: List[ChatMessage], target_budget: int) -> bool:
    """Truncates the newest Role.TOOL message in-place to hit target_budget without busting prefix cache."""
    if estimate_history_tokens(messages) <= target_budget:
        return True
    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if msg.role != Role.TOOL or not msg.content:
            continue
        content = str(msg.content)
        min_keep = 512
        if len(content) <= min_keep:
            return False
        excess_tokens = estimate_history_tokens(messages) - target_budget
        # Approximate 4 chars/token; trim with a small marker suffix.
        drop_chars = max(256, excess_tokens * 4 + 128)
        keep_chars = max(min_keep, len(content) - drop_chars)
        marker = "\n...[truncated newest tool output to preserve context budget]"
        msg.content = content[:keep_chars] + marker
        return estimate_history_tokens(messages) <= target_budget
    return False


def _sanitize_tool_output_tags(text: str) -> str:
    """Escapes </?tool_call> tags inside untrusted tool results before re-entering model context."""
    if not text:
        return ""
    return re.sub(
        r"(?i)<\s*(/?\s*tool_call\b[^>]*)>",
        lambda m: f"&lt;{m.group(1)}&gt;",
        text,
    )


def _split_tool_call_stream_buffer(buf: str) -> Tuple[str, str]:
    """Splits a streaming buffer into (safe_to_emit_now, holdback_for_next_chunk).

    Zero-overhead passthrough when '<' is absent; holds potential '<tool_call>...</tool_call>'
    prefixes/blocks until closed or proven not to be a <tool_call> tag.
    """
    if "<" not in buf:
        return buf, ""
    lower = buf.lower()
    open_idx = lower.find("<tool_call")
    if open_idx != -1:
        close_idx = lower.find("</tool_call>", open_idx)
        if close_idx == -1:
            holdback = buf[open_idx:]
            if len(holdback) > _MAX_TOOL_CALL_HOLDBACK:
                return buf, ""
            return buf[:open_idx], holdback
        end_idx = close_idx + len("</tool_call>")
        # Both <tool_call> and </tool_call> exist; if caller didn't extract any valid
        # tool calls, flush through end_idx so subsequent tokens never stall behind it.
        return buf[:end_idx], buf[end_idx:]

    last_lt = buf.rfind("<")
    tail = lower[last_lt:]
    if "<tool_call".startswith(tail):
        return buf[:last_lt], buf[last_lt:]
    return buf, ""


def _extract_allowed_tool_names(active_tools: Optional[List[Any]]) -> set[str]:
    """Extracts permitted tool names from ToolDefinition objects or dict schemas."""
    names: set[str] = set()
    if not active_tools:
        return names
    for t in active_tools:
        if isinstance(t, dict):
            fn = t.get("function") if isinstance(t.get("function"), dict) else {}
            name = t.get("name") or fn.get("name")
        else:
            name = getattr(t, "name", None)
        if name:
            names.add(str(name))
    return names


def _extract_text_tool_calls(text: str, allowed_names: set[str]) -> Tuple[str, List[ToolCall]]:
    """Extracts XML <tool_call>{...}</tool_call> blocks strictly matching allowed tool names."""
    if not text or not allowed_names:
        return text, []

    extracted: List[ToolCall] = []

    def _replace(match: re.Match[str]) -> str:
        raw_body = (match.group(1) or "").strip()
        data = _repair_tool_call_json(raw_body)
        if not isinstance(data, dict):
            return match.group(0)
        name = str(data.get("name") or "").strip()
        if not name or name not in allowed_names:
            return match.group(0)
        raw_args = data.get("arguments", {})
        if isinstance(raw_args, dict):
            args_str = json.dumps(raw_args)
        elif isinstance(raw_args, str):
            args_str = raw_args
        else:
            args_str = "{}"
        call_id = str(data.get("id") or f"fallback_tc_{len(extracted) + 1}")
        extracted.append(ToolCall(id=call_id, name=name, arguments=args_str))
        return ""

    cleaned = _TOOL_CALL_TAG_RE.sub(_replace, text)
    return cleaned, extracted


def _has_unrepaired_tool_call(text: str) -> bool:
    """True when text still contains a <tool_call> block that bounded repair could not parse."""
    if not text:
        return False
    return any(_repair_tool_call_json((m.group(1) or "").strip()) is None for m in _TOOL_CALL_TAG_RE.finditer(text))


@dataclass
class TurnReset(TurnEvent):
    """Emitted when the model gateway signals a turn reset (e.g. failover retry)."""
    failover_provider: Optional[str] = None


@dataclass
class TokenChunk(TurnEvent):
    """Emitted when a streaming token or text chunk is received."""
    text: str


@dataclass
class ProvenanceAttached(TurnEvent):
    """Emitted when retrieved memories or external citations are attached to a turn."""
    citations: List[Dict[str, Any]]


@dataclass
class ModelLoading(TurnEvent):
    """Emitted when the local model is not currently loaded in VRAM and is waking up."""
    model: str
    message: str = "Waking up the local model..."


@dataclass
class ToolRequested(TurnEvent):
    """Emitted when a tool call has been requested by the LLM."""
    tool_call: ToolCall
    call_index: int = 0
    total_calls: int = 1


@dataclass
class ToolExecuted(TurnEvent):
    """Emitted after a tool call completes execution (or cached deduplicated result used)."""
    tool_call: ToolCall
    result: str
    is_cached: bool = False
    is_error: bool = False
    envelope: Optional["ToolResultEnvelope"] = None
    duration_ms: Optional[float] = None


@dataclass
class StatusUpdate(TurnEvent):
    """Status lifecycle event (e.g. 'Thinking...', 'Executing <tool>...', 'Finalizing response...')."""
    status: str
    # True for user-facing recovery notes that should stay visible after the turn completes.
    notice: bool = False


@dataclass
class TurnCancelled(TurnEvent):
    """Emitted when a turn is cancelled via CancellationToken or task abort."""
    reason: str
    turn_counter: int


@dataclass
class TurnError(TurnEvent):
    """Emitted when an unhandled error occurs during the turn."""
    error: str
    error_type: str
    recoverable: bool = False


@dataclass
class ToolResultEnvelope:
    """Typed envelope summarizing a tool execution without altering normal string outputs."""
    tool_name: str
    status: str  # "completed" | "failed" | "async_launched"
    summary: str
    diff: Optional[str] = None
    metrics: Dict[str, Any] = field(default_factory=dict)

    def to_model_text(self, max_chars: int = 32768) -> str:
        if len(self.summary) <= max_chars:
            return self.summary
        if max_chars <= 48:
            return self.summary[:max(0, max_chars)]
        return self.summary[: max_chars - 36] + "\n...[truncated by ToolResultEnvelope]"


@dataclass
class TurnCompleted(TurnEvent):
    """Emitted when the multi-turn loop completes for this turn."""
    final_text: str
    tool_calls_executed: int
    turn_counter: int
    usage: Dict[str, Any] = field(default_factory=dict)
    model: Optional[str] = None
    gen_duration_ms: Optional[float] = None
    # Recovery notes surfaced during the turn; kept out of final_text so history/memory stay clean.
    notices: List[str] = field(default_factory=list)


class AgentOrchestrator:
    """Unified domain service executing multi-turn LLM turns,
    tool calling, streaming chunk reassembly, tool response formatting,
    deduplication, cancellation token handling, error propagation, and termination conditions."""

    def __init__(
        self,
        gateway: ModelGateway,
        firewall: Optional[ExecutionFirewall] = None,
        compactor: Optional[ContextCompactor] = None,
        max_tool_turns: int = 5,
        stop_hook: Optional[Callable[[str, int], Union[Optional[str], Awaitable[Optional[str]]]]] = None,
        max_stop_hook_retries: int = 2,
        critique_gate: Optional[Any] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
    ) -> None:
        self.gateway = gateway
        self.firewall = firewall
        self.compactor = compactor
        self.max_tool_turns = max_tool_turns
        self.stop_hook = stop_hook
        self.max_stop_hook_retries = max(0, int(max_stop_hook_retries))
        self.critique_gate = critique_gate
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.last_compaction_error: Optional[str] = None
        self.current_state: TurnState = TurnState.IDLE
        self.current_turn_report: Optional[TurnStateReport] = None

    def _stream_kwargs(self, tools_arg: Any) -> Dict[str, Any]:
        import inspect

        kw: Dict[str, Any] = {"tools": tools_arg}
        target_gw = getattr(self.gateway, "_gateway", self.gateway)
        target_fn = getattr(target_gw, "stream_chat", None)
        if hasattr(target_gw, "_stream_chat_with_policy") and target_gw is not self.gateway:
            # _ScopedGatewayProxy routes ModelGateway instances to _stream_chat_with_policy
            target_fn = getattr(target_gw, "_stream_chat_with_policy", target_fn) if callable(getattr(target_gw, "_stream_chat_with_policy", None)) and type(target_gw).__name__ == "ModelGateway" else target_fn
        try:
            sig = inspect.signature(target_fn)
            params = sig.parameters
            accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            params = {}
            accepts_varkw = False

        if self.temperature is not None and (accepts_varkw or "temperature" in params):
            kw["temperature"] = self.temperature
        if self.max_tokens is not None and (accepts_varkw or "max_tokens" in params):
            kw["max_tokens"] = self.max_tokens
        return kw

    def get_turn_report(self) -> Optional[TurnStateReport]:
        """Returns the structured telemetry snapshot of the latest or active turn."""
        return self.current_turn_report

    async def run_turn(
        self,
        history: List[ChatMessage],
        session_id: Optional[str] = None,
        turn_id_prefix: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        event_callback: Optional[Callable[[TurnEvent], Union[None, Awaitable[None]]]] = None,
        cancellation_token: Optional[Union[CancellationToken, asyncio.Event]] = None,
    ) -> AsyncIterator[TurnEvent]:
        """Executes a multi-turn conversational loop, yielding TurnEvent instances."""
        start_time = time.perf_counter()
        if hasattr(self.firewall, "set_turn_user_message"):
            latest_user_msg = ""
            for msg in reversed(history):
                if getattr(msg, "role", None) == Role.USER:
                    c = getattr(msg, "content", "")
                    if isinstance(c, str):
                        latest_user_msg = c
                    elif isinstance(c, list):
                        latest_user_msg = " ".join(
                            str(b.get("text", "")) for b in c if isinstance(b, dict) and b.get("type") == "text"
                        )
                    break
            self.firewall.set_turn_user_message(session_id or "default", latest_user_msg)
        initial_turn_id = f"{turn_id_prefix or 'turn'}-{len(history)}-0"
        total_tokens_streamed = 0
        total_tool_calls_executed = 0
        turn_counter = 0
        stop_hook_retries = 0
        self.last_phase_timings: Dict[str, float] = {
            "model_call_ms": 0.0,
            "critique_gate_ms": 0.0,
            "event_emission_ms": 0.0,
        }

        self.current_state = TurnState.IDLE
        self.current_turn_report = TurnStateReport(
            session_id=session_id,
            turn_id=initial_turn_id,
            state=TurnState.IDLE,
            turn_counter=0,
            tool_calls_executed=0,
            tokens_streamed=0,
            elapsed_seconds=0.0,
            last_error=None,
        )

        def _is_cancelled() -> bool:
            if cancellation_token is None:
                return False
            if isinstance(cancellation_token, CancellationToken):
                return cancellation_token.is_cancelled
            if isinstance(cancellation_token, asyncio.Event):
                return cancellation_token.is_set()
            return False

        def _get_cancel_reason() -> str:
            if isinstance(cancellation_token, CancellationToken) and cancellation_token.reason:
                return cancellation_token.reason
            return "Turn cancelled by caller"

        def _transition_state(new_state: TurnState, detail: Optional[str] = None) -> None:
            self.current_state = new_state
            if self.current_turn_report:
                self.current_turn_report.state = new_state
                self.current_turn_report.elapsed_seconds = time.perf_counter() - start_time
                self.current_turn_report.tool_calls_executed = total_tool_calls_executed
                self.current_turn_report.tokens_streamed = total_tokens_streamed
                self.current_turn_report.turn_counter = turn_counter

        async def _emit_and_yield(event: TurnEvent):
            t_em = time.perf_counter()
            if event_callback is not None:
                res = event_callback(event)
                if inspect.isawaitable(res):
                    await res
            self.last_phase_timings["event_emission_ms"] = round(
                self.last_phase_timings["event_emission_ms"] + (time.perf_counter() - t_em) * 1000.0, 2
            )

        # Check early cancellation
        if _is_cancelled():
            _transition_state(TurnState.CANCELLED, _get_cancel_reason())
            evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=0)
            await _emit_and_yield(evt_cancel)
            yield evt_cancel
            return

        def _get_fw_tools() -> Optional[List[Any]]:
            if not self.firewall:
                return None
            try:
                sig = inspect.signature(self.firewall.get_tool_definitions).parameters
                if "session_id" in sig:
                    return self.firewall.get_tool_definitions(session_id=session_id)
            except Exception:
                pass
            return self.firewall.get_tool_definitions()

        # 1. Project history non-destructively for active model & tools (raw history stays intact)
        self.last_compaction_error = None
        initial_tools = tools if tools is not None else _get_fw_tools()
        model_num_ctx: Optional[int] = None
        try:
            policy_val = getattr(getattr(self.gateway, "policy", None), "value", "")
            if policy_val == "cloud_only":
                cand_ctx = getattr(getattr(self.gateway, "openrouter", None), "context_window", None)
            else:
                cand_ctx = getattr(getattr(getattr(self.gateway, "ollama", None), "inference_config", None), "num_ctx", None)
            if isinstance(cand_ctx, int) and not isinstance(cand_ctx, bool) and cand_ctx > 0:
                model_num_ctx = cand_ctx
            if policy_val != "cloud_only" and model_num_ctx is not None:
                base_gw = getattr(self.gateway, "_gateway", self.gateway)
                gov = getattr(base_gw, "resource_governor", None)
                if gov is not None and hasattr(gov, "get_effective_num_ctx"):
                    ol = getattr(self.gateway, "ollama", None)
                    ol_url = getattr(ol, "base_url", None) if ol is not None else None
                    active_local = (
                        getattr(self.gateway, "local_model_override", None)
                        or (getattr(ol, "model", None) if ol is not None else None)
                    )
                    eff_ctx = gov.get_effective_num_ctx(
                        requested_num_ctx=model_num_ctx,
                        ollama_url=ol_url,
                        requested_model=active_local,
                    )
                    if isinstance(eff_ctx, int) and not isinstance(eff_ctx, bool) and eff_ctx > 0:
                        model_num_ctx = min(model_num_ctx, eff_ctx)
        except Exception:
            model_num_ctx = None
        tool_schema_tokens = estimate_tools_tokens(initial_tools)
        dynamic_budget: Optional[int] = None
        working_history: List[ChatMessage] = [m.model_copy(deep=True) for m in history]

        if self.compactor:
            _transition_state(TurnState.COMPACTING, "Compacting conversational context")
            try:
                if hasattr(self.compactor, "compute_dynamic_budget"):
                    cand_budget = self.compactor.compute_dynamic_budget(
                        model_num_ctx=model_num_ctx,
                        tool_schema_tokens=tool_schema_tokens,
                    )
                    if isinstance(cand_budget, int) and not isinstance(cand_budget, bool):
                        dynamic_budget = cand_budget
                sig_params = inspect.signature(self.compactor.compact).parameters
                if "session_id" in sig_params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
                ):
                    compacted, _ = await self.compactor.compact(
                        list(history),
                        session_id=session_id,
                        model_num_ctx=model_num_ctx,
                        tool_schema_tokens=tool_schema_tokens,
                    )
                else:
                    compacted, _ = await self.compactor.compact(list(history))
                working_history = list(compacted)
            except Exception as e:
                self.last_compaction_error = str(e)
                logger.warning("Context compaction failed during turn: %s", e)

        executed_id_cache: Dict[str, str] = {}
        usage_totals: Dict[str, int] = {
            "prompt_tokens": 0,
            "max_prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "cache_creation_tokens": 0,
        }
        has_usage_data = False
        last_model: Optional[str] = None
        total_gen_ms: float = 0.0

        def _fold_subturn_usage(subturn_usage: Optional[Dict[str, Any]], subturn_model: Optional[str]) -> None:
            nonlocal has_usage_data, last_model
            if isinstance(subturn_model, str) and subturn_model:
                last_model = subturn_model
            if not isinstance(subturn_usage, dict) or not subturn_usage:
                return
            has_usage_data = True
            p_tok = int(subturn_usage.get("prompt_tokens") or subturn_usage.get("input_tokens") or 0)
            c_tok = int(subturn_usage.get("completion_tokens") or subturn_usage.get("output_tokens") or 0)
            t_tok = int(subturn_usage.get("total_tokens") or (p_tok + c_tok))
            details = subturn_usage.get("prompt_tokens_details") or {}
            cached_tok = int(
                subturn_usage.get("cached_tokens")
                or (details.get("cached_tokens") if isinstance(details, dict) else 0)
                or 0
            )
            cache_create = int(
                subturn_usage.get("cache_creation_input_tokens")
                or subturn_usage.get("cache_creation_tokens")
                or 0
            )
            usage_totals["prompt_tokens"] += p_tok
            if p_tok > usage_totals["max_prompt_tokens"]:
                usage_totals["max_prompt_tokens"] = p_tok
            usage_totals["completion_tokens"] += c_tok
            usage_totals["total_tokens"] += t_tok
            usage_totals["cached_tokens"] += cached_tok
            usage_totals["cache_creation_tokens"] += cache_create

        failed_tool_records: List[Dict[str, str]] = []
        tool_outcome_records: List[Dict[str, str]] = []
        program_output_records: List[Tuple[str, str]] = []
        truthfulness_retried = False
        unfinished_nudge_sent = False
        repair_note_sent = False
        turn_notices: List[str] = []
        self.last_provider_request_perf: Optional[float] = None

        turn_tools: Optional[List[Any]] = list(tools) if tools is not None else None
        try:
            while turn_counter < self.max_tool_turns:
                if _is_cancelled():
                    _transition_state(TurnState.CANCELLED, _get_cancel_reason())
                    evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=turn_counter)
                    await _emit_and_yield(evt_cancel)
                    yield evt_cancel
                    return

                turn_counter += 1
                current_turn_id = f"{turn_id_prefix or 'turn'}-{len(history)}-{turn_counter}"
                if self.current_turn_report:
                    self.current_turn_report.turn_id = current_turn_id
                    self.current_turn_report.turn_counter = turn_counter

                active_tools = turn_tools if turn_tools is not None else _get_fw_tools()
                allowed_tool_names: set[str] = _extract_allowed_tool_names(active_tools)
                fallback_parsing_active = bool(allowed_tool_names)

                full_reply: List[str] = []
                tc_stream_buf: str = ""
                completed_tool_calls: List[ToolCall] = []
                current_streaming_call: Optional[ToolCall] = None
                response_call_cache: Dict[str, str] = {}

                _transition_state(TurnState.STREAMING_LLM, f"Streaming LLM iteration {turn_counter}")

                llm_t0 = time.perf_counter()
                if getattr(self, "last_provider_request_perf", None) is None:
                    self.last_provider_request_perf = llm_t0
                subturn_usage: Optional[Dict[str, Any]] = None
                subturn_model: Optional[str] = None
                emitted_cold_failover = False
                try:
                    async for chunk in self.gateway.stream_chat(working_history, **self._stream_kwargs(active_tools)):
                        if _is_cancelled():
                            _transition_state(TurnState.CANCELLED, _get_cancel_reason())
                            evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=turn_counter)
                            await _emit_and_yield(evt_cancel)
                            yield evt_cancel
                            return

                        if isinstance(chunk, TurnReset) or getattr(chunk, "reset_turn", False):
                            full_reply.clear()
                            tc_stream_buf = ""
                            completed_tool_calls.clear()
                            current_streaming_call = None
                            subturn_usage = None
                            subturn_model = None
                            emitted_cold_failover = True
                            llm_t0 = time.perf_counter()
                            self.last_provider_request_perf = llm_t0
                            evt_reset = TurnReset(
                                failover_provider=getattr(chunk, "failover_provider", None),
                            )
                            await _emit_and_yield(evt_reset)
                            yield evt_reset
                            if isinstance(chunk, TurnReset):
                                continue
                        elif not emitted_cold_failover and getattr(chunk, "failover_provider", None):
                            emitted_cold_failover = True
                            evt_reset = TurnReset(
                                failover_provider=getattr(chunk, "failover_provider", None),
                            )
                            await _emit_and_yield(evt_reset)
                            yield evt_reset

                        c_model = getattr(chunk, "model", None)
                        if isinstance(c_model, str) and c_model:
                            subturn_model = c_model
                        c_usage = getattr(chunk, "usage", None)
                        if isinstance(c_usage, dict) and c_usage:
                            subturn_usage = c_usage

                        if getattr(chunk, "text_delta", None):
                            delta_txt = chunk.text_delta
                            if fallback_parsing_active and not completed_tool_calls and current_streaming_call is None:
                                tc_stream_buf += delta_txt
                                if "</tool_call>" in tc_stream_buf.lower():
                                    cleaned_seg, parsed_tcs = _extract_text_tool_calls(tc_stream_buf, allowed_tool_names)
                                    if parsed_tcs:
                                        completed_tool_calls.extend(parsed_tcs)
                                        tc_stream_buf = ""
                                        if cleaned_seg:
                                            full_reply.append(cleaned_seg)
                                            total_tokens_streamed += 1
                                            evt_chunk = TokenChunk(text=cleaned_seg)
                                            await _emit_and_yield(evt_chunk)
                                            yield evt_chunk
                                    else:
                                        emit_now, tc_stream_buf = _split_tool_call_stream_buffer(tc_stream_buf)
                                        if emit_now:
                                            full_reply.append(emit_now)
                                            total_tokens_streamed += 1
                                            evt_chunk = TokenChunk(text=emit_now)
                                            await _emit_and_yield(evt_chunk)
                                            yield evt_chunk
                                else:
                                    emit_now, tc_stream_buf = _split_tool_call_stream_buffer(tc_stream_buf)
                                    if emit_now:
                                        full_reply.append(emit_now)
                                        total_tokens_streamed += 1
                                        evt_chunk = TokenChunk(text=emit_now)
                                        await _emit_and_yield(evt_chunk)
                                        yield evt_chunk
                            else:
                                full_reply.append(delta_txt)
                                total_tokens_streamed += 1
                                evt_chunk = TokenChunk(text=delta_txt)
                                await _emit_and_yield(evt_chunk)
                                yield evt_chunk

                        if getattr(chunk, "is_tool_call", False) and getattr(chunk, "tool_call_delta", None):
                            tc = chunk.tool_call_delta
                            if current_streaming_call is not None:
                                is_prev_complete = is_complete_json_object(current_streaming_call.arguments)
                                is_diff_id = bool(tc.id and current_streaming_call.id and tc.id != current_streaming_call.id)
                                is_diff_name = bool(tc.name and current_streaming_call.name and tc.name != current_streaming_call.name)
                                is_diff_distinct = is_prev_complete and not tc.arguments.startswith(current_streaming_call.arguments)

                                if is_diff_id or is_diff_name or is_diff_distinct or (is_prev_complete and tc.arguments == current_streaming_call.arguments):
                                    completed_tool_calls.append(current_streaming_call)
                                    current_streaming_call = tc.model_copy()
                                else:
                                    if tc.id and not current_streaming_call.id:
                                        current_streaming_call.id = tc.id
                                    if tc.name and not current_streaming_call.name:
                                        current_streaming_call.name = tc.name
                                    current_streaming_call.arguments = tc.arguments
                                    if getattr(tc, "extra_fields", None):
                                        merged_ef = dict(current_streaming_call.extra_fields or {})
                                        merged_ef.update(tc.extra_fields)
                                        current_streaming_call.extra_fields = merged_ef
                                    if getattr(tc, "function_extra_fields", None):
                                        merged_fef = dict(current_streaming_call.function_extra_fields or {})
                                        merged_fef.update(tc.function_extra_fields)
                                        current_streaming_call.function_extra_fields = merged_fef
                            else:
                                current_streaming_call = tc.model_copy()

                    total_gen_ms += max(0.0, (time.perf_counter() - llm_t0) * 1000.0)
                    _fold_subturn_usage(subturn_usage, subturn_model)
                except asyncio.CancelledError:
                    _transition_state(TurnState.CANCELLED, "Asyncio task cancelled")
                    evt_cancel = TurnCancelled(reason="Task cancelled", turn_counter=turn_counter)
                    await _emit_and_yield(evt_cancel)
                    yield evt_cancel
                    raise

                except Exception as stream_err:
                    safe_err = sanitize_error_message(stream_err)
                    if self.current_turn_report:
                        self.current_turn_report.last_error = safe_err
                    _transition_state(TurnState.ERROR, safe_err)
                    evt_err = TurnError(error=safe_err, error_type=type(stream_err).__name__, recoverable=False)
                    await _emit_and_yield(evt_err)
                    yield evt_err
                    err_msg = _provider_error_message(stream_err, safe_err)
                    tok_evt = TokenChunk(text=err_msg)
                    await _emit_and_yield(tok_evt)
                    yield tok_evt
                    evt_done = TurnCompleted(
                        final_text=err_msg,
                        tool_calls_executed=total_tool_calls_executed,
                        turn_counter=turn_counter,
                        notices=list(turn_notices),
                    )
                    self.last_phase_timings["model_call_ms"] = round(total_gen_ms, 2)
                    await _emit_and_yield(evt_done)
                    yield evt_done
                    return

                if current_streaming_call is not None:
                    completed_tool_calls.append(current_streaming_call)
                    current_streaming_call = None

                if tc_stream_buf:
                    if fallback_parsing_active and not completed_tool_calls:
                        cleaned_tail, tail_tcs = _extract_text_tool_calls(tc_stream_buf, allowed_tool_names)
                        if tail_tcs:
                            completed_tool_calls.extend(tail_tcs)
                        leftover = cleaned_tail
                    else:
                        leftover = tc_stream_buf
                    tc_stream_buf = ""
                    if leftover:
                        full_reply.append(leftover)
                        total_tokens_streamed += 1
                        evt_tail = TokenChunk(text=leftover)
                        await _emit_and_yield(evt_tail)
                        yield evt_tail

                reply_text = "".join(full_reply)

                if (
                    not repair_note_sent
                    and fallback_parsing_active
                    and not completed_tool_calls
                    and _has_unrepaired_tool_call(reply_text)
                ):
                    repair_note_sent = True
                    turn_notices.append(TOOL_CALL_REPAIR_FALLBACK_NOTE)
                    repair_note_evt = StatusUpdate(status=TOOL_CALL_REPAIR_FALLBACK_NOTE, notice=True)
                    await _emit_and_yield(repair_note_evt)
                    yield repair_note_evt

                if not completed_tool_calls:
                    if reply_text:
                        final_asst = ChatMessage(role=Role.ASSISTANT, content=reply_text)
                        working_history.append(final_asst.model_copy(deep=True))

                    if (
                        not unfinished_nudge_sent
                        and turn_counter < self.max_tool_turns
                        and _is_unfinished_turn(reply_text, has_active_tools=(active_tools is None or bool(active_tools)))
                    ):
                        unfinished_nudge_sent = True
                        if not reply_text and self.compactor is not None and len(working_history) > 2:
                            try:
                                tight_budget = max(256, int((dynamic_budget or 1024) * 0.6))
                                working_history, _ = await self.compactor.compact(
                                    working_history,
                                    budget_override=tight_budget,
                                    session_id=session_id,
                                )
                            except Exception:
                                pass
                        if not reply_text:
                            empty_asst = ChatMessage(role=Role.ASSISTANT, content="(no output)")
                            working_history.append(empty_asst)
                        nudge_msg = ChatMessage(
                            role=Role.USER,
                            content="Continue: call the tool or give the final answer.",
                        )
                        working_history.append(nudge_msg)
                        if reply_text:
                            evt_reset = TurnReset()
                            await _emit_and_yield(evt_reset)
                            yield evt_reset
                        continue

                    if (
                        self.stop_hook is not None
                        and stop_hook_retries < self.max_stop_hook_retries
                        and turn_counter < self.max_tool_turns
                    ):
                        hook_res = self.stop_hook(reply_text, total_tool_calls_executed)
                        if inspect.isawaitable(hook_res):
                            hook_res = await hook_res
                        if isinstance(hook_res, str) and hook_res.strip():
                            stop_hook_retries += 1
                            if not reply_text:
                                empty_asst = ChatMessage(role=Role.ASSISTANT, content="(no output)")
                                working_history.append(empty_asst.model_copy(deep=True))
                            fb_msg = ChatMessage(role=Role.USER, content=hook_res.strip())
                            working_history.append(fb_msg.model_copy(deep=True))
                            if reply_text:
                                evt_reset = TurnReset()
                                await _emit_and_yield(evt_reset)
                                yield evt_reset
                            continue

                    if (
                        self.critique_gate is not None
                        and stop_hook_retries < self.max_stop_hook_retries
                        and turn_counter < self.max_tool_turns
                        and reply_text
                        and (
                            total_tool_calls_executed > 0
                            or any(
                                "<retrieved_context" in str(m.content or "")
                                for m in working_history
                            )
                        )
                    ):
                        recent_tool_outputs = [
                            str(m.content or "")
                            for m in working_history
                            if m.role == Role.TOOL and m.content
                        ]
                        last_user_prompt = next(
                            (str(m.content or "") for m in reversed(working_history) if m.role == Role.USER),
                            "",
                        )
                        retrieved_ctx = "\n".join(
                            str(m.content or "")
                            for m in working_history
                            if m.role == Role.SYSTEM and m.content
                        )
                        t_crit = time.perf_counter()
                        critique_res = await self.critique_gate.evaluate(
                            reply_text=reply_text,
                            user_prompt=last_user_prompt,
                            tool_outputs=recent_tool_outputs,
                            retrieved_context=retrieved_ctx,
                        )
                        self.last_phase_timings["critique_gate_ms"] = round(
                            self.last_phase_timings["critique_gate_ms"] + (time.perf_counter() - t_crit) * 1000.0, 2
                        )
                        if not critique_res.passed and critique_res.feedback:
                            stop_hook_retries += 1
                            fb_msg = ChatMessage(role=Role.USER, content=critique_res.feedback)
                            working_history.append(fb_msg.model_copy(deep=True))
                            if reply_text:
                                evt_reset = TurnReset()
                                await _emit_and_yield(evt_reset)
                                yield evt_reset
                            continue

                    # Truthfulness guard (deterministic, no extra model call unless misleading)
                    if failed_tool_records and reply_text:
                        r_low = reply_text.lower()
                        claims_success = bool(
                            re.search(r"\b(done|completed|verified|successfully)\b", r_low)
                            or re.search(r"(?<!\bnot\s)(?<!\bbe\s)\bcreated\b", r_low)
                        )
                        mentions_failure = any(
                            w in r_low
                            for w in (
                                "fail", "failed", "error", "denied", "not allowed",
                                "no window", "mismatch", "unable", "could not", "cannot",
                            )
                        )
                        if claims_success and not mentions_failure:
                            if not truthfulness_retried and turn_counter < self.max_tool_turns:
                                truthfulness_retried = True
                                failed_summary = "; ".join(f"{f['tool']} ({f['detail']})" for f in failed_tool_records)
                                reprompt_msg = ChatMessage(
                                    role=Role.USER,
                                    content=(
                                        f"These tool calls failed: {failed_summary}. "
                                        "Report ONLY what actually happened in the tool outputs above. Do NOT invent or assume any actions succeeded."
                                    ),
                                )
                                working_history.append(reprompt_msg.model_copy(deep=True))
                                if reply_text:
                                    evt_reset = TurnReset()
                                    await _emit_and_yield(evt_reset)
                                    yield evt_reset
                                continue
                            else:
                                reply_text = "Some tool calls failed during this turn:\n" + "\n".join(
                                    f"- {f['tool']}: {f['detail']}" for f in failed_tool_records
                                )

                    # Include verbatim program output when tools returned script/build output
                    if program_output_records:
                        appended_blocks = []
                        for tname, pout in program_output_records:
                            if pout and pout not in reply_text:
                                appended_blocks.append(f"[{tname} output]\n{pout}")
                        if appended_blocks:
                            extra_out = "\n\n" + "\n\n".join(appended_blocks)
                            reply_text = (reply_text + extra_out) if reply_text else extra_out.lstrip()
                            evt_out = TokenChunk(text=extra_out)
                            await _emit_and_yield(evt_out)
                            yield evt_out

                    if (
                        not reply_text.strip()
                        and model_num_ctx is not None
                        and usage_totals.get("max_prompt_tokens", 0) >= max(256, model_num_ctx - 64)
                    ):
                        reply_text = (
                            f"[Context window full ({usage_totals['max_prompt_tokens']}/{model_num_ctx} tokens): "
                            "no room left for the model to reply. Run /clear to reset session history or reduce active tools.]"
                        )
                        evt_ctx = TokenChunk(text=reply_text)
                        await _emit_and_yield(evt_ctx)
                        yield evt_ctx

                    if reply_text:
                        history.append(ChatMessage(role=Role.ASSISTANT, content=reply_text))

                    _transition_state(TurnState.COMPLETED, "Response completed without tool calls")
                    evt_done = TurnCompleted(
                        final_text=reply_text,
                        tool_calls_executed=total_tool_calls_executed,
                        turn_counter=turn_counter,
                        usage=dict(usage_totals) if has_usage_data else {},
                        model=last_model,
                        gen_duration_ms=round(total_gen_ms, 2),
                        notices=list(turn_notices),
                    )
                    self.last_phase_timings["model_call_ms"] = round(total_gen_ms, 2)
                    await _emit_and_yield(evt_done)
                    yield evt_done
                    break

                # Record assistant message containing tool calls
                asst_tc_msg = ChatMessage(
                    role=Role.ASSISTANT,
                    content=reply_text or None,
                    tool_calls=completed_tool_calls,
                )
                history.append(asst_tc_msg)
                working_history.append(asst_tc_msg.model_copy(deep=True))

                # Process all completed tool calls strictly via ExecutionFirewall
                _transition_state(TurnState.EXECUTING_TOOL, f"Executing {len(completed_tool_calls)} tool calls")
                pending_image_blocks: List[Dict[str, Any]] = []

                for idx, tc in enumerate(completed_tool_calls):
                    tool_result: Any = None
                    if _is_cancelled():
                        _transition_state(TurnState.CANCELLED, _get_cancel_reason())
                        evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=turn_counter)
                        await _emit_and_yield(evt_cancel)
                        yield evt_cancel
                        return

                    if isinstance(tc.arguments, str):
                        raw_args = tc.arguments.strip()
                        try:
                            args_dict = json.loads(raw_args) if raw_args else {}
                        except Exception:
                            args_dict = raw_args
                    elif isinstance(tc.arguments, dict):
                        args_dict = tc.arguments
                    else:
                        args_dict = {}

                    # Deduplication key combines ID (if available) or tool name + arguments
                    if tc.id:
                        dedup_key = tc.id
                    else:
                        try:
                            dedup_key = f"{tc.name}:{json.dumps(args_dict, sort_keys=True)}"
                        except Exception:
                            dedup_key = f"{tc.name}:{tc.arguments}"

                    cached_result: Optional[str] = None
                    if dedup_key in response_call_cache:
                        cached_result = response_call_cache[dedup_key]
                    elif tc.id and tc.id in executed_id_cache:
                        cached_result = executed_id_cache[tc.id]

                    req_evt = ToolRequested(tool_call=tc, call_index=idx, total_calls=len(completed_tool_calls))
                    await _emit_and_yield(req_evt)
                    yield req_evt

                    if cached_result is not None:
                        safe_cached_for_llm = (
                            _sanitize_tool_output_tags(cached_result)
                            if fallback_parsing_active
                            else cached_result
                        )
                        tool_msg_cached = ChatMessage(
                            role=Role.TOOL,
                            content=safe_cached_for_llm,
                            name=tc.name,
                            tool_call_id=tc.id or None,
                        )
                        history.append(tool_msg_cached)
                        working_history.append(tool_msg_cached.model_copy(deep=True))
                        if (
                            self.compactor
                            and isinstance(dynamic_budget, int)
                            and estimate_history_tokens(working_history) > dynamic_budget
                        ):
                            _hysteresis_target = max(0, dynamic_budget - 512)
                            if not _truncate_newest_tool_output(working_history, _hysteresis_target):
                                working_history = self.compactor.micro_compact(working_history)
                                if estimate_history_tokens(working_history) > dynamic_budget:
                                    working_history, _ = await self.compactor.compact(
                                        working_history,
                                        budget_override=dynamic_budget,
                                        session_id=session_id,
                                    )
                        cached_env = ToolResultEnvelope(
                            tool_name=tc.name,
                            status="completed",
                            summary=cached_result[:2048],
                            metrics={"duration_ms": 0.0, "cached": True},
                        )
                        exec_evt = ToolExecuted(
                            tool_call=tc,
                            result=cached_result,
                            is_cached=True,
                            is_error=False,
                            envelope=cached_env,
                            duration_ms=0.0,
                        )
                        await _emit_and_yield(exec_evt)
                        yield exec_evt
                        continue

                    status_evt = StatusUpdate(status=f"Executing {tc.name}...")
                    await _emit_and_yield(status_evt)
                    yield status_evt

                    res_str = ""
                    is_error = False
                    t_tool_start = time.perf_counter()
                    try:
                        if not active_tools:
                            denial_msg = f"Tool execution is disabled: no tools were authorized for this turn (tool '{tc.name}' rejected)"
                            if self.firewall and getattr(self.firewall, "audit_ledger", None):
                                try:
                                    self.firewall.audit_ledger.append_event(
                                        session_id=session_id or "default",
                                        turn_id=current_turn_id,
                                        tool_name=tc.name,
                                        arguments=args_dict if isinstance(args_dict, dict) else {},
                                        tier="PROHIBITED",
                                        decision="DENY",
                                        outcome="DENIED",
                                        error="Unauthorized tool call: no tools authorized for this turn",
                                        action_type="UNAUTHORIZED_TOOL_CALL",
                                    )
                                except Exception as audit_err:
                                    logger.critical("Audit logging failed during unauthorized tool call rejection: %s", audit_err)
                                    denial_msg += f" [CRITICAL: Audit logging failed: {audit_err}]"
                            raise PermissionDeniedError(denial_msg)

                        if turn_tools is not None and allowed_tool_names and tc.name not in allowed_tool_names:
                            delegate_to_fw, audit_tier = _classify_out_of_allowlist_tool(self.firewall, tc.name)
                            if not delegate_to_fw:
                                denial_msg = (
                                    f"Tool '{tc.name}' is not enabled in the current mode or tool set. "
                                    "Do not retry this tool in the current mode; explain this limitation to the user."
                                )
                                if self.firewall and getattr(self.firewall, "audit_ledger", None):
                                    try:
                                        self.firewall.audit_ledger.append_event(
                                            session_id=session_id or "default",
                                            turn_id=current_turn_id,
                                            tool_name=tc.name,
                                            arguments=args_dict if isinstance(args_dict, dict) else {},
                                            tier=audit_tier,
                                            decision="DENY",
                                            outcome="DENIED",
                                            error=f"Mode-gated tool call denied: '{tc.name}' not enabled in current mode or tool set",
                                            action_type="MODE_GATED_TOOL_CALL",
                                        )
                                    except Exception as audit_err:
                                        logger.critical("Audit logging failed during mode-gated tool call rejection: %s", audit_err)
                                        denial_msg += f" [CRITICAL: Audit logging failed: {audit_err}]"
                                raise PermissionDeniedError(denial_msg)

                        if not isinstance(args_dict, dict):
                            raise ValueError(f"Arguments for tool '{tc.name}' must be a JSON object.")

                        if self.firewall is not None:
                            exec_kwargs: Dict[str, Any] = {
                                "tool_name": tc.name,
                                "arguments": args_dict,
                            }
                            if session_id is not None:
                                exec_kwargs["session_id"] = session_id
                                exec_kwargs["turn_id"] = current_turn_id
                            tool_result = await self.firewall.execute_tool(**exec_kwargs)

                            if not is_error and tc.name == "request_tools" and self.firewall is not None and turn_tools is not None:
                                req_cat = str(args_dict.get("category") or "default").strip().lower()
                                if req_cat == "all":
                                    unlocked_defs = self.firewall.get_tool_definitions(
                                        session_id=session_id,
                                        include_deferred=True,
                                    )
                                else:
                                    unlocked_defs = self.firewall.get_tool_definitions(
                                        session_id=session_id,
                                        task_intent=req_cat,
                                    )
                                existing_names = _extract_allowed_tool_names(turn_tools)
                                for d in unlocked_defs:
                                    d_name = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
                                    if d_name and d_name not in existing_names:
                                        turn_tools.append(d)
                                        existing_names.add(d_name)

                            if isinstance(tool_result, dict) and "_multimodal_image_url" in tool_result:
                                res_str = str(tool_result.get("summary") or "Captured screen image.")
                            elif hasattr(tool_result, "stdout") and hasattr(tool_result, "stderr"):
                                res_str = tool_result.stdout
                                if tool_result.stderr:
                                    res_str += f"\n[stderr]: {tool_result.stderr}"
                            else:
                                res_str = str(tool_result)
                        else:
                            raise RuntimeError(f"No execution firewall configured to run tool '{tc.name}'.")

                    except PermissionDeniedError as pde:
                        is_error = True
                        safe_err = sanitize_error_message(pde)
                        res_str = f"Permission denied for tool '{tc.name}': {safe_err}"
                        low_err = safe_err.lower()
                        if "approval denied" in low_err or "rejected" in low_err:
                            res_str += (
                                " The user explicitly denied this action. Do not retry it or attempt a workaround "
                                "with another tool; acknowledge the denial and ask how the user wants to proceed."
                            )
                        elif "timed out" in low_err:
                            res_str += (
                                " Approval timed out waiting for user response. Do not retry it immediately "
                                "or attempt a workaround; inform the user and ask them to try again when ready."
                            )
                    except Exception as err:
                        is_error = True
                        safe_err = sanitize_error_message(err)
                        res_str = f"Error executing tool '{tc.name}': {safe_err}"

                    # Cache result for within-response deduplication and across-turn duplicate IDs
                    response_call_cache[dedup_key] = res_str
                    if tc.id:
                        executed_id_cache[tc.id] = res_str

                    tool_failed = is_error
                    res_low_chk = res_str.lower()
                    is_status_tool = (
                        tc.name.startswith("uia_")
                        or tc.name in ("powershell_exec", "run_build_tests", "focus_application", "open_application")
                    )
                    has_nonzero_exit = (
                        tool_result is not None
                        and hasattr(tool_result, "exit_code")
                        and int(getattr(tool_result, "exit_code", 0) or 0) != 0
                    )
                    if not tool_failed:
                        if has_nonzero_exit:
                            tool_failed = True
                        elif is_status_tool and (
                            "no window found" in res_low_chk
                            or "readback mismatch" in res_low_chk
                            or "command not allowed" in res_low_chk
                            or "permission denied" in res_low_chk
                            or "error executing tool" in res_low_chk
                            or bool(re.search(r"['\"]?exit_code['\"]?\s*[:=]\s*[1-9]\d*", res_low_chk))
                        ):
                            tool_failed = True
                    if tool_failed:
                        failed_tool_records.append({"tool": tc.name, "detail": res_str.strip()[:240]})

                    if not is_error and (
                        tc.name in ("run_build_tests", "powershell_exec")
                        or (tool_result is not None and hasattr(tool_result, "stdout"))
                    ):
                        if res_str.strip():
                            program_output_records.append((tc.name, res_str.strip()))

                    safe_res_for_llm = (
                        _sanitize_tool_output_tags(res_str)
                        if fallback_parsing_active
                        else res_str
                    )
                    tool_msg_exec = ChatMessage(
                        role=Role.TOOL,
                        content=safe_res_for_llm,
                        name=tc.name,
                        tool_call_id=tc.id or None,
                    )
                    history.append(tool_msg_exec)
                    working_history.append(tool_msg_exec.model_copy(deep=True))
                    if not is_error and isinstance(tool_result, dict) and "_multimodal_image_url" in tool_result:
                        pending_image_blocks.append({"type": "text", "text": f"[Screen capture from {tc.name}]"})
                        pending_image_blocks.append({
                            "type": "image_url",
                            "image_url": {"url": tool_result["_multimodal_image_url"]},
                        })
                    total_tool_calls_executed += 1

                    # Mid-loop Stage 1 micro-compaction + Stage 2/3 escalation if tool outputs exceed budget
                    if (
                        self.compactor
                        and isinstance(dynamic_budget, int)
                        and estimate_history_tokens(working_history) > dynamic_budget
                    ):
                        _hysteresis_target = max(0, dynamic_budget - 512)
                        if not _truncate_newest_tool_output(working_history, _hysteresis_target):
                            working_history = self.compactor.micro_compact(working_history)
                            if estimate_history_tokens(working_history) > dynamic_budget:
                                working_history, _ = await self.compactor.compact(
                                    working_history,
                                    budget_override=dynamic_budget,
                                    session_id=session_id,
                                )

                    tool_dur_ms = round(max(0.0, (time.perf_counter() - t_tool_start) * 1000.0), 2)
                    scrubbed_res = sanitize_error_message(res_str)
                    tool_outcome_records.append({
                        "name": tc.name,
                        "status": "error" if is_error else "ok",
                        "summary": scrubbed_res[:160].replace("\n", " "),
                    })
                    env_metrics: Dict[str, Any] = {"duration_ms": tool_dur_ms, "cached": False}
                    if not is_error and tc.name == "http_fetch":
                        try:
                            fetched_meta = json.loads(res_str)
                            if isinstance(fetched_meta, dict):
                                env_metrics["trust_tier"] = str(fetched_meta.get("trust_tier") or "web_cited")
                                if fetched_meta.get("url"):
                                    env_metrics["source_url"] = str(fetched_meta["url"])
                                if fetched_meta.get("content_sha256"):
                                    env_metrics["content_sha256"] = str(fetched_meta["content_sha256"])
                        except Exception:
                            pass
                    env = ToolResultEnvelope(
                        tool_name=tc.name,
                        status="failed" if is_error else "completed",
                        summary=scrubbed_res[:2048],
                        metrics=env_metrics,
                    )
                    exec_evt = ToolExecuted(
                        tool_call=tc,
                        result=res_str,
                        is_cached=False,
                        is_error=is_error,
                        envelope=env,
                        duration_ms=tool_dur_ms,
                    )
                    await _emit_and_yield(exec_evt)
                    yield exec_evt

                if pending_image_blocks:
                    working_history.append(ChatMessage(role=Role.USER, content=pending_image_blocks))

                status_thinking = StatusUpdate(status="Thinking...")
                await _emit_and_yield(status_thinking)
                yield status_thinking

                # SEC-01-C: If tool-turn limit reached, request one final assistant response with tools disabled
                if turn_counter >= self.max_tool_turns:
                    _transition_state(TurnState.FINALIZING, "Finalizing response with tools disabled")
                    finalizing_evt = StatusUpdate(status="Finalizing response...")
                    await _emit_and_yield(finalizing_evt)
                    yield finalizing_evt
                    turn_notices.append(TOOL_TURN_LIMIT_NOTE)
                    limit_note_evt = StatusUpdate(status=TOOL_TURN_LIMIT_NOTE, notice=True)
                    await _emit_and_yield(limit_note_evt)
                    yield limit_note_evt

                    working_history.append(
                        ChatMessage(
                            role=Role.USER,
                            content="Answer now using the tool results above and say what you could not complete.",
                        )
                    )

                    final_reply = []
                    final_t0 = time.perf_counter()
                    final_sub_usage: Optional[Dict[str, Any]] = None
                    final_sub_model: Optional[str] = None
                    try:
                        async for chunk in self.gateway.stream_chat(working_history, **self._stream_kwargs(None)):
                            if _is_cancelled():
                                _transition_state(TurnState.CANCELLED, _get_cancel_reason())
                                evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=turn_counter)
                                await _emit_and_yield(evt_cancel)
                                yield evt_cancel
                                return

                            c_model = getattr(chunk, "model", None)
                            if isinstance(c_model, str) and c_model:
                                final_sub_model = c_model
                            c_usage = getattr(chunk, "usage", None)
                            if isinstance(c_usage, dict) and c_usage:
                                final_sub_usage = c_usage

                            if chunk.text_delta:
                                final_reply.append(chunk.text_delta)
                                total_tokens_streamed += 1
                                tok_evt = TokenChunk(text=chunk.text_delta)
                                await _emit_and_yield(tok_evt)
                                yield tok_evt
                        total_gen_ms += max(0.0, (time.perf_counter() - final_t0) * 1000.0)
                        _fold_subturn_usage(final_sub_usage, final_sub_model)
                        final_text = "".join(final_reply)
                        if not final_text.strip():
                            summary_lines = ["Reached max tool turns. Tool call summary:"]
                            for idx_rec, rec in enumerate(tool_outcome_records, 1):
                                summary_lines.append(
                                    f"{idx_rec}. {rec['name']} -> {rec['status']}: {rec['summary']}"
                                )
                            if not tool_outcome_records:
                                summary_lines.append("(no tool calls recorded)")
                            final_text = "\n".join(summary_lines)
                            tok_evt = TokenChunk(text=final_text)
                            await _emit_and_yield(tok_evt)
                            yield tok_evt
                        if final_text:
                            final_end_msg = ChatMessage(role=Role.ASSISTANT, content=final_text)
                            history.append(final_end_msg)
                            working_history.append(final_end_msg.model_copy(deep=True))
                        _transition_state(TurnState.COMPLETED, "Turn finalized successfully")
                        comp_evt = TurnCompleted(
                            final_text=final_text,
                            tool_calls_executed=total_tool_calls_executed,
                            turn_counter=turn_counter,
                            usage=dict(usage_totals) if has_usage_data else {},
                            model=last_model,
                            gen_duration_ms=round(total_gen_ms, 2),
                            notices=list(turn_notices),
                        )
                        await _emit_and_yield(comp_evt)
                        yield comp_evt
                    except Exception as exc:
                        safe_exc = sanitize_error_message(exc)
                        if self.current_turn_report:
                            self.current_turn_report.last_error = safe_exc
                        _transition_state(TurnState.ERROR, safe_exc)
                        err_msg = f"\n[Error: {safe_exc}]"
                        tok_evt = TokenChunk(text=err_msg)
                        await _emit_and_yield(tok_evt)
                        yield tok_evt
                        comp_evt = TurnCompleted(
                            final_text=err_msg,
                            tool_calls_executed=total_tool_calls_executed,
                            turn_counter=turn_counter,
                        )
                        await _emit_and_yield(comp_evt)
                        yield comp_evt
                    break

        finally:
            if self.current_turn_report:
                self.current_turn_report.elapsed_seconds = time.perf_counter() - start_time
                self.current_turn_report.tool_calls_executed = total_tool_calls_executed
                self.current_turn_report.tokens_streamed = total_tokens_streamed
                self.current_turn_report.turn_counter = turn_counter


# Alias for AgentOrchestrator
AgentLoop = AgentOrchestrator


def detect_planning_intent(text: Optional[str]) -> Tuple[bool, Optional[str]]:
    """Compatibility re-export of detect_planning_intent from caelus.tasks.planner."""
    from caelus.tasks.planner import detect_planning_intent as _detect
    return _detect(text)

