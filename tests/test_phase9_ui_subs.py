"""Phase 9 unit & integration tests: Live Workflow Ledger, Security Telemetry, Memory Atlas & Quarantine."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, AsyncIterator, List
from unittest.mock import MagicMock

import pytest

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService
from caelus.security.audit_ledger import AuditIntegrityError, AuditLedger as SecAuditLedger
from caelus.security.firewall import ExecutionFirewall
from caelus.tasks.models import TaskPlan, TaskStatus, TaskStep
from caelus.types import ChatChunk, MemoryRecord


class _PlannerGateway:
    policy = "local_only"
    active_model = "qwen2.5:7b"

    async def stream_chat(self, _messages: Any, tools: Any = None) -> AsyncIterator[ChatChunk]:
        payload = """{
          "objective": "Create hello file",
          "steps": [
            {
              "id": "step-1",
              "title": "Echo hello",
              "description": "Echo hello into workspace",
              "tool_name": null,
              "arguments": {},
              "dependencies": [],
              "verification": null
            }
          ]
        }"""
        yield ChatChunk(text_delta=payload, finish_reason="stop")


@pytest.mark.asyncio
async def test_phase9_task_dag_plan_execute_cancel_and_quarantine(tmp_path: Path) -> None:
    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path / "data")
    fw = ExecutionFirewall(workspace_root=tmp_path, config=cfg)
    svc = CaelusCoreService(cfg=cfg, gateway=_PlannerGateway(), firewall=fw, enforce_mutex=False)
    svc._running = True
    svc.retriever = MagicMock()
    svc.memory_store = MagicMock()

    # Plan under quarantine forces retriever=None and approved=False
    svc.quarantine_mode = True
    planned = await svc.plan_task("Create hello file")
    assert planned["approved"] is False
    assert len(planned["steps"]) == 1

    listed = svc.list_plans()
    assert len(listed) == 1
    assert listed[0]["id"] == planned["id"]

    # Execute plan under quarantine passes memory_store=None and completes
    res = await svc.execute_plan(planned["id"], approve=True)
    assert res["plan"]["approved"] is True
    assert res["plan"]["status"] in ("completed", "failed")

    # Cancel a pending plan updates status cleanly
    planned2 = await svc.plan_task("Second task")
    cancel_res = await svc.cancel_plan(planned2["id"])
    assert cancel_res["cancelled"] is True
    reloaded = svc._ensure_task_storage().get_plan(planned2["id"])
    assert reloaded is not None and reloaded.status == TaskStatus.CANCELLED


@pytest.mark.asyncio
async def test_phase9_security_telemetry_and_quarantine_memory_block(tmp_path: Path) -> None:
    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path / "data")
    audit = SecAuditLedger(log_path=tmp_path / "audit.jsonl", checkpoint_path=tmp_path / "cp.db", key_path=tmp_path / "audit.key")
    audit.append_event("sess-1", "turn-1", "read_file", {"path": "a.txt"}, "TIER_0_READONLY", "ALLOW")
    fw = ExecutionFirewall(workspace_root=tmp_path, audit_ledger=audit, config=cfg)
    svc = CaelusCoreService(cfg=cfg, gateway=_PlannerGateway(), firewall=fw, audit_ledger=audit, enforce_mutex=False)
    svc._running = True

    # Telemetry succeeds normally
    tel = svc.get_security_telemetry(limit=10)
    assert tel["audit_valid"] is True
    assert tel["audit_records"] >= 1
    assert len(tel["recent_events"]) >= 1

    # AuditIntegrityError must be caught cleanly by get_security_telemetry
    svc.audit_ledger.verify_integrity = MagicMock(side_effect=AuditIntegrityError("tampered"))
    tel_bad = svc.get_security_telemetry(limit=10)
    assert tel_bad["audit_valid"] is False
    assert "tampered" in (tel_bad["audit_error"] or "")

    # Memory queries, deletes, and exports are strictly blocked in quarantine even if memory_store != None
    svc.memory_store = MagicMock()
    svc.quarantine_mode = True
    with pytest.raises(PermissionError):
        await svc.query_memory("hello")
    with pytest.raises(PermissionError):
        await svc.delete_memory("rec_1")
    with pytest.raises(PermissionError):
        await svc.export_memories()

    # Unlocked & unquarantined: query_memory and export_memories succeed
    svc.quarantine_mode = False
    rec = MemoryRecord(
        id="rec_1",
        content="Caelus architecture note",
        category="semantic",
        source="test",
    )

    async def _list_recent(*_args: Any, **_kwargs: Any) -> List[MemoryRecord]:
        return [rec]

    async def _get_all() -> List[MemoryRecord]:
        return [rec]

    svc.memory_store.async_list_recent_memories = _list_recent
    svc.memory_store.get_all = _get_all

    qres = await svc.query_memory("")
    assert len(qres) == 1 and qres[0]["id"] == "rec_1"
    exp = await svc.export_memories()
    assert exp["count"] == 1 and exp["records"][0]["id"] == "rec_1"


@pytest.mark.asyncio
async def test_phase9_backup_restore_passes_tasks_db_on_clean_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path / "data")
    fw = ExecutionFirewall(workspace_root=tmp_path, config=cfg)
    svc = CaelusCoreService(cfg=cfg, gateway=_PlannerGateway(), firewall=fw, enforce_mutex=False)
    svc._running = True
    svc.tombstone_ledger = MagicMock()

    tasks_db = cfg.data_dir / "tasks.db"
    assert not tasks_db.exists()  # Clean install: tasks.db does not exist yet

    captured_args: list[Any] = []

    def _fake_restore(bp: Path, pw: str, target_mem: Path, tomb: Any, target_tasks: Any) -> dict[str, Any]:
        captured_args.append(target_tasks)
        return {"restored": True}

    monkeypatch.setattr("caelus.memory.backup.restore_encrypted_backup", _fake_restore)
    monkeypatch.setattr("caelus.core.service.SQLiteMemoryStore", lambda *_a, **_kw: MagicMock(close=MagicMock()))
    svc._rebind_memory_store = MagicMock()

    res = await svc.backup_restore(str(tmp_path / "b.caelus"), "secret")
    assert res["restored"] is True
    assert captured_args[0] == tasks_db
