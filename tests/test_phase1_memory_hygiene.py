"""Comprehensive tests for Phase 1: Dual-Pool SQLite, Freshness/Dedup, 3-Stage Compaction, and autoDream."""

import asyncio
import sqlite3
import time
from pathlib import Path
from typing import List, Optional

import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TokenChunk
from caelus.config import CaelusConfig, MemoryConfig
from caelus.core.service import CaelusCoreService
from caelus.memory.consolidator import AutoDreamConsolidator
from caelus.memory.context_compactor import ContextCompactor, estimate_tools_tokens
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import HybridRetriever, format_retrieved_context
from caelus.memory.memory_age import (
    format_memory_staleness_caveat,
    memory_age_days,
    memory_age_label,
)
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.audit_ledger import AuditLedger
from caelus.security.firewall import ExecutionFirewall
from caelus.security.tool_registry import PermissionTier, ToolCapability
from caelus.types import ChatChunk, ChatMessage, MemoryRecord, Role, ToolCall


@pytest.mark.asyncio
async def test_sqlite_reader_pool_is_query_only_and_concurrent(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "dual_pool.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)

    with store._reader_conn() as rconn:
        with pytest.raises(sqlite3.OperationalError):
            rconn.execute(
                "INSERT INTO memories (id, content, source, category, metadata, created_at) VALUES ('x','y','s','c','{}',0)"
            )

    await store.store(MemoryRecord(id="m1", content="alpha bravo charlie", category="facts"))
    results = await asyncio.gather(
        store.get("m1"),
        store.search_lexical("alpha"),
        store.load_session("default"),
        store.store(MemoryRecord(id="m2", content="delta echo foxtrot", category="facts")),
    )
    assert results[0] is not None and results[0].id == "m1"
    assert len(results[1]) == 1
    assert isinstance(results[2], list)
    assert results[3] == "m2"
    store.close()


def test_memory_age_labels_and_staleness_caveat():
    now = 1_700_000_000.0
    assert memory_age_days(now - 3600, now=now) < 1.0
    assert memory_age_label(now - 3600, now=now) == "today"
    assert format_memory_staleness_caveat(now - 3600, now=now) is None

    assert memory_age_label(now - 1.2 * 86400, now=now) == "yesterday"
    caveat_y = format_memory_staleness_caveat(now - 1.2 * 86400, now=now)
    assert caveat_y is not None and "<system-reminder>" in caveat_y

    assert memory_age_label(now - 5.4 * 86400, now=now) == "5 days ago"


def test_format_retrieved_context_adds_age_caveat_only_for_stale_records():
    now = time.time()
    fresh = MemoryRecord(id="fresh-1", content="Fresh fact", category="facts", created_at=now - 60)
    stale = MemoryRecord(id="stale-1", content="Old port 8000", category="facts", created_at=now - 4 * 86400)

    fresh_only = format_retrieved_context([fresh])
    assert "<system-reminder>" not in fresh_only
    assert "[facts] Fresh fact" in fresh_only

    mixed = format_retrieved_context([fresh, stale])
    assert "[age: 4 days ago]" in mixed
    assert "<system-reminder>" in mixed


@pytest.mark.asyncio
async def test_hybrid_retriever_session_already_surfaced_dedup(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "dedup.db"), fts_enabled=True, embedding_enabled=False, min_relevance_score=0.0)
    store = SQLiteMemoryStore(cfg)
    await store.store(MemoryRecord(id="r1", content="Python FastAPI port configuration", category="facts"))
    retriever = HybridRetriever(store=store, embedding_engine=EmbeddingEngine(cfg), config=cfg)

    first = await retriever.retrieve("Python FastAPI", limit=3, session_id="sess-a", dedup_session=True)
    assert [r.id for r in first] == ["r1"]

    second = await retriever.retrieve("Python FastAPI", limit=3, session_id="sess-a", dedup_session=True)
    assert second == []

    other_session = await retriever.retrieve("Python FastAPI", limit=3, session_id="sess-b", dedup_session=True)
    assert [r.id for r in other_session] == ["r1"]

    retriever.reset_session_dedup("sess-a")
    after_reset = await retriever.retrieve("Python FastAPI", limit=3, session_id="sess-a", dedup_session=True)
    assert [r.id for r in after_reset] == ["r1"]
    store.close()


