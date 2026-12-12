"""Phase 2 tests: Bi-temporal memory schema, MemoryExtractor, and semantic AutoDreamConsolidator."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any, AsyncIterator, List, Optional

import pytest

from caelus.config import CaelusConfig, MemoryConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.memory.consolidator import AutoDreamConsolidator, compute_decayed_salience
from caelus.memory.extractor import MemoryExtractor, extract_facts_deterministic, score_salience
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.audit_ledger import AuditLedger
from caelus.types import ChatChunk, ChatMessage, MemoryRecord


def test_salience_filters_chitchat_and_hedged_hypotheses():
    assert score_salience("hello!") < 0.40
    assert score_salience("thanks") < 0.40
    assert score_salience("What time is it?") < 0.40

    assert extract_facts_deterministic("hi there") == []

    hedged = extract_facts_deterministic("Maybe I prefer tabs instead of spaces, not sure")
    assert len(hedged) == 1
    assert hedged[0].confidence < 0.70

    explicit = extract_facts_deterministic("Remember that my Obsidian vault lives at D:\\Notes\\Main")
    assert len(explicit) == 1
    assert explicit[0].confidence >= 0.90
    assert explicit[0].salience >= 0.85


@pytest.mark.asyncio
async def test_memory_extractor_enforces_confidence_gate_and_supersedes_contradictions(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "mem.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    extractor = MemoryExtractor(store=store, min_confidence=0.70, min_salience=0.40)

    # 1. Chitchat & low-confidence hypotheses are NOT persisted
    res_chat = await extractor.extract_and_store("Thanks, cool!")
    assert res_chat == []
    res_hedge = await extractor.extract_and_store("Maybe I prefer Vim keybindings, not sure")
    assert res_hedge == []
    assert len(await store.get_all()) == 0

    # 2. High-confidence preference is stored
    res1 = await extractor.extract_and_store("Remember that my preferred editor is VS Code")
    assert len(res1) == 1
    old_id = res1[0].id

    # 3. Explicit correction supersedes old fact bi-temporally without deleting history
    res2 = await extractor.extract_and_store("Actually, I switched to Neovim for my preferred editor")
    assert len(res2) == 1
    new_id = res2[0].id
    assert new_id != old_id

    old_rec = await store.get(old_id)
    assert old_rec is not None
    assert old_rec.superseded_by == new_id
    assert old_rec.valid_until is not None

    # Active lexical search returns only the current valid fact, not the superseded one
    hits = await store.search_lexical("preferred editor", limit=5)
    hit_ids = {h.id for h in hits}
    assert new_id in hit_ids
    assert old_id not in hit_ids

    lineage = await store.get_lineage(old_id)
    assert any(edge["relation"] == "supersedes" and edge["source_id"] == new_id for edge in lineage)
    store.close()


@pytest.mark.asyncio
async def test_autodream_resolves_contradictions_and_preserves_lineage(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "dream.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    ledger = AuditLedger(tmp_path / "audit.db")

    older = MemoryRecord(
        id="mem-old-city",
        content="User lives in Austin",
        source="conversation",
        category="fact",
        metadata={"subject_key": "fact:user_lives"},
        created_at=time.time() - 100.0,
        memory_type="semantic",
    )
    newer = MemoryRecord(
        id="mem-new-city",
        content="Actually user moved to Seattle",
        source="conversation",
        category="fact",
        metadata={"subject_key": "fact:user_lives", "is_correction": True},
        created_at=time.time(),
        memory_type="semantic",
    )
    await store.store(older)
    await store.store(newer)

    dream = AutoDreamConsolidator(store=store, audit_ledger=ledger)
    stats = await dream.run_once()
    assert stats["superseded"] == 1

    reloaded_old = await store.get("mem-old-city")
    assert reloaded_old is not None
    assert reloaded_old.superseded_by == "mem-new-city"
    assert reloaded_old.valid_until is not None

    # Active listing omits superseded records
    active = await store.async_list_recent_memories(limit=10)
    assert [r.id for r in active] == ["mem-new-city"]
    store.close()


def test_decayed_salience_halves_after_half_life():
    now = 1_700_000_000.0
    rec = MemoryRecord(
        id="m-decay",
        content="fact",
        salience=0.8,
        created_at=now - (30.0 * 86400.0),
    )
    decayed = compute_decayed_salience(rec, now=now, half_life_days=30.0)
    assert abs(decayed - 0.4) < 0.01


@pytest.mark.asyncio
async def test_core_service_extracts_salient_facts_across_restarts(tmp_path: Path):
    class _FakeGw(ModelGateway):
        def __init__(self):
            self.policy = RoutingPolicy.LOCAL_ONLY
            self.ollama = None
            self.openrouter = None

        async def stream_chat(
            self,
            messages: List[ChatMessage],
            tools: Optional[Any] = None,
            temperature: float = 0.7,
            max_tokens: Optional[int] = None,
        ) -> AsyncIterator[ChatChunk]:
            yield ChatChunk(text_delta="Noted.", finish_reason="stop")

    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "svc_mem.db"), fts_enabled=True, embedding_enabled=False),
    )
    svc1 = CaelusCoreService(cfg=cfg, gateway=_FakeGw(), user_sid="S-1-5-21-test-p2-001", enforce_mutex=False)
    await svc1.start()
    try:
        async for _ in svc1.dispatch_turn("Remember that my primary project repo is CAELUS", session_id="s1"):
            pass
    finally:
        await svc1.stop()

    # Cross-session retrieval after full service restart
    svc2 = CaelusCoreService(cfg=cfg, gateway=_FakeGw(), user_sid="S-1-5-21-test-p2-001", enforce_mutex=False)
    await svc2.start()
    try:
        assert svc2.memory_store is not None
        hits = await svc2.memory_store.search_lexical("CAELUS", limit=5, category="user_explicit")
        assert any("CAELUS" in h.content for h in hits)
    finally:
        await svc2.stop()
