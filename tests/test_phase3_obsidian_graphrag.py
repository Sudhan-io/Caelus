"""Phase 3 tests: Live watchdog ObsidianSyncCoordinator, VaultAuditor, and GraphRAGEngine."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import time
from unittest.mock import AsyncMock, patch

import pytest

from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.graph_rag import (
    GraphRAGEngine,
    extract_triples_deterministic,
    rerank_records,
    rewrite_query,
)
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.obsidian import ObsidianVault
from caelus.memory.obsidian_watcher import ObsidianSyncCoordinator
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.memory.vault_auditor import VaultAuditor
from caelus.types import MemoryRecord


@pytest.mark.asyncio
async def test_obsidian_watchdog_live_sync_and_exclusions(tmp_path: Path):
    vault_dir = tmp_path / "WatchVault"
    (vault_dir / ".obsidian").mkdir(parents=True)
    (vault_dir / "_caelus" / "memories").mkdir(parents=True)

    cfg = MemoryConfig(db_path=str(tmp_path / "watch.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))
    coord = ObsidianSyncCoordinator(vault=vault, store=store, sync_mode="auto_watch", debounce_ms=60)

    assert coord.start() is True
    try:
        # 1. Writing an eligible note triggers debounced incremental sync (< 2s)
        note_path = vault_dir / "Projects.md"
        note_path.write_text("# Projects\nLinked to [[CAELUS]].\n", encoding="utf-8")

        for _ in range(30):
            if store.get_kg_node_sync("projects") is not None:
                break
            await asyncio.sleep(0.08)

        node = store.get_kg_node_sync("projects")
        assert node is not None
        assert node["vault_rel_path"] == "Projects.md"

        # 2. Excluded paths (.obsidian, _caelus/memories) never trigger re-ingestion
        prev_syncs = coord.total_syncs
        (vault_dir / ".obsidian" / "ignored.md").write_text("internal", encoding="utf-8")
        (vault_dir / "_caelus" / "memories" / "exported.md").write_text("exported", encoding="utf-8")
        await asyncio.sleep(0.25)
        assert coord.total_syncs == prev_syncs

        # 3. Deleting the note prunes it on the next debounced sync
        note_path.unlink()
        for _ in range(30):
            if store.get_kg_node_sync("projects") is None:
                break
            await asyncio.sleep(0.08)
        assert store.get_kg_node_sync("projects") is None
    finally:
        await coord.stop()
        store.close()


@pytest.mark.asyncio
async def test_vault_auditor_detects_broken_orphans_duplicates_and_aliases(tmp_path: Path):
    vault_dir = tmp_path / "AuditVault"
    (vault_dir / "folder_a").mkdir(parents=True)
    (vault_dir / "folder_b").mkdir(parents=True)

    (vault_dir / "Alpha.md").write_text("# Alpha\nLinks to [[Beta]] and [[MissingNote]] and [[CaelusAlias]].\n", encoding="utf-8")
    (vault_dir / "Beta.md").write_text("---\ntitle: Shared Title\n---\nBack to [[Alpha]].\n", encoding="utf-8")
    (vault_dir / "folder_a" / "Other.md").write_text("---\ntitle: Shared Title\n---\nNo links here.\n", encoding="utf-8")
    stale_file = vault_dir / "folder_b" / "OldOrphan.md"
    stale_file.write_text("# OldOrphan\nIsolated note.\n", encoding="utf-8")
    old_ts = time.time() - (200 * 86400.0)
    os.utime(stale_file, (old_ts, old_ts))

    cfg = MemoryConfig(db_path=str(tmp_path / "audit.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    await store.register_kg_alias("caelusalias", "alpha")

    vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))
    auditor = VaultAuditor(vault=vault, store=store, stale_days=180.0)
    report = await auditor.audit()

    assert report.total_notes == 4
    # MissingNote is broken, while CaelusAlias resolves via kg_aliases -> alpha
    assert len(report.broken_links) == 1
    assert report.broken_links[0]["target_link"] == "missingnote"
    assert "folder_a/Other.md" in report.orphan_notes
    assert "folder_b/OldOrphan.md" in report.orphan_notes
    assert "shared title" in report.duplicate_titles
    assert len(report.duplicate_titles["shared title"]) == 2
    assert any(s["rel_path"] == "folder_b/OldOrphan.md" for s in report.stale_notes)
    store.close()


@pytest.mark.asyncio
async def test_graphrag_entity_resolution_temporal_edges_and_multihop_synthesis(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "grag.db"), fts_enabled=True, embedding_enabled=False, min_relevance_score=0.0)
    store = SQLiteMemoryStore(cfg)
    retriever = HybridRetriever(store=store, embedding_engine=EmbeddingEngine(cfg), config=cfg)
    grag = GraphRAGEngine(store=store, retriever=retriever)

    # Query rewrite + CPU reranking
    rw = rewrite_query("Can you tell me about GraphRAG in CAELUS?")
    assert "graph rag" in rw.lower()

    r_loose = MemoryRecord(id="r1", content="General discussion about databases", category="facts", score=0.7)
    r_exact = MemoryRecord(id="r2", content="CAELUS uses SQLite for GraphRAG storage", category="facts", score=0.65)
    ranked = rerank_records("CAELUS GraphRAG SQLite", [r_loose, r_exact])
    assert ranked[0].id == "r2"

    # Seed memories + extract triples + alias resolution + expired edge check
    await store.store(r_exact)
    triples = extract_triples_deterministic("CAELUS uses SQLite. SQLite depends on FTS5.", provenance_id="r2")
    assert len(triples) == 2

    await store.register_kg_alias("caelus desktop", "caelus")
    await grag.index_text_entities("CAELUS Desktop uses SQLite. SQLite depends on FTS5.", provenance_id="r2")

    # Add an expired edge that must NOT surface by default
    await store.upsert_kg_relation(
        source_id="caelus",
        target_id="neo4j",
        relation="used_legacy",
        valid_until=time.time() - 60.0,
        provenance_id="old-doc",
    )

    res = await grag.retrieve_with_graph("Can you tell me about CAELUS FTS5?", limit=5, graph_depth=2)
    edge_targets = {e["target"] for e in res.edges}
    assert "sqlite" in edge_targets
    assert "fts5" in edge_targets
    assert "neo4j" not in edge_targets  # expired temporal edge excluded!
    assert "[source: r2]" in res.formatted_context
    assert "[provenance: r2]" in res.formatted_context
    store.close()


@pytest.mark.asyncio
async def test_core_service_wires_watcher_auditor_and_quarantine(tmp_path: Path):
    vault_dir = tmp_path / "SvcWatchVault"
    vault_dir.mkdir()
    (vault_dir / "Alpha.md").write_text("# Alpha\nUses [[MissingTarget]].\n", encoding="utf-8")

    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "svc_p3.db"), fts_enabled=True, embedding_enabled=False, min_relevance_score=0.0),
        obsidian=ObsidianConfig(enabled=True, vault_path=vault_dir, sync_mode="auto_watch", debounce_ms=60),
    )
    svc = CaelusCoreService(cfg=cfg, user_sid="S-1-5-21-test-p3-001", enforce_mutex=False)
    with (
        patch("caelus.gateway.router.get_installed_ollama_models", return_value=[]),
        patch("caelus.gateway.ollama_provider.OllamaProvider.warmup_model", new=AsyncMock(return_value=True)),
        patch("caelus.gateway.resource_governor.get_ollama_running_models", return_value=[]),
    ):
        await svc.start()
        try:
            await svc.wait_for_warmup(timeout=10.0)
            audit = await svc.audit_obsidian_vault()
            assert audit["total_notes"] == 1
            assert len(audit["broken_links"]) == 1

            sub = await svc.get_kg_subgraph("alpha", depth=1)
            assert any(e["target"] == "missingtarget" for e in sub["edges"])

            # Quarantine blocks both vault audit and subgraph query fail-closed
            svc.set_quarantine_mode(True)
            with pytest.raises(RuntimeError, match="(?i)quarantine"):
                await svc.audit_obsidian_vault()
            with pytest.raises(RuntimeError, match="(?i)quarantine"):
                await svc.get_kg_subgraph("alpha")
        finally:
            await svc.stop()