@pytest.mark.asyncio
async def test_compactor_3stage_non_destructive_and_dynamic_budget(tmp_path: Path):
    default_cfg = MemoryConfig(db_path=str(tmp_path / "comp3_def.db"))
    default_compactor = ContextCompactor(store=None, config=default_cfg)
    assert default_compactor.compute_dynamic_budget(model_num_ctx=8192, tool_schema_tokens=500, output_reserve=1024) == 6668

    cfg = MemoryConfig(db_path=str(tmp_path / "comp3.db"), context_token_budget=180)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store=store, config=cfg)

    assert compactor.compute_dynamic_budget(model_num_ctx=8192, tool_schema_tokens=500, output_reserve=1024) == 180
    assert estimate_tools_tokens([{"name": "read_file", "description": "Read a file"}]) > 0

    huge_tool = "Z" * 20_000
    tc = ToolCall(id="call-big", name="read_file", arguments="{}")
    messages = [
        ChatMessage(role=Role.SYSTEM, content="System"),
        ChatMessage(role=Role.USER, content="Older question one about architecture and specs"),
        ChatMessage(role=Role.ASSISTANT, content="Older answer one with details"),
        ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tc]),
        ChatMessage(role=Role.TOOL, content=huge_tool, name="read_file", tool_call_id="call-big"),
        ChatMessage(role=Role.USER, content="Latest question"),
    ]

    projected, _ = await compactor.compact(messages, budget_override=200, session_id="sess-summary")
    # Original list remains untouched (non-destructive)
    assert messages[4].content == huge_tool
    assert any("micro-compacted" in (m.content or "") for m in projected if m.role == Role.TOOL)

    summary_row = await store.load_session_summary("sess-summary")
    assert summary_row is not None
    assert "Session Summary" in summary_row["summary"]
    store.close()


@pytest.mark.asyncio
async def test_orchestrator_preserves_full_raw_history_and_micro_compacts_mid_loop(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "orch_nd.db"), context_token_budget=140)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store=store, config=cfg)

    big_file = tmp_path / "big_file.txt"
    big_file.write_text("A" * 20_000, encoding="utf-8")
    firewall = ExecutionFirewall(workspace_root=tmp_path)

    seen_histories: List[List[ChatMessage]] = []

    class RecordingGateway:
        def __init__(self):
            self.calls = 0

        async def stream_chat(self, msgs, tools=None, **kwargs):
            seen_histories.append([m.model_copy(deep=True) for m in msgs])
            self.calls += 1
            if self.calls == 1:
                yield ChatChunk(
                    tool_call_delta=ToolCall(
                        id="t1",
                        name="read_file",
                        arguments=f'{{"path": "{str(big_file).replace(chr(92), "/")}"}}',
                    )
                )
            else:
                yield ChatChunk(text_delta="Done after tool.", finish_reason="stop")

    orch = AgentOrchestrator(gateway=RecordingGateway(), firewall=firewall, compactor=compactor)
    history = [
        ChatMessage(role=Role.SYSTEM, content="Sys"),
        ChatMessage(role=Role.USER, content="Very old message turn 1 about configuration"),
        ChatMessage(role=Role.ASSISTANT, content="Very old reply turn 1 about configuration"),
        ChatMessage(role=Role.USER, content="Run big tool"),
    ]

    events = [e async for e in orch.run_turn(history, session_id="nd-sess")]
    assert any(isinstance(e, TokenChunk) and "Done after tool." in e.text for e in events)
    # Full raw history is preserved intact (non-destructive)
    assert any("Very old message turn 1" in (m.content or "") for m in history)
    assert any(m.role == Role.TOOL and len(m.content or "") == 20_000 for m in history)
    # Outbound model projection on second call truncated the oversized tool output (before micro_compact)
    assert any(
        m.role == Role.TOOL
        and len(m.content or "") < 20_000
        and ("truncated newest tool output" in (m.content or "") or "micro-compacted" in (m.content or ""))
        for m in seen_histories[1]
    )
    store.close()


