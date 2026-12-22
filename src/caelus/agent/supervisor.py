"""Bounded SubagentSupervisor for hierarchical specialist delegation in CAELUS."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Deque, Dict, FrozenSet, List, Optional, Sequence, Tuple, TYPE_CHECKING

from caelus.agent.orchestrator import (
    AgentOrchestrator,
    CancellationToken,
    TokenChunk,
    ToolExecuted,
    TurnCancelled,
    TurnCompleted,
    TurnError,
)
from caelus.companions.personality import get_companion
from caelus.companions.roles import (
    SpecialistRoleId,
    compose_system_prompt,
    get_specialist_role,
    min_permission_tier,
    normalize_role_id,
)
from caelus.gateway.router import RoutingPolicy
from caelus.protocols import PermissionDeniedError
from caelus.types import ChatMessage, PermissionTier, Role

if TYPE_CHECKING:
    from caelus.memory.context_compactor import ContextCompactor
    from caelus.security.firewall import ExecutionFirewall
    from caelus.tasks.storage import TaskStorage

logger = logging.getLogger(__name__)

MAX_DELEGATION_DEPTH = 2
MAX_LOCAL_CONCURRENT_SUBAGENTS = 1
MAX_CLOUD_CONCURRENT_SUBAGENTS = 3


@dataclass
class SubagentTaskSpec:
    """Bounded work order delegated from a parent agent to a specialist subagent."""

    target_role: str
    objective: str
    context_slice: str = ""
    companion_id: Optional[str] = None
    max_tool_turns: int = 4
    max_tokens: Optional[int] = 1024
    timeout_seconds: float = 90.0
    expected_format: Optional[str] = None  # e.g. "json" or None


@dataclass
class SubagentRunResult:
    """Structured result, validation status, and telemetry of a child subagent execution."""

    run_id: str
    parent_session_id: str
    child_session_id: str
    parent_role: str
    target_role: str
    depth: int
    status: str  # "completed" | "failed" | "cancelled" | "denied" | "timeout"
    output: str = ""
    validated: bool = False
    validation_note: str = ""
    tools_used: List[str] = field(default_factory=list)
    token_usage: Dict[str, int] = field(default_factory=dict)
    duration_ms: float = 0.0
    error: Optional[str] = None
    created_at: float = field(default_factory=time.time)
    completed_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "run_id": self.run_id,
            "parent_session_id": self.parent_session_id,
            "child_session_id": self.child_session_id,
            "parent_role": self.parent_role,
            "target_role": self.target_role,
            "depth": self.depth,
            "status": self.status,
            "output": self.output,
            "validated": self.validated,
            "validation_note": self.validation_note,
            "tools_used": list(self.tools_used),
            "token_usage": dict(self.token_usage),
            "duration_ms": self.duration_ms,
            "error": self.error,
            "created_at": self.created_at,
            "completed_at": self.completed_at,
        }


def validate_subagent_output(output: str, expected_format: Optional[str] = None) -> Tuple[bool, str]:
    """Validates delegated child output for completeness and optional structured format."""
    cleaned = (output or "").strip()
    if not cleaned:
        return False, "Subagent produced empty output."
    if expected_format and expected_format.lower() == "json":
        try:
            json.loads(cleaned)
            return True, "Valid JSON output."
        except Exception as exc:
            return False, f"Expected valid JSON output: {exc}"
    return True, "Non-empty synthesis verified."


class SubagentSupervisor:
    """Supervises bounded, isolated, depth-limited specialist subagent execution."""

    def __init__(
        self,
        gateway: Any,
        firewall: "ExecutionFirewall",
        storage: Optional["TaskStorage"] = None,
        compactor: Optional["ContextCompactor"] = None,
        max_depth: int = MAX_DELEGATION_DEPTH,
        local_concurrency: int = MAX_LOCAL_CONCURRENT_SUBAGENTS,
        cloud_concurrency: int = MAX_CLOUD_CONCURRENT_SUBAGENTS,
        user_name: str = "",
    ) -> None:
        self.gateway = gateway
        self.firewall = firewall
        self.storage = storage
        self.compactor = compactor
        self.max_depth = max(1, int(max_depth))
        self._local_sem = asyncio.Semaphore(max(1, int(local_concurrency)))
        self._cloud_sem = asyncio.Semaphore(max(1, int(cloud_concurrency)))
        self.user_name = user_name
        self._active_children: Dict[str, List[CancellationToken]] = {}
        self._recent_runs: Deque[SubagentRunResult] = deque(maxlen=100)

    def _is_cloud_only_gateway(self) -> bool:
        policy = getattr(self.gateway, "policy", RoutingPolicy.LOCAL_ONLY)
        val = policy.value if hasattr(policy, "value") else str(policy)
        return str(val).lower() == RoutingPolicy.CLOUD_ONLY.value

    def cancel_children(self, parent_session_id: str, reason: str = "Parent turn cancelled") -> int:
        """Cascades cancellation immediately to all active child subagents under parent_session_id."""
        tokens = list(self._active_children.get(parent_session_id, []))
        cancelled = 0
        for tok in tokens:
            if not tok.is_cancelled:
                tok.cancel(reason)
                cancelled += 1
        return cancelled

    def list_runs(self, limit: int = 50, parent_session_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Returns recent/persisted subagent delegation telemetry."""
        if self.storage is not None and hasattr(self.storage, "list_subagent_runs"):
            try:
                return self.storage.list_subagent_runs(limit=limit, parent_session_id=parent_session_id)
            except Exception as exc:
                logger.debug("Falling back to in-memory subagent runs list: %s", exc)
        runs = list(self._recent_runs)
        if parent_session_id:
            runs = [r for r in runs if r.parent_session_id == parent_session_id]
        runs.sort(key=lambda r: r.created_at, reverse=True)
        return [r.to_dict() for r in runs[:limit]]

    def _persist_start(self, run: SubagentRunResult, objective: str) -> None:
        if self.storage is not None and hasattr(self.storage, "record_subagent_run"):
            try:
                self.storage.record_subagent_run(
                    run_id=run.run_id,
                    parent_session_id=run.parent_session_id,
                    child_session_id=run.child_session_id,
                    parent_role=run.parent_role,
                    target_role=run.target_role,
                    objective=objective,
                    depth=run.depth,
                    status=run.status,
                    created_at=run.created_at,
                )
            except Exception as exc:
                logger.debug("Could not persist subagent start record: %s", exc)

    def _persist_finish(self, run: SubagentRunResult) -> None:
        self._recent_runs.append(run)
        if self.storage is not None and hasattr(self.storage, "update_subagent_run"):
            try:
                self.storage.update_subagent_run(
                    run_id=run.run_id,
                    status=run.status,
                    output=run.output,
                    validated=run.validated,
                    validation_note=run.validation_note,
                    tools_used=run.tools_used,
                    token_usage=run.token_usage,
                    duration_ms=run.duration_ms,
                    error=run.error,
                    completed_at=run.completed_at,
                )
            except Exception as exc:
                logger.debug("Could not persist subagent completion record: %s", exc)

    async def delegate_subtask(
        self,
        spec: SubagentTaskSpec,
        *,
        parent_session_id: str = "default",
        parent_role_id: str = SpecialistRoleId.ADVISOR.value,
        depth: int = 1,
        parent_cancel_token: Optional[CancellationToken] = None,
        require_delegation_privilege: bool = True,
    ) -> SubagentRunResult:
        """Executes a single bounded specialist subagent with isolated context, RBAC ceiling, and cancel cascade."""
        p_role_canonical = normalize_role_id(parent_role_id)
        t_role_canonical = normalize_role_id(spec.target_role)
        p_policy = get_specialist_role(p_role_canonical)
        t_policy = get_specialist_role(t_role_canonical)

        run_id = f"sub-{uuid.uuid4().hex[:10]}"
        child_session_id = f"{parent_session_id}::sub:{run_id}"
        t0 = time.perf_counter()

        run = SubagentRunResult(
            run_id=run_id,
            parent_session_id=parent_session_id,
            child_session_id=child_session_id,
            parent_role=p_role_canonical,
            target_role=t_role_canonical,
            depth=depth,
            status="running",
            created_at=time.time(),
        )

        # Enforce depth & delegation permission fail-closed
        if depth > self.max_depth:
            msg = f"Delegation depth {depth} exceeds maximum allowed depth ({self.max_depth})."
            run.status = "denied"
            run.error = msg
            run.completed_at = time.time()
            self._persist_start(run, spec.objective)
            self._persist_finish(run)
            raise PermissionDeniedError(msg)

        if require_delegation_privilege and not p_policy.can_delegate:
            msg = f"Specialist role '{p_role_canonical}' does not hold delegation privilege."
            run.status = "denied"
            run.error = msg
            run.completed_at = time.time()
            self._persist_start(run, spec.objective)
            self._persist_finish(run)
            raise PermissionDeniedError(msg)

        if parent_cancel_token is not None and parent_cancel_token.is_cancelled:
            run.status = "cancelled"
            run.error = parent_cancel_token.reason or "Parent turn already cancelled"
            run.completed_at = time.time()
            self._persist_start(run, spec.objective)
            self._persist_finish(run)
            return run

        # Compute inherited ceiling (<= parent)
        parent_authorizer = getattr(self.firewall, "authorizer", None)
        inherited_tier_ceiling: PermissionTier = p_policy.max_permission_tier
        explicit_parent_allow_ceil: Optional[FrozenSet[str]] = None
        if parent_authorizer is not None:
            p_tier_ceil = getattr(parent_authorizer, "session_tier_ceilings", {}).get(parent_session_id)
            if p_tier_ceil is not None:
                inherited_tier_ceiling = min_permission_tier(inherited_tier_ceiling, p_tier_ceil)
            p_allow_ceil = getattr(parent_authorizer, "session_allowed_ceilings", {}).get(parent_session_id)
            if p_allow_ceil is not None:
                explicit_parent_allow_ceil = frozenset(p_allow_ceil)

        # If target_role allows tools parent didn't forbid except high-impact ceiling, tier ceiling governs cap.
        effective_ceiling = min_permission_tier(inherited_tier_ceiling, t_policy.max_permission_tier)
        if explicit_parent_allow_ceil is not None:
            child_allowed_ceiling: Optional[FrozenSet[str]] = (
                frozenset(t_policy.allowed_tools & explicit_parent_allow_ceil)
                if t_policy.allowed_tools is not None
                else explicit_parent_allow_ceil
            )
        else:
            child_allowed_ceiling = None

        child_token = CancellationToken()
        if parent_cancel_token is not None:
            parent_cancel_token.add_cancel_listener(lambda reason: child_token.cancel(reason))

        self._active_children.setdefault(parent_session_id, []).append(child_token)
        self._persist_start(run, spec.objective)

        if hasattr(self.firewall, "set_session_role"):
            self.firewall.set_session_role(child_session_id, t_role_canonical)
        if hasattr(self.firewall, "set_session_ceiling"):
            self.firewall.set_session_ceiling(
                child_session_id,
                max_tier=effective_ceiling,
                allowed_tools=child_allowed_ceiling,
            )

        sem = self._cloud_sem if self._is_cloud_only_gateway() else self._local_sem
        tools_used: List[str] = []
        reply_chunks: List[str] = []
        final_text = ""

        try:
            async with sem:
                if child_token.is_cancelled:
                    run.status = "cancelled"
                    run.error = child_token.reason or "Cancelled before execution"
                    return run

                companion = get_companion(spec.companion_id)
                sys_prompt = compose_system_prompt(companion, t_policy, user_name=self.user_name)
                sys_prompt += (
                    f"\n\n[DELEGATED SUBTASK — DEPTH {depth}/{self.max_depth}]\n"
                    f"Parent Role: {p_role_canonical.upper()} | Your Role: {t_role_canonical.upper()}\n"
                    f"Execute strictly within your scoped objective and report verifiable findings concisely."
                )

                user_body = spec.objective.strip()
                if spec.context_slice and spec.context_slice.strip():
                    user_body = f"Objective:\n{user_body}\n\nScoped Context:\n{spec.context_slice.strip()}"

                history = [
                    ChatMessage(role=Role.SYSTEM, content=sys_prompt),
                    ChatMessage(role=Role.USER, content=user_body),
                ]

                orch = AgentOrchestrator(
                    gateway=self.gateway,
                    firewall=self.firewall,
                    compactor=self.compactor,
                    max_tool_turns=max(1, int(spec.max_tool_turns)),
                    max_tokens=spec.max_tokens,
                )

                async def _execute_loop() -> None:
                    nonlocal final_text
                    async for ev in orch.run_turn(
                        history,
                        session_id=child_session_id,
                        cancellation_token=child_token,
                        turn_id_prefix=f"sub-{run_id}",
                    ):
                        if isinstance(ev, TokenChunk):
                            reply_chunks.append(ev.text)
                        elif isinstance(ev, ToolExecuted):
                            t_name = getattr(getattr(ev, "tool_call", None), "name", None)
                            if t_name and t_name not in tools_used:
                                tools_used.append(t_name)
                        elif isinstance(ev, TurnCompleted):
                            final_text = ev.final_text or "".join(reply_chunks)
                            run.token_usage = dict(ev.usage or {})
                        elif isinstance(ev, TurnCancelled):
                            run.status = "cancelled"
                            run.error = ev.reason
                        elif isinstance(ev, TurnError):
                            run.status = "failed"
                            run.error = ev.error

                exec_task = asyncio.create_task(_execute_loop())
                cancel_task = asyncio.create_task(child_token.wait())
                try:
                    done, pending = await asyncio.wait(
                        {exec_task, cancel_task},
                        timeout=max(0.1, float(spec.timeout_seconds)),
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if not done:
                        exec_task.cancel()
                        cancel_task.cancel()
                        await asyncio.gather(exec_task, cancel_task, return_exceptions=True)
                        raise asyncio.TimeoutError()
                    if cancel_task in done and not exec_task.done():
                        exec_task.cancel()
                        await asyncio.gather(exec_task, return_exceptions=True)
                        raise asyncio.CancelledError(child_token.reason or "Subagent cancelled")
                    cancel_task.cancel()
                    await asyncio.gather(cancel_task, return_exceptions=True)
                    if not exec_task.cancelled():
                        await exec_task
                finally:
                    for t in (exec_task, cancel_task):
                        if not t.done():
                            t.cancel()

                if run.status == "running":
                    output_text = (final_text or "".join(reply_chunks)).strip()
                    run.output = output_text
                    ok, note = validate_subagent_output(output_text, expected_format=spec.expected_format)
                    run.validated = ok
                    run.validation_note = note
                    run.status = "completed" if ok else "failed"
                    if not ok and not run.error:
                        run.error = note

        except asyncio.TimeoutError:
            child_token.cancel(f"Subagent {run_id} timed out after {spec.timeout_seconds}s")
            run.status = "timeout"
            run.error = f"Subagent timed out after {spec.timeout_seconds}s"
        except asyncio.CancelledError:
            run.status = "cancelled"
            run.error = child_token.reason or "Subagent cancelled"
        except PermissionDeniedError as pde:
            run.status = "denied"
            run.error = str(pde)
        except Exception as exc:
            run.status = "failed"
            run.error = str(exc)
        finally:
            run.tools_used = tools_used
            run.duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            run.completed_at = time.time()
            active_list = self._active_children.get(parent_session_id, [])
            if child_token in active_list:
                active_list.remove(child_token)
            if not active_list:
                self._active_children.pop(parent_session_id, None)
            if hasattr(self.firewall, "clear_session_scope"):
                self.firewall.clear_session_scope(child_session_id)
            self._persist_finish(run)

        return run

    async def delegate_batch(
        self,
        specs: Sequence[SubagentTaskSpec],
        *,
        parent_session_id: str = "default",
        parent_role_id: str = SpecialistRoleId.ADVISOR.value,
        depth: int = 1,
        parent_cancel_token: Optional[CancellationToken] = None,
        require_delegation_privilege: bool = True,
    ) -> Dict[str, Any]:
        """Executes multiple specialist subtasks respecting concurrency caps and validates outputs."""
        if not specs:
            return {"results": [], "all_validated": True, "aggregated_summary": ""}

        # Fail fast if delegation itself is denied before spawning tasks
        p_role = normalize_role_id(parent_role_id)
        p_policy = get_specialist_role(p_role)
        if depth > self.max_depth:
            raise PermissionDeniedError(
                f"Delegation depth {depth} exceeds maximum allowed depth ({self.max_depth})."
            )
        if require_delegation_privilege and not p_policy.can_delegate:
            raise PermissionDeniedError(
                f"Specialist role '{p_role}' does not hold delegation privilege."
            )

        tasks = [
            self.delegate_subtask(
                spec,
                parent_session_id=parent_session_id,
                parent_role_id=p_role,
                depth=depth,
                parent_cancel_token=parent_cancel_token,
                require_delegation_privilege=require_delegation_privilege,
            )
            for spec in specs
        ]
        results = await asyncio.gather(*tasks)
        all_ok = all(r.status == "completed" and r.validated for r in results)
        summary_lines = [
            f"[{r.target_role.upper()} | {r.status} | validated={r.validated}] {r.output or r.error or ''}".strip()
            for r in results
        ]
        return {
            "parent_session_id": parent_session_id,
            "parent_role": p_role,
            "all_validated": all_ok,
            "results": [r.to_dict() for r in results],
            "aggregated_summary": "\n\n".join(summary_lines),
        }
