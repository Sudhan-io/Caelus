"""Phase 7 TDD suite: SelfCritiqueGate, dynamic replanning, hierarchical sub-plans, and ProceduralSkillStore."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, AsyncIterator, List, Optional

import pytest

from caelus.agent.critique import SelfCritiqueGate
from caelus.agent.orchestrator import AgentOrchestrator, TurnCompleted
from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.memory.procedural import ProceduralSkillStore
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.tasks.executor import TaskExecutor
from caelus.tasks.models import TaskPlan, TaskStatus, TaskStep
from caelus.tasks.planner import TaskPlanner
from caelus.tasks.storage import TaskStorage
from caelus.types import ChatChunk, ChatMessage, Role


def _isolated_cfg(tmp_path: Path) -> CaelusConfig:
    data_dir = tmp_path / "data"
    ws = tmp_path / "workspace"
    data_dir.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    return CaelusConfig(
        workspace_root=ws,
        data_dir=data_dir,
        memory=MemoryConfig(db_path=str(data_dir / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
    )


def _approval_mgr(approve: bool = True) -> ApprovalManager:
    mgr = ApprovalManager()

    async def _handler(req):
        return ApprovalResponse(
            request_id=req.request_id,
            approved=approve,
            double_confirmed=approve,
        )

    mgr.register_handler(_handler)
    return mgr


class _SequenceGateway:
    def __init__(self, responses: List[str]) -> None:
        self._responses = list(responses)
        self.calls = 0

    async def stream_chat(self, messages, **kwargs) -> AsyncIterator[ChatChunk]:
        idx = min(self.calls, len(self._responses) - 1)
        self.calls += 1
        text = self._responses[idx]
        yield ChatChunk(text_delta=text, finish_reason="stop", model="mock-critique")


@pytest.mark.asyncio
async def test_self_critique_gate_rejects_ungrounded_citation_and_triggers_correction(tmp_path: Path):
    cfg = _isolated_cfg(tmp_path)
    (cfg.workspace_root / "real_notes.md").write_text("Verified content", encoding="utf-8")

    gate = SelfCritiqueGate(workspace_root=cfg.workspace_root)
    bad = await gate.evaluate(
        reply_text="See https://hallucinated.example/paper and `missing_file.py`.",
        user_prompt="Summarize real notes",
        retrieved_context="real_notes.md: Verified content",
    )
    assert bad.passed is False
    assert len(bad.issues) == 2

    gw = _SequenceGateway([
        "According to https://hallucinated.example/paper, check `missing_file.py`.",
        "Based on `real_notes.md`, the verified content is confirmed.",
    ])
    fw = ExecutionFirewall(workspace_root=cfg.workspace_root, approval_manager=_approval_mgr(True), config=cfg)
    orch = AgentOrchestrator(gateway=gw, firewall=fw, critique_gate=gate, max_stop_hook_retries=2)

    events = []
    async for evt in orch.run_turn(
        [
            ChatMessage(
                role=Role.SYSTEM,
                content='<retrieved_context integrity="untrusted">real_notes.md: Verified content</retrieved_context>',
            ),
            ChatMessage(role=Role.USER, content="Summarize real notes"),
        ],
        session_id="s-crit",
    ):
        events.append(evt)

    done = [e for e in events if isinstance(e, TurnCompleted)]
    assert len(done) == 1
    assert gw.calls == 2
    assert "real_notes.md" in done[0].final_text
    assert "hallucinated.example" not in done[0].final_text


@pytest.mark.asyncio
async def test_dynamic_replanning_recovers_failed_step_bounded_max_2(tmp_path: Path):
    cfg = _isolated_cfg(tmp_path)
    good_file = cfg.workspace_root / "recovered.txt"
    good_file.write_text("RECOVERED_OK", encoding="utf-8")

    fw = ExecutionFirewall(workspace_root=cfg.workspace_root, approval_manager=_approval_mgr(True), config=cfg)

    class _RecoveryPlanner(TaskPlanner):
        async def replan_failed_step(self, plan, failed_step, error, *, attempt=1):
            return [
                TaskStep(
                    id=f"{failed_step.id}_rec{attempt}_1",
                    title="Read recovered file",
                    tool_name="read_file",
                    arguments={"path": str(good_file)},
                    dependencies=[],
                )
            ]

    planner = _RecoveryPlanner(gateway=_SequenceGateway(["{}"]), firewall=fw)
    executor = TaskExecutor(firewall=fw, workspace_root=cfg.workspace_root, planner=planner, max_replan_attempts=2)

    plan = TaskPlan(
        objective="Read config and verify",
        approved=True,
        steps=[
            TaskStep(
                id="s1",
                title="Read missing file",
                tool_name="read_file",
                arguments={"path": str(cfg.workspace_root / "does_not_exist.txt")},
            ),
            TaskStep(
                id="s2",
                title="List workspace",
                tool_name="list_directory",
                arguments={"path": str(cfg.workspace_root)},
                dependencies=["s1"],
            ),
        ],
    )

    report = await executor.execute(plan, session_id="s-replan")
    assert report.status == TaskStatus.COMPLETED
    assert plan.replan_count == 1
    assert any(s.id == "s1_rec1_1" and s.status == TaskStatus.COMPLETED for s in plan.steps)

    # Verify max_replan_attempts=2 hard bound when recovery also fails
    class _AlwaysFailPlanner(TaskPlanner):
        async def replan_failed_step(self, plan, failed_step, error, *, attempt=1):
            return [
                TaskStep(
                    id=f"{failed_step.id}_rec{attempt}_1",
                    title="Still missing",
                    tool_name="read_file",
                    arguments={"path": str(cfg.workspace_root / f"still_missing_{attempt}.txt")},
                )
            ]

    executor_fail = TaskExecutor(
        firewall=fw,
        workspace_root=cfg.workspace_root,
        planner=_AlwaysFailPlanner(gateway=_SequenceGateway(["{}"]), firewall=fw),
        max_replan_attempts=2,
    )
    bad_plan = TaskPlan(
        objective="Impossible read",
        approved=True,
        steps=[
            TaskStep(
                id="f1",
                title="Missing",
                tool_name="read_file",
                arguments={"path": str(cfg.workspace_root / "nope.txt")},
            )
        ],
    )
    bad_report = await executor_fail.execute(bad_plan, session_id="s-replan-fail")
    assert bad_report.status == TaskStatus.FAILED
    assert bad_plan.replan_count == 2


def test_hierarchical_subplan_persistence_in_task_storage(tmp_path: Path):
    cfg = _isolated_cfg(tmp_path)
    storage = TaskStorage(db_path=cfg.data_dir / "tasks.db")
    planner = TaskPlanner(gateway=_SequenceGateway(["{}"]))

    try:
        parent = TaskPlan(
            id="plan-parent-1",
            objective="Parent objective",
            approved=True,
            steps=[TaskStep(id="p-step-1", title="Delegate sub-work")],
        )
        sub = planner.create_subplan(
            parent,
            parent.steps[0],
            [TaskStep(id="sub-1", title="Sub step 1")],
        )
        assert sub.parent_plan_id == "plan-parent-1"
        assert parent.steps[0].subplan_id == sub.id

        storage.save_plan(parent)
        storage.save_plan(sub)
        loaded_sub = storage.get_plan(sub.id)
        assert loaded_sub is not None
        assert loaded_sub.parent_plan_id == "plan-parent-1"
    finally:
        storage.close()


@pytest.mark.asyncio
async def test_procedural_skill_induction_and_firewall_gated_replay(tmp_path: Path):
    cfg = _isolated_cfg(tmp_path)
    target_file = cfg.workspace_root / "note.txt"
    mem_store = SQLiteMemoryStore(cfg.memory)
    skill_store = ProceduralSkillStore(mem_store)

    try:
        # 1. Induce skill from a completed write_file plan
        fw_allow = ExecutionFirewall(workspace_root=cfg.workspace_root, approval_manager=_approval_mgr(True), config=cfg)
        executor = TaskExecutor(
            firewall=fw_allow,
            workspace_root=cfg.workspace_root,
            procedural_store=skill_store,
        )
        plan = TaskPlan(
            objective="Create project status note",
            approved=True,
            steps=[
                TaskStep(
                    id="w1",
                    title="Write status note",
                    tool_name="write_file",
                    arguments={"path": str(target_file), "content": "ALL_GREEN"},
                )
            ],
        )
        report = await executor.execute(plan, session_id="s-induce")
        assert report.status == TaskStatus.COMPLETED

        matched = skill_store.find_matching_skill("Create project status note")
        assert matched is not None
        assert matched.verified is True
        assert matched.success_count == 1

        # 2. Replay through a DENYING firewall -> must NOT bypass ExecutionFirewall/ApprovalManager
        fw_deny = ExecutionFirewall(workspace_root=cfg.workspace_root, approval_manager=_approval_mgr(False), config=cfg)
        with pytest.raises(PermissionDeniedError):
            await skill_store.replay_skill(matched.id, firewall=fw_deny, session_id="s-replay-deny")

        # 3. Replay through an ALLOWING firewall -> executes & increments success_count
        target_file.unlink()
        replay_res = await skill_store.replay_skill(matched.id, firewall=fw_allow, session_id="s-replay-ok")
        assert len(replay_res) == 1
        assert target_file.read_text(encoding="utf-8") == "ALL_GREEN"
        updated = skill_store.get_skill(matched.id)
        assert updated is not None and updated.success_count == 2
    finally:
        mem_store.close()


@pytest.mark.asyncio
async def test_core_service_execute_task_plan_wires_procedural_skills_and_wake_word(tmp_path: Path):
    from caelus.core.service import CaelusCoreService
    from caelus.gateway.router import ModelGateway, RoutingPolicy
    from caelus.speech.wake_word import WakeWordDetector

    # 1. WakeWordDetector disabled by default, enabled matches + strips wake word + enforces cooldown
    det_off = WakeWordDetector(enabled=False)
    assert det_off.detect("Hey Caelus open vault").detected is False

    det_on = WakeWordDetector(enabled=True, cooldown_s=5.0)
    m1 = det_on.detect("Hey Caelus, check my tasks", now=100.0)
    assert m1.detected is True
    assert m1.wake_word == "hey caelus"
    assert m1.remainder == "check my tasks"
    assert det_on.detect("Hey Caelus again", now=101.0).detected is False

    # 2. CaelusCoreService.execute_task_plan wires procedural_store & planner into TaskExecutor
    cfg = _isolated_cfg(tmp_path)
    sample = cfg.workspace_root / "hello.txt"
    sample.write_text("HELLO_CORE", encoding="utf-8")

    svc = CaelusCoreService(
        cfg=cfg,
        gateway=ModelGateway(policy=RoutingPolicy.LOCAL_ONLY),
        enforce_mutex=False,
    )
    await svc.start()
    try:
        from caelus.tasks.storage import TaskStorage
        storage = svc.task_storage or TaskStorage(db_path=cfg.data_dir / "tasks.db")
        plan = TaskPlan(
            id="plan-core-skill",
            objective="Read workspace greeting file",
            approved=True,
            steps=[
                TaskStep(
                    id="r1",
                    title="Read greeting",
                    tool_name="read_file",
                    arguments={"path": str(sample)},
                )
            ],
        )
        storage.save_plan(plan)
        res = await svc.execute_plan("plan-core-skill", approve=True)
        assert res["report"]["status"] == "completed"
        skills = svc.list_procedural_skills()
        assert any(s["trigger_pattern"] == "Read workspace greeting file" for s in skills)
    finally:
        await svc.stop()