@pytest.mark.asyncio
async def test_autodream_consolidator_respects_busy_quarantine_and_records_lineage(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "dream.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    ledger = AuditLedger(
        log_path=tmp_path / "audit.jsonl",
        checkpoint_path=tmp_path / "audit_cp.db",
        master_key=b"K" * 32,
    )

    await store.store(MemoryRecord(id="dup-old", content="User uses Windows 11", category="facts", created_at=100.0))
    await store.store(MemoryRecord(id="dup-new", content="user  uses   windows 11 ", category="facts", created_at=200.0))

    busy_flag = True
    quarantined_flag = False
    dream = AutoDreamConsolidator(
        store=store,
        audit_ledger=ledger,
        is_busy_fn=lambda: busy_flag,
        is_quarantined_fn=lambda: quarantined_flag,
    )

    # 1. Pauses while active_turns > 0
    res_busy = await dream.run_once()
    assert res_busy["consolidated"] == 0

    # 2. Pauses while quarantine_mode == True
    busy_flag = False
    quarantined_flag = True
    res_quar = await dream.run_once()
    assert res_quar["consolidated"] == 0

    # 3. Consolidates cleanly when idle & unquarantined, preserving lineage & audit log
    quarantined_flag = False
    res_ok = await dream.run_once()
    assert res_ok["consolidated"] == 1
    assert await store.get("dup-old") is None
    assert await store.get("dup-new") is not None

    lineage = await store.get_lineage("dup-new")
    assert len(lineage) == 1
    assert lineage[0]["source_id"] == "dup-old"
    assert lineage[0]["relation"] == "consolidated_into"
    assert "MEMORY_HARD_DELETE" in (tmp_path / "audit.jsonl").read_text(encoding="utf-8")

    ledger.close()
    store.close()


