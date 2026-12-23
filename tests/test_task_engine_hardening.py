"""Offline unit tests for Pass #8A: Task Planner & Executor hardening."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.protocols import PermissionDeniedError, ToolExecutionError
from caelus.tasks.executor import TaskExecutor, verify_postcondition
from caelus.tasks.models import (
    StepCompletedEvent,
    StepVerification,
    TaskPlan,
    TaskStatus,
    TaskStep,
    VerificationType,
)
from caelus.tasks.planner import parse_plan


def test_extract_json_strips_think_blocks_with_braces() -> None:
    raw = '<think>Consider {"bogus": true}</think>\n{"objective": "ok", "steps": [{"id": "s1", "title": "t1"}]}'
    plan = parse_plan(raw)
    assert plan.objective == "ok"
    assert len(plan.steps) == 1
    assert plan.steps[0].id == "s1"


def test_verify_postcondition_blocks_workspace_escape(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("secret data", encoding="utf-8")

    v_exists = StepVerification(type=VerificationType.FILE_EXISTS, target=str(outside))
    assert verify_postcondition(v_exists, workspace_root=ws) is False
    assert v_exists.passed is False
    assert "escapes workspace root" in (v_exists.message or "")

    v_contains = StepVerification(
        type=VerificationType.FILE_CONTAINS,
        target=str(outside),
        expected="secret",
    )
    assert verify_postcondition(v_contains, workspace_root=ws) is False
    assert v_contains.passed is False
    assert "escapes workspace root" in (v_contains.message or "")


def test_executor_tracks_dynamic_firewall_workspace_root(tmp_path: Path) -> None:
    fw = MagicMock()
    fw.workspace_root = tmp_path / "ws_a"
    fw.quarantine_mode = True
    fw.approval_manager = None

    executor = TaskExecutor(firewall=fw)
    assert executor.workspace_root == tmp_path / "ws_a"

    new_dir = tmp_path / "ws_b"
    fw.workspace_root = new_dir
    assert executor.workspace_root == new_dir


@pytest.mark.asyncio
async def test_executor_does_not_replan_on_permission_denied(tmp_path: Path) -> None:
    fw = MagicMock()
    fw.workspace_root = tmp_path
    fw.quarantine_mode = True
    fw.approval_manager = None
    fw.execute_tool = AsyncMock(side_effect=PermissionDeniedError("Approval denied: deny"))

    planner = MagicMock()
    planner.replan_failed_step = AsyncMock(return_value=[])

    executor = TaskExecutor(firewall=fw, planner=planner, max_replan_attempts=2)
    plan = TaskPlan(
        objective="Write protected file",
        approved=True,
        steps=[
            TaskStep(
                id="step-1",
                title="Write",
                tool_name="write_file",
                arguments={"path": "a.txt", "content": "hi"},
            )
        ],
    )

    report = await executor.execute(plan, session_id="s-deny")
    planner.replan_failed_step.assert_not_called()
    assert report.status == TaskStatus.FAILED
    assert plan.status == TaskStatus.FAILED


@pytest.mark.asyncio
async def test_replan_failure_skips_downstream_dependent_step(tmp_path: Path) -> None:
    executed_steps: list[str] = []

    async def _fake_exec(tool_name: str, arguments: dict, session_id: str = "default", turn_id: str = ""):
        executed_steps.append(turn_id)
        if turn_id in ("step-1", "step-1_rec1_1"):
            raise ToolExecutionError("transient failure")
        return "ok"

    fw = MagicMock()
    fw.workspace_root = tmp_path
    fw.quarantine_mode = True
    fw.approval_manager = None
    fw.execute_tool = AsyncMock(side_effect=_fake_exec)

    class _OnceRecoverFailPlanner:
        async def replan_failed_step(self, plan, failed_step, error, *, attempt=1):
            if failed_step.id == "step-1":
                return [
                    TaskStep(
                        id="step-1_rec1_1",
                        title="Recovery fails",
                        tool_name="read_file",
                        arguments={"path": "missing.txt"},
                        dependencies=[],
                    )
                ]
            return []

    executor = TaskExecutor(firewall=fw, planner=_OnceRecoverFailPlanner(), max_replan_attempts=1)
    plan = TaskPlan(
        objective="Chain with failing replan",
        approved=True,
        steps=[
            TaskStep(id="step-1", title="First", tool_name="read_file", arguments={"path": "a.txt"}),
            TaskStep(
                id="step-2",
                title="Downstream",
                tool_name="list_directory",
                arguments={"path": "."},
                dependencies=["step-1"],
            ),
        ],
    )

    report = await executor.execute(plan, session_id="s-replan-fail")
    step2 = next(s for s in plan.steps if s.id == "step-2")
    assert step2.status == TaskStatus.SKIPPED
    assert "step-2" not in executed_steps
    assert report.status == TaskStatus.FAILED


@pytest.mark.asyncio
async def test_replan_success_runs_downstream_dependent_step(tmp_path: Path) -> None:
    executed_steps: list[str] = []

    async def _fake_exec(tool_name: str, arguments: dict, session_id: str = "default", turn_id: str = ""):
        executed_steps.append(turn_id)
        if turn_id == "step-1":
            raise ToolExecutionError("transient failure")
        return "ok"

    fw = MagicMock()
    fw.workspace_root = tmp_path
    fw.quarantine_mode = True
    fw.approval_manager = None
    fw.execute_tool = AsyncMock(side_effect=_fake_exec)

    class _RecoverOkPlanner:
        async def replan_failed_step(self, plan, failed_step, error, *, attempt=1):
            return [
                TaskStep(
                    id="step-1_rec1_1",
                    title="Recovery succeeds",
                    tool_name="read_file",
                    arguments={"path": "good.txt"},
                    dependencies=[],
                )
            ]

    executor = TaskExecutor(firewall=fw, planner=_RecoverOkPlanner(), max_replan_attempts=1)
    plan = TaskPlan(
        objective="Chain with succeeding replan",
        approved=True,
        steps=[
            TaskStep(id="step-1", title="First", tool_name="read_file", arguments={"path": "a.txt"}),
            TaskStep(
                id="step-2",
                title="Downstream",
                tool_name="list_directory",
                arguments={"path": "."},
                dependencies=["step-1"],
            ),
        ],
    )

    report = await executor.execute(plan, session_id="s-replan-ok")
    step2 = next(s for s in plan.steps if s.id == "step-2")
    assert step2.status == TaskStatus.COMPLETED
    assert "step-2" in executed_steps
    assert report.status == TaskStatus.COMPLETED


@pytest.mark.asyncio
async def test_executor_stops_when_plan_cancelled_mid_run(tmp_path: Path) -> None:
    executed_steps: list[str] = []

    async def _fake_exec(tool_name: str, arguments: dict, session_id: str = "default", turn_id: str = ""):
        executed_steps.append(turn_id)
        return "ok"

    fw = MagicMock()
    fw.workspace_root = tmp_path
    fw.quarantine_mode = True
    fw.approval_manager = None
    fw.execute_tool = AsyncMock(side_effect=_fake_exec)

    executor = TaskExecutor(firewall=fw)
    plan = TaskPlan(
        objective="Cancel mid-run",
        approved=True,
        steps=[
            TaskStep(id="step-1", title="One", tool_name="read_file", arguments={"path": "1.txt"}),
            TaskStep(id="step-2", title="Two", tool_name="read_file", arguments={"path": "2.txt"}),
            TaskStep(id="step-3", title="Three", tool_name="read_file", arguments={"path": "3.txt"}),
        ],
    )

    def _on_event(evt) -> None:
        if isinstance(evt, StepCompletedEvent) and evt.step_id == "step-1":
            plan.status = TaskStatus.CANCELLED

    report = await executor.execute(plan, on_event=_on_event, session_id="s-cancel")
    assert executed_steps == ["step-1"]
    assert plan.status == TaskStatus.CANCELLED
    assert report.status == TaskStatus.CANCELLED
    assert next(s for s in plan.steps if s.id == "step-2").status == TaskStatus.CANCELLED
    assert next(s for s in plan.steps if s.id == "step-3").status == TaskStatus.CANCELLED
