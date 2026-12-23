"""Offline unit tests for Obsidian, GraphRAG, MemoryExtractor, and AutoDream hardening (Pass #10)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.config import MemoryConfig, ObsidianConfig
from caelus.memory.consolidator import AutoDreamConsolidator
from caelus.memory.extractor import MemoryExtractor
from caelus.memory.graph_rag import GraphRAGEngine
from caelus.memory.obsidian import ObsidianVault, parse_markdown_note
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.types import MemoryRecord


@pytest.mark.asyncio
async def test_obsidian_wikilink_strips_md_and_registers_frontmatter_aliases(tmp_path: Path):
    vault_dir = tmp_path / "Vault"
    vault_dir.mkdir()
    note_text = (
        "---\n"
        "title: Architecture\n"
        "aliases: [Core Arch, System Design]\n"
        "---\n\n"
        "See [[Roadmap.md]] for milestones.\n"
    )
    (vault_dir / "Architecture.md").write_text(note_text, encoding="utf-8")

    parsed = parse_markdown_note(note_text, fallback_title="Architecture")
    assert "roadmap" in parsed.wikilinks
    assert "roadmap.md" not in parsed.wikilinks

    fake_store = MagicMock()
    fake_store.tombstone_ledger = None
    fake_store.get_kg_node_sync.return_value = None
    fake_store.store = AsyncMock()
    fake_store.replace_kg_edges_for_source = AsyncMock()
    fake_store.upsert_kg_node = AsyncMock()
    fake_store.register_kg_alias = AsyncMock()
    fake_store.prune_stale_obsidian_notes = AsyncMock()

    vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))
    res = await vault.sync_vault_to_store(fake_store)

    assert res == {"scanned": 1, "updated": 1, "skipped": 0}
    alias_calls = [c.args for c in fake_store.register_kg_alias.await_args_list]
    assert ("core arch", "architecture") in alias_calls
    assert ("system design", "architecture") in alias_calls


@pytest.mark.asyncio
async def test_graph_rag_filters_stopwords_for_kg_seeds_and_handles_source_id_edges():
    searched_terms = []

    class FakeStore:
        def resolve_kg_alias_sync(self, name: str) -> str:
            return name

        async def search_kg_nodes(self, query: str, limit: int = 10):
            searched_terms.append(query)
            if query in ("python", "sqlite"):
                return [{"id": query, "title": query.title()}]
            return []

        async def get_kg_neighbors(self, root_id: str, depth: int = 1, limit: int = 20):
            if root_id == "python":
                return {
                    "nodes": [{"id": "python", "title": "Python"}, {"id": "sqlite", "title": "SQLite"}],
                    "edges": [{"source_id": "python", "target_id": "sqlite", "relation": "uses"}],
                }
            return {"nodes": [], "edges": []}

    engine = GraphRAGEngine(store=FakeStore(), retriever=None)
    result = await engine.retrieve_with_graph("What is the relationship between Python and SQLite?")

    assert "python" in searched_terms
    assert "sqlite" in searched_terms
    assert "what" not in searched_terms
    assert "the" not in searched_terms
    assert "between" not in searched_terms
    assert "(python) -[uses]-> (sqlite)" in result.formatted_context


@pytest.mark.asyncio
async def test_extractor_supersedes_preference_with_fact_correction(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "ext.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    orig_supersede = store.supersede_memory
    supersede_spy = AsyncMock(side_effect=orig_supersede)
    store.supersede_memory = supersede_spy

    extractor = MemoryExtractor(store=store, min_confidence=0.70, min_salience=0.40)

    r1 = await extractor.extract_and_store("I prefer VS Code as my editor")
    assert len(r1) == 1
    assert r1[0].category == "preference"
    old_id = r1[0].id

    r2 = await extractor.extract_and_store("Actually I switched to Neovim as my editor")
    assert len(r2) == 1
    new_id = r2[0].id
    assert new_id != old_id

    superseded_old_ids = [c.kwargs.get("old_id") for c in supersede_spy.await_args_list]
    assert old_id in superseded_old_ids
    store.close()


@pytest.mark.asyncio
async def test_consolidator_caches_embeddings_and_pairs_audit_events():
    records = [
        MemoryRecord(id=f"rec-{i}", content=f"Unique semantic statement number {i}", category="fact", created_at=100.0 + i)
        for i in range(4)
    ]

    store = MagicMock()
    store.async_list_recent_memories = AsyncMock(return_value=records)
    store.consolidate_record = AsyncMock(return_value=True)

    embed_calls = []

    class SpyEmbedding:
        def is_available(self) -> bool:
            return True

        async def embed_text_async(self, text: str):
            embed_calls.append(text)
            return [1.0, 0.0, 0.0]

    audit_events = []

    class SpyLedger:
        is_locked = False

        def append_event(self, **kwargs):
            audit_events.append(dict(kwargs))

    dream = AutoDreamConsolidator(
        store=store,
        audit_ledger=SpyLedger(),
        embedding_engine=SpyEmbedding(),
        batch_size=10,
    )
    stats = await dream.run_once()

    assert len(embed_calls) <= 4
    assert stats["consolidated"] == 3

    delete_events = [e for e in audit_events if e.get("action_type") == "MEMORY_HARD_DELETE"]
    pending = [e for e in delete_events if e.get("outcome") == "PENDING"]
    success = [e for e in delete_events if e.get("outcome") == "SUCCESS"]
    assert len(pending) == 3
    assert len(success) == 3
    pending_ids = [e["arguments"]["deleted_id"] for e in pending]
    success_ids = [e["arguments"]["deleted_id"] for e in success]
    assert pending_ids == success_ids


@pytest.mark.asyncio
async def test_consolidator_aborts_semantic_merge_on_audit_failure():
    records = [
        MemoryRecord(id="rec-a", content="Statement alpha about project", category="fact", created_at=100.0),
        MemoryRecord(id="rec-b", content="Statement beta about project", category="fact", created_at=200.0),
    ]

    store = MagicMock()
    store.async_list_recent_memories = AsyncMock(return_value=records)
    store.consolidate_record = AsyncMock(return_value=True)

    class SpyEmbedding:
        def is_available(self) -> bool:
            return True

        async def embed_text_async(self, text: str):
            return [1.0, 0.0, 0.0]

    class FailingLedger:
        is_locked = False

        def append_event(self, **kwargs):
            raise RuntimeError("locked")

    dream = AutoDreamConsolidator(
        store=store,
        audit_ledger=FailingLedger(),
        embedding_engine=SpyEmbedding(),
        batch_size=10,
    )
    stats = await dream.run_once()

    store.consolidate_record.assert_not_awaited()
    assert stats["consolidated"] == 0
    assert stats["superseded"] == 0