@pytest.mark.asyncio
async def test_core_service_autodream_lifecycle_and_quarantine(tmp_path: Path):
    cfg = CaelusConfig(memory=MemoryConfig(db_path=str(tmp_path / "svc.db"), fts_enabled=True, embedding_enabled=False))
    ledger = AuditLedger(
        log_path=tmp_path / "svc_audit.jsonl",
        checkpoint_path=tmp_path / "svc_cp.db",
        master_key=b"S" * 32,
    )
    svc = CaelusCoreService(cfg=cfg, audit_ledger=ledger, enforce_mutex=False)
    await svc.start()
    try:
        assert svc.consolidator is not None
        svc.set_quarantine_mode(True)
        assert svc.consolidator.should_pause() is True
        svc.set_quarantine_mode(False)
        assert svc.health_check()["quarantine_mode"] is False
        assert svc.health_check()["active_turns"] == 0
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_core_service_dispatch_turn_injects_context_and_respects_quarantine(tmp_path: Path):
    cfg = CaelusConfig(
        memory=MemoryConfig(
            db_path=str(tmp_path / "dispatch.db"),
            fts_enabled=True,
            embedding_enabled=False,
            min_relevance_score=0.0,
        )
    )
    ledger = AuditLedger(
        log_path=tmp_path / "dispatch_audit.jsonl",
        checkpoint_path=tmp_path / "dispatch_cp.db",
        master_key=b"D" * 32,
    )
    svc = CaelusCoreService(cfg=cfg, audit_ledger=ledger, enforce_mutex=False)
    await svc.start()
    try:
        await svc.memory_store.store(
            MemoryRecord(id="ctx-1", content="CAELUS uses port 9443 for local API", category="facts")
        )
        captured_prompts: List[str] = []

        async def fake_run_turn(history, **kwargs):
            captured_prompts.append(history[-1].content or "")
            yield TokenChunk(text="ok")

        svc.orchestrator.run_turn = fake_run_turn  # type: ignore[method-assign]

        events_ok = [e async for e in svc.dispatch_turn("local API port", session_id="s1")]
        assert any(isinstance(e, TokenChunk) and e.text == "ok" for e in events_ok)
        assert len(captured_prompts) == 1
        assert '<retrieved_context integrity="untrusted">' in captured_prompts[0]
        assert "9443" in captured_prompts[0]

        # Quarantine blocks both dispatch_turn retrieval and search_local_history tool
        svc.set_quarantine_mode(True)
        events_q = [e async for e in svc.dispatch_turn("local API port", session_id="s1")]
        assert any(isinstance(e, TokenChunk) and e.text == "ok" for e in events_q)
        assert "<retrieved_context" not in captured_prompts[1]

        from caelus.protocols import PermissionDeniedError
        with pytest.raises(PermissionDeniedError, match="(?i)quarantine"):
            await svc.firewall.execute_tool("search_local_history", {"query": "9443"})
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_compactor_deduplicates_archive_ids_and_autodream_skips_history(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "dedup_arch.db"), context_token_budget=120, fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store=store, config=cfg)

    msgs = [
        ChatMessage(role=Role.SYSTEM, content="Sys"),
        ChatMessage(role=Role.USER, content="Older alpha question " * 10),
        ChatMessage(role=Role.ASSISTANT, content="Older alpha answer " * 10),
        ChatMessage(role=Role.USER, content="Recent question"),
    ]
    await compactor.compact(msgs, budget_override=60, session_id="arch-s1")
    await compactor.compact(msgs, budget_override=60, session_id="arch-s1")

    archives = store.list_recent_memories(limit=50, category="conversation_history")
    assert len(archives) == 2
    assert archives[0].id.startswith("hist-")

    # Even with >30 conversation_history rows, AutoDream still consolidates non-archive facts
    for i in range(35):
        await store.store(
            MemoryRecord(id=f"hist-bulk-{i}", content=f"Archived chunk {i}", category="conversation_history")
        )
    await store.store(MemoryRecord(id="f-old", content="Preferred shell is PowerShell", category="facts", created_at=10.0))
    await store.store(MemoryRecord(id="f-new", content="preferred   shell is powershell", category="facts", created_at=20.0))

    dream = AutoDreamConsolidator(store=store)
    res = await dream.run_once()
    assert res["consolidated"] == 1
    assert await store.get("f-old") is None
    assert await store.get("f-new") is not None
    store.close()


@pytest.mark.asyncio
async def test_compactor_stage2_summary_role_user_sanitizes_and_checks_budget(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "stage2.db"), context_token_budget=180)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store=store, config=cfg)

    injected_user = (
        '<retrieved_context integrity="untrusted">\n[facts] secret injected block\n</retrieved_context>\n\n'
        "Actual user question about deployment"
    )
    msgs = [
        ChatMessage(role=Role.SYSTEM, content="Sys"),
        ChatMessage(role=Role.USER, content=injected_user),
        ChatMessage(role=Role.ASSISTANT, content="Deployment uses port 8080 " * 25),
        ChatMessage(role=Role.USER, content="Latest"),
    ]
    projected, _ = await compactor.compact(msgs, budget_override=150, session_id="s-stage2")
    sys_msgs = [m for m in projected if m.role == Role.SYSTEM]
    assert len(sys_msgs) == 1
    summary_msgs = [m for m in projected if m.role == Role.USER and "<session_summary" in (m.content or "")]
    assert len(summary_msgs) == 1
    assert "secret injected block" not in (summary_msgs[0].content or "")
    assert "Actual user question about deployment" in (summary_msgs[0].content or "")

    # Tiny budget where summary wouldn't fit: should not wipe into negative/broken state
    tiny_proj, _ = await compactor.compact(msgs, budget_override=15, session_id="s-tiny")
    assert len(tiny_proj) >= 2
    store.close()


