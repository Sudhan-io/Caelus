"""Proactive intelligence engine with 5-level autonomy boundaries and resource yielding."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Awaitable, Callable, Dict, List, Optional

from caelus.core.event_bus import EventBus, EventMessage
from caelus.protocols import PermissionDeniedError
from caelus.tasks.storage import TaskStorage
from caelus.types import PermissionTier

logger = logging.getLogger(__name__)


class AutonomyLevel(IntEnum):
    """5-level proactive autonomy policy scale."""

    OBSERVE = 1
    RECOMMEND = 2
    PREPARE = 3
    EXECUTE_WITH_PERMISSION = 4
    AUTONOMOUS = 5


@dataclass(slots=True)
class ProactiveEvaluationResult:
    """Outcome of evaluating a single proactive rule."""

    rule_id: str
    triggered: bool
    effective_level: int
    action_taken: str
    notification_id: Optional[str] = None
    approval_required: bool = False
    approved: Optional[bool] = None
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "triggered": self.triggered,
            "effective_level": self.effective_level,
            "action_taken": self.action_taken,
            "notification_id": self.notification_id,
            "approval_required": self.approval_required,
            "approved": self.approved,
            "error": self.error,
        }


class ProactiveEngine:
    """Coordinates scheduled, event-driven, and goal-deadline triggers under fail-closed policies."""

    def __init__(
        self,
        *,
        event_bus: EventBus,
        task_storage: TaskStorage,
        approval_manager: Any = None,
        ipc_push_fn: Optional[Callable[[str, Dict[str, Any]], Awaitable[None] | None]] = None,
        action_executor_fn: Optional[Callable[[Dict[str, Any], Dict[str, Any]], Awaitable[Any] | Any]] = None,
        is_busy_fn: Optional[Callable[[], bool]] = None,
        is_quarantined_fn: Optional[Callable[[], bool]] = None,
        should_throttle_fn: Optional[Callable[[], bool]] = None,
        tick_interval_s: float = 30.0,
    ) -> None:
        self.event_bus = event_bus
        self.task_storage = task_storage
        self.approval_manager = approval_manager
        self.ipc_push_fn = ipc_push_fn
        self.action_executor_fn = action_executor_fn
        self.is_busy_fn = is_busy_fn or (lambda: False)
        self.is_quarantined_fn = is_quarantined_fn or (lambda: False)
        self.should_throttle_fn = should_throttle_fn or (lambda: False)
        self.tick_interval_s = max(1.0, float(tick_interval_s))
        self._running = False
        self._loop_task: Optional[asyncio.Task[None]] = None
        self._sub_id: Optional[str] = None
        self._yield_count = 0

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        if self._sub_id is None:
            self._sub_id = self.event_bus.subscribe("*", self._on_event)
        try:
            loop = asyncio.get_running_loop()
            self._loop_task = loop.create_task(self._tick_loop())
        except RuntimeError:
            self._loop_task = None

    async def stop(self) -> None:
        self._running = False
        if self._sub_id is not None:
            self.event_bus.unsubscribe(self._sub_id)
            self._sub_id = None
        if self._loop_task is not None and not self._loop_task.done():
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
            self._loop_task = None

    def _should_yield(self) -> Optional[str]:
        if self.is_quarantined_fn():
            return "quarantine"
        if self.is_busy_fn():
            return "active_turns"
        if self.should_throttle_fn():
            return "resource_throttle"
        return None

    async def _tick_loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(self.tick_interval_s)
                if not self._running:
                    break
                await self.run_tick()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.warning("ProactiveEngine tick error: %s", exc)

    async def _on_event(self, msg: EventMessage) -> None:
        if msg.topic.startswith("proactive."):
            return
        yield_reason = self._should_yield()
        if yield_reason is not None:
            self._yield_count += 1
            return

        rules = self.task_storage.list_proactive_rules(enabled_only=True)
        for rule in rules:
            if rule.get("trigger_type") != "event":
                continue
            spec = rule.get("trigger_spec") or {}
            expected_topic = str(spec.get("topic") or "").strip()
            if expected_topic and expected_topic != msg.topic:
                continue
            await self.evaluate_rule(rule, event_context=msg.to_dict())

    async def run_tick(self, *, force: bool = False) -> Dict[str, Any]:
        """Evaluates scheduled (cron/interval) and goal_deadline rules."""
        if not force:
            yield_reason = self._should_yield()
            if yield_reason is not None:
                self._yield_count += 1
                return {
                    "yielded": True,
                    "reason": yield_reason,
                    "evaluated": 0,
                    "results": [],
                }
        elif self.is_quarantined_fn():
            return {
                "yielded": True,
                "reason": "quarantine",
                "evaluated": 0,
                "results": [],
            }

        now = time.time()
        rules = self.task_storage.list_proactive_rules(enabled_only=True)
        results: List[Dict[str, Any]] = []

        for rule in rules:
            rtype = str(rule.get("trigger_type") or "")
            spec = rule.get("trigger_spec") or {}
            last_at = float(rule.get("last_triggered_at") or 0.0)

            if rtype in {"cron", "interval"}:
                interval_s = max(1.0, float(spec.get("interval_seconds", 300.0)))
                if force or (now - last_at) >= interval_s:
                    res = await self.evaluate_rule(rule, event_context={"tick_at": now})
                    results.append(res.to_dict())
            elif rtype == "goal_deadline":
                due_ts = spec.get("deadline_ts")
                window_s = float(spec.get("lead_seconds", 3600.0))
                if due_ts is not None:
                    remaining = float(due_ts) - now
                    if remaining <= window_s and (force or (now - last_at) >= 300.0):
                        res = await self.evaluate_rule(
                            rule,
                            event_context={"deadline_ts": float(due_ts), "remaining_seconds": remaining},
                        )
                        results.append(res.to_dict())

        return {
            "yielded": False,
            "evaluated": len(results),
            "results": results,
        }

    def _effective_autonomy_level(self, rule: Dict[str, Any]) -> int:
        """Enforces fail-closed 5-level autonomy boundary rules.

        - Default floor is Level 1-2 (Observe/Recommend).
        - Level 5 (Autonomous) is ONLY permitted when `user_signed=True` AND `permission_tier == 1`.
        - Any Tier >= 2 rule claiming Level 5 is downgraded to Level 4 (`EXECUTE_WITH_PERMISSION`)
          so it cannot bypass `ApprovalManager` / `APPROVAL_REQUEST`.
        """
        raw_level = int(rule.get("autonomy_level", AutonomyLevel.RECOMMEND))
        level = max(int(AutonomyLevel.OBSERVE), min(int(AutonomyLevel.AUTONOMOUS), raw_level))
        tier = int(rule.get("permission_tier", 1))
        user_signed = bool(rule.get("user_signed", False))

        if level >= int(AutonomyLevel.AUTONOMOUS):
            if not user_signed or tier > 1:
                return int(AutonomyLevel.EXECUTE_WITH_PERMISSION)
        return level

    async def _emit_ipc_push(self, event_type: str, data: Dict[str, Any]) -> None:
        if self.ipc_push_fn is None:
            return
        try:
            maybe = self.ipc_push_fn(event_type, data)
            if asyncio.iscoroutine(maybe):
                await maybe
        except Exception as exc:
            logger.debug("Proactive IPC push failed: %s", exc)

    async def evaluate_rule(
        self,
        rule: Dict[str, Any],
        *,
        event_context: Optional[Dict[str, Any]] = None,
    ) -> ProactiveEvaluationResult:
        """Evaluates a triggered proactive rule according to its 5-level autonomy policy."""
        rule_id = str(rule.get("id") or "")
        rule_name = str(rule.get("name") or rule_id)
        tier = int(rule.get("permission_tier", 1))
        effective_level = self._effective_autonomy_level(rule)
        context = dict(event_context or {})
        action_spec = dict(rule.get("action_spec") or {})
        now = time.time()

        if self.is_quarantined_fn():
            return ProactiveEvaluationResult(
                rule_id=rule_id,
                triggered=False,
                effective_level=effective_level,
                action_taken="blocked_quarantine",
                error="Quarantine mode active",
            )

        self.task_storage.mark_proactive_rule_triggered(rule_id, now)

        # Level 1: Observe only
        if effective_level == int(AutonomyLevel.OBSERVE):
            await self.event_bus.publish(
                "proactive.observed",
                {"rule_id": rule_id, "rule_name": rule_name, "context": context},
                source="proactive",
            )
            return ProactiveEvaluationResult(
                rule_id=rule_id,
                triggered=True,
                effective_level=effective_level,
                action_taken="observed",
            )

        # Level 2: Recommend (notification + EVENT_PUSH)
        title = str(action_spec.get("title") or f"Proactive recommendation: {rule_name}")
        body = str(action_spec.get("body") or f"Rule '{rule_name}' triggered ({rule.get('trigger_type')}).")

        if effective_level == int(AutonomyLevel.RECOMMEND):
            notif = self.task_storage.create_proactive_notification(
                rule_id=rule_id,
                level=effective_level,
                title=title,
                body=body,
                payload={"context": context, "action_spec": action_spec},
            )
            await self.event_bus.publish(
                "proactive.notification",
                notif,
                source="proactive",
            )
            await self._emit_ipc_push("PROACTIVE_NOTIFICATION", notif)
            return ProactiveEvaluationResult(
                rule_id=rule_id,
                triggered=True,
                effective_level=effective_level,
                action_taken="recommended",
                notification_id=notif["id"],
            )

        # Level 3: Prepare (emit proposal notification + APPROVAL_REQUEST event, do not execute)
        if effective_level == int(AutonomyLevel.PREPARE):
            notif = self.task_storage.create_proactive_notification(
                rule_id=rule_id,
                level=effective_level,
                title=f"Prepared action: {title}",
                body=body,
                status="pending_approval",
                payload={"context": context, "action_spec": action_spec, "tier": tier},
            )
            await self.event_bus.publish(
                "proactive.approval_proposed",
                notif,
                source="proactive",
            )
            await self._emit_ipc_push("APPROVAL_REQUEST", {
                "source": "proactive",
                "rule_id": rule_id,
                "notification_id": notif["id"],
                "title": notif["title"],
                "body": body,
                "permission_tier": tier,
                "action_spec": action_spec,
            })
            return ProactiveEvaluationResult(
                rule_id=rule_id,
                triggered=True,
                effective_level=effective_level,
                action_taken="prepared_approval_proposal",
                notification_id=notif["id"],
                approval_required=True,
            )

        # Level 4: Execute with explicit permission (or downgraded Level 5 Tier >= 2)
        if effective_level == int(AutonomyLevel.EXECUTE_WITH_PERMISSION):
            notif = self.task_storage.create_proactive_notification(
                rule_id=rule_id,
                level=effective_level,
                title=f"Approval required: {title}",
                body=body,
                status="pending_approval",
                payload={"context": context, "action_spec": action_spec, "tier": tier},
            )
            await self.event_bus.publish(
                "proactive.approval_proposed",
                notif,
                source="proactive",
            )
            await self._emit_ipc_push("APPROVAL_REQUEST", {
                "source": "proactive",
                "rule_id": rule_id,
                "notification_id": notif["id"],
                "title": notif["title"],
                "body": body,
                "permission_tier": tier,
                "action_spec": action_spec,
            })

            approved = False
            if self.approval_manager is not None:
                try:
                    tier_map = {
                        1: PermissionTier.TIER_1_READ_ONLY,
                        2: PermissionTier.TIER_2_MUTATION,
                        3: PermissionTier.TIER_3_HIGH_IMPACT,
                        4: PermissionTier.PROHIBITED,
                    }
                    perm_tier = tier_map.get(max(1, min(4, tier)), PermissionTier.TIER_2_MUTATION)
                    token = await self.approval_manager.request_approval(
                        tool_name=f"proactive.{rule.get('action_type') or 'action'}",
                        arguments={"rule_id": rule_id, "action_spec": action_spec, "context": context},
                        tier=perm_tier,
                        reason=body,
                    )
                    approved = token is not None
                except PermissionDeniedError:
                    approved = False
                except Exception as exc:
                    return ProactiveEvaluationResult(
                        rule_id=rule_id,
                        triggered=True,
                        effective_level=effective_level,
                        action_taken="approval_error",
                        notification_id=notif["id"],
                        approval_required=True,
                        approved=False,
                        error=str(exc),
                    )

            if not approved:
                return ProactiveEvaluationResult(
                    rule_id=rule_id,
                    triggered=True,
                    effective_level=effective_level,
                    action_taken="queued_for_approval",
                    notification_id=notif["id"],
                    approval_required=True,
                    approved=False,
                )

            if self.action_executor_fn is not None:
                maybe = self.action_executor_fn(rule, context)
                if asyncio.iscoroutine(maybe):
                    await maybe
            return ProactiveEvaluationResult(
                rule_id=rule_id,
                triggered=True,
                effective_level=effective_level,
                action_taken="executed_after_approval",
                notification_id=notif["id"],
                approval_required=True,
                approved=True,
            )

        # Level 5: Autonomous (only reachable for user_signed=True & Tier 1 safe actions)
        if self.action_executor_fn is not None:
            maybe = self.action_executor_fn(rule, context)
            if asyncio.iscoroutine(maybe):
                await maybe
        notif = self.task_storage.create_proactive_notification(
            rule_id=rule_id,
            level=effective_level,
            title=title,
            body=body,
            status="executed",
            payload={"context": context, "action_spec": action_spec, "autonomous": True},
        )
        await self.event_bus.publish("proactive.executed", notif, source="proactive")
        await self._emit_ipc_push("PROACTIVE_NOTIFICATION", notif)
        return ProactiveEvaluationResult(
            rule_id=rule_id,
            triggered=True,
            effective_level=effective_level,
            action_taken="executed_autonomous_tier1",
            notification_id=notif["id"],
            approval_required=False,
            approved=True,
        )
