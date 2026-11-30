"""Unified agent cognitive loop orchestrator service.

Extracts multi-turn tool calling, streaming chunk delta reassembly,
tool response formatting, deduplication, error dispatching, cancellation token handling,
turn state reporting, and loop termination into an uncoupled domain service emitting pure TurnEvents.
"""

from __future__ import annotations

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
from caelus.protocols import PermissionDeniedError
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall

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


def sanitize_error_message(err: Any) -> str:
    """Sanitizes an exception or error string to scrub credentials and sensitive local paths."""
    text = str(err)
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED_SECRET]", text)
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

    def cancel(self, reason: str = "Turn cancelled by user") -> None:
        """Flags cancellation with an optional diagnostic reason."""
        self._cancelled = True
        self._reason = reason
        self._event.set()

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


@dataclass
class TurnReset(TurnEvent):
    """Emitted when the model gateway signals a turn reset (e.g. failover retry)."""
    pass


@dataclass
class TokenChunk(TurnEvent):
    """Emitted when a streaming token or text chunk is received."""
    text: str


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


@dataclass
class StatusUpdate(TurnEvent):
    """Status lifecycle event (e.g. 'Thinking...', 'Executing <tool>...', 'Finalizing response...')."""
    status: str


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
class TurnCompleted(TurnEvent):
    """Emitted when the multi-turn loop completes for this turn."""
    final_text: str
    tool_calls_executed: int
    turn_counter: int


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
    ) -> None:
        self.gateway = gateway
        self.firewall = firewall
        self.compactor = compactor
        self.max_tool_turns = max_tool_turns
        self.last_compaction_error: Optional[str] = None
        self.current_state: TurnState = TurnState.IDLE
        self.current_turn_report: Optional[TurnStateReport] = None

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
        initial_turn_id = f"{turn_id_prefix or 'turn'}-{len(history)}-0"
        total_tokens_streamed = 0
        total_tool_calls_executed = 0
        turn_counter = 0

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
            if event_callback is not None:
                res = event_callback(event)
                if inspect.isawaitable(res):
                    await res

        # Check early cancellation
        if _is_cancelled():
            _transition_state(TurnState.CANCELLED, _get_cancel_reason())
            evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=0)
            await _emit_and_yield(evt_cancel)
            yield evt_cancel
            return

        # 1. Project history non-destructively for active model & tools (raw history stays intact)
        self.last_compaction_error = None
        initial_tools = tools if tools is not None else (self.firewall.get_tool_definitions() if self.firewall else None)
        model_num_ctx: Optional[int] = None
        try:
            policy_val = getattr(getattr(self.gateway, "policy", None), "value", "")
            if policy_val == "cloud_only":
                cand_ctx = getattr(getattr(self.gateway, "openrouter", None), "context_window", None)
            else:
                cand_ctx = getattr(getattr(getattr(self.gateway, "ollama", None), "inference_config", None), "num_ctx", None)
            if isinstance(cand_ctx, int) and not isinstance(cand_ctx, bool) and cand_ctx > 0:
                model_num_ctx = cand_ctx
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

                active_tools = tools if tools is not None else (self.firewall.get_tool_definitions() if self.firewall else None)

                full_reply: List[str] = []
                completed_tool_calls: List[ToolCall] = []
                current_streaming_call: Optional[ToolCall] = None
                response_call_cache: Dict[str, str] = {}

                _transition_state(TurnState.STREAMING_LLM, f"Streaming LLM iteration {turn_counter}")

                try:
                    async for chunk in self.gateway.stream_chat(working_history, tools=active_tools):
                        if _is_cancelled():
                            _transition_state(TurnState.CANCELLED, _get_cancel_reason())
                            evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=turn_counter)
                            await _emit_and_yield(evt_cancel)
                            yield evt_cancel
                            return

                        if isinstance(chunk, TurnReset) or getattr(chunk, "reset_turn", False):
                            full_reply.clear()
                            completed_tool_calls.clear()
                            current_streaming_call = None
                            evt_reset = TurnReset()
                            await _emit_and_yield(evt_reset)
                            yield evt_reset
                            if isinstance(chunk, TurnReset):
                                continue

                        if getattr(chunk, "text_delta", None):
                            full_reply.append(chunk.text_delta)
                            total_tokens_streamed += 1
                            evt_chunk = TokenChunk(text=chunk.text_delta)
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
                            else:
                                current_streaming_call = tc.model_copy()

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
                    err_msg = f"\n[Error: {safe_err}]"
                    tok_evt = TokenChunk(text=err_msg)
                    await _emit_and_yield(tok_evt)
                    yield tok_evt
                    evt_done = TurnCompleted(
                        final_text=err_msg,
                        tool_calls_executed=total_tool_calls_executed,
                        turn_counter=turn_counter,
                    )
                    await _emit_and_yield(evt_done)
                    yield evt_done
                    return

                if current_streaming_call is not None:
                    completed_tool_calls.append(current_streaming_call)
                    current_streaming_call = None

                reply_text = "".join(full_reply)

                if not completed_tool_calls:
                    if reply_text:
                        final_asst = ChatMessage(role=Role.ASSISTANT, content=reply_text)
                        history.append(final_asst)
                        working_history.append(final_asst.model_copy(deep=True))
                    _transition_state(TurnState.COMPLETED, "Response completed without tool calls")
                    evt_done = TurnCompleted(
                        final_text=reply_text,
                        tool_calls_executed=total_tool_calls_executed,
                        turn_counter=turn_counter,
                    )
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

                for idx, tc in enumerate(completed_tool_calls):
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
                        tool_msg_cached = ChatMessage(
                            role=Role.TOOL,
                            content=cached_result,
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
                            working_history = self.compactor.micro_compact(working_history)
                            if estimate_history_tokens(working_history) > dynamic_budget:
                                working_history, _ = await self.compactor.compact(
                                    working_history,
                                    budget_override=dynamic_budget,
                                    session_id=session_id,
                                )
                        exec_evt = ToolExecuted(tool_call=tc, result=cached_result, is_cached=True, is_error=False)
                        await _emit_and_yield(exec_evt)
                        yield exec_evt
                        continue

                    status_evt = StatusUpdate(status=f"Executing {tc.name}...")
                    await _emit_and_yield(status_evt)
                    yield status_evt

                    res_str = ""
                    is_error = False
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

                            if hasattr(tool_result, "stdout") and hasattr(tool_result, "stderr"):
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
                    except Exception as err:
                        is_error = True
                        safe_err = sanitize_error_message(err)
                        res_str = f"Error executing tool '{tc.name}': {safe_err}"

                    # Cache result for within-response deduplication and across-turn duplicate IDs
                    response_call_cache[dedup_key] = res_str
                    if tc.id:
                        executed_id_cache[tc.id] = res_str

                    tool_msg_exec = ChatMessage(
                        role=Role.TOOL,
                        content=res_str,
                        name=tc.name,
                        tool_call_id=tc.id or None,
                    )
                    history.append(tool_msg_exec)
                    working_history.append(tool_msg_exec.model_copy(deep=True))
                    total_tool_calls_executed += 1

                    # Mid-loop Stage 1 micro-compaction + Stage 2/3 escalation if tool outputs exceed budget
                    if (
                        self.compactor
                        and isinstance(dynamic_budget, int)
                        and estimate_history_tokens(working_history) > dynamic_budget
                    ):
                        working_history = self.compactor.micro_compact(working_history)
                        if estimate_history_tokens(working_history) > dynamic_budget:
                            working_history, _ = await self.compactor.compact(
                                working_history,
                                budget_override=dynamic_budget,
                                session_id=session_id,
                            )

                    exec_evt = ToolExecuted(tool_call=tc, result=res_str, is_cached=False, is_error=is_error)
                    await _emit_and_yield(exec_evt)
                    yield exec_evt

                status_thinking = StatusUpdate(status="Thinking...")
                await _emit_and_yield(status_thinking)
                yield status_thinking

                # SEC-01-C: If tool-turn limit reached, request one final assistant response with tools disabled
                if turn_counter >= self.max_tool_turns:
                    _transition_state(TurnState.FINALIZING, "Finalizing response with tools disabled")
                    finalizing_evt = StatusUpdate(status="Finalizing response...")
                    await _emit_and_yield(finalizing_evt)
                    yield finalizing_evt

                    final_reply = []
                    try:
                        async for chunk in self.gateway.stream_chat(working_history, tools=None):
                            if _is_cancelled():
                                _transition_state(TurnState.CANCELLED, _get_cancel_reason())
                                evt_cancel = TurnCancelled(reason=_get_cancel_reason(), turn_counter=turn_counter)
                                await _emit_and_yield(evt_cancel)
                                yield evt_cancel
                                return

                            if chunk.text_delta:
                                final_reply.append(chunk.text_delta)
                                total_tokens_streamed += 1
                                tok_evt = TokenChunk(text=chunk.text_delta)
                                await _emit_and_yield(tok_evt)
                                yield tok_evt
                        final_text = "".join(final_reply)
                        if final_text:
                            final_end_msg = ChatMessage(role=Role.ASSISTANT, content=final_text)
                            history.append(final_end_msg)
                            working_history.append(final_end_msg.model_copy(deep=True))
                        _transition_state(TurnState.COMPLETED, "Turn finalized successfully")
                        comp_evt = TurnCompleted(
                            final_text=final_text,
                            tool_calls_executed=total_tool_calls_executed,
                            turn_counter=turn_counter,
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