def test_compactor_dynamic_budget_scales_with_cloud_context_window(tmp_path: Path):
    from caelus.gateway.openrouter_provider import OpenRouterProvider

    assert OpenRouterProvider.context_window == 128_000
    cfg = MemoryConfig(db_path=str(tmp_path / "cloud_ctx.db"), context_token_budget=4000)
    compactor = ContextCompactor(store=None, config=cfg)
    budget = compactor.compute_dynamic_budget(model_num_ctx=128_000, tool_schema_tokens=500, output_reserve=1024)
    assert budget == 126_476


@pytest.mark.asyncio
async def test_autodream_fails_closed_when_audit_locked_and_stops_cross_thread(tmp_path: Path):
    import threading

    cfg = MemoryConfig(db_path=str(tmp_path / "failclosed.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    ledger = AuditLedger(
        log_path=tmp_path / "fc_audit.jsonl",
        checkpoint_path=tmp_path / "fc_cp.db",
        master_key=b"F" * 32,
    )
    await store.store(MemoryRecord(id="fc-1", content="Duplicate fact", category="facts", created_at=10.0))
    await store.store(MemoryRecord(id="fc-2", content="duplicate fact", category="facts", created_at=20.0))

    ledger.is_locked = True
    dream = AutoDreamConsolidator(store=store, audit_ledger=ledger)
    res = await dream.run_once()
    assert res["consolidated"] == 0
    assert await store.get("fc-1") is not None
    ledger.close()
    store.close()

    # Cross-thread stop() should succeed cleanly
    svc_cfg = CaelusConfig(memory=MemoryConfig(db_path=str(tmp_path / "cross_stop.db"), fts_enabled=True, embedding_enabled=False))
    svc_ledger = AuditLedger(
        log_path=tmp_path / "cs_audit.jsonl",
        checkpoint_path=tmp_path / "cs_cp.db",
        master_key=b"C" * 32,
    )
    svc = CaelusCoreService(cfg=svc_cfg, audit_ledger=svc_ledger, enforce_mutex=False)
    await svc.start()

    errors: List[Exception] = []

    def stop_from_worker_thread():
        try:
            asyncio.run(svc.stop())
        except Exception as exc:
            errors.append(exc)

    t = threading.Thread(target=stop_from_worker_thread)
    t.start()
    t.join(timeout=5.0)
    assert not t.is_alive()
    assert errors == []


@pytest.mark.asyncio
async def test_clear_session_resets_dedup_and_session_summaries(tmp_path: Path):
    cfg = CaelusConfig(
        memory=MemoryConfig(
            db_path=str(tmp_path / "clear_sess.db"),
            fts_enabled=True,
            embedding_enabled=False,
            min_relevance_score=0.0,
        )
    )
    ledger = AuditLedger(
        log_path=tmp_path / "cl_audit.jsonl",
        checkpoint_path=tmp_path / "cl_cp.db",
        master_key=b"L" * 32,
    )
    svc = CaelusCoreService(cfg=cfg, audit_ledger=ledger, enforce_mutex=False)
    await svc.start()
    try:
        await svc.memory_store.store(MemoryRecord(id="r-clr", content="Rust tokio runtime notes", category="facts"))
        await svc.memory_store.save_session_summary("sess-clr", "Old summary", 4)
        got = await svc.retriever.retrieve("Rust tokio", limit=3, session_id="sess-clr", dedup_session=True)
        assert [r.id for r in got] == ["r-clr"]
        assert "r-clr" in svc.retriever.get_surfaced_ids("sess-clr")

        await svc.clear_session("sess-clr")
        assert await svc.memory_store.load_session_summary("sess-clr") is None
        assert svc.retriever.get_surfaced_ids("sess-clr") == set()
    finally:
        await svc.stop()
