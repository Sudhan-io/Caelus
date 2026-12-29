"""Comprehensive tests for Obsidian Vault integration and SQLite Knowledge Graph."""

import os
from pathlib import Path

import pytest

from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.memory.consolidator import AutoDreamConsolidator
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.obsidian import ObsidianVault, clean_markdown_excerpt, parse_markdown_note
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.audit_ledger import AuditLedger
from caelus.types import MemoryRecord


def test_parse_markdown_note_extracts_frontmatter_wikilinks_tags_and_ignores_code():
    raw = (
        "---\n"
        "title: CAELUS Architecture\n"
        "tags: [project, local-ai]\n"
        "---\n\n"
        "# Heading Should Not Be A Tag\n"
        "Built with [[Tauri|Tauri v2]] and [[Rust#Sandboxing]] #architecture.\n\n"
        "```python\n"
        "# [[FakeCodeLink]] #fake_code_tag\n"
        "```\n"
        "Inline `[[InlineIgnored]] #ignored_tag` should also be skipped.\n"
    )
    parsed = parse_markdown_note(raw, fallback_title="fallback")
    assert parsed.title == "CAELUS Architecture"
    assert parsed.wikilinks == ["tauri", "rust"]
    assert set(parsed.tags) == {"project", "local-ai", "architecture"}
    assert "fakecodelink" not in parsed.wikilinks
    assert "ignored_tag" not in parsed.tags


@pytest.mark.asyncio
async def test_obsidian_incremental_sync_kg_traversal_and_exclusions(tmp_path: Path):
    vault_dir = tmp_path / "MyVault"
    (vault_dir / ".obsidian").mkdir(parents=True)
    (vault_dir / ".obsidian" / "workspace.md").write_text("secret internal", encoding="utf-8")
    (vault_dir / ".git").mkdir()
    (vault_dir / ".git" / "ignored.md").write_text("ignored", encoding="utf-8")

    (vault_dir / "CAELUS.md").write_text(
        "# CAELUS\nUses [[Tauri]] and [[SQLite]] for local memory. #caelus\n",
        encoding="utf-8",
    )
    (vault_dir / "Tauri.md").write_text(
        "# Tauri\nBackend written in [[Rust]].\n",
        encoding="utf-8",
    )

    cfg = MemoryConfig(db_path=str(tmp_path / "obs.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))

    res1 = await vault.sync_vault_to_store(store)
    assert res1 == {"scanned": 2, "updated": 2, "skipped": 0}

    # Second sync without changes skips all files
    res2 = await vault.sync_vault_to_store(store)
    assert res2 == {"scanned": 2, "updated": 0, "skipped": 2}

    # Edit CAELUS.md -> updates only 1 file and replaces stale edges
    (vault_dir / "CAELUS.md").write_text("# CAELUS\nUses [[Tauri]] only.\n", encoding="utf-8")
    res3 = await vault.sync_vault_to_store(store)
    assert res3 == {"scanned": 2, "updated": 1, "skipped": 1}

    # 1-hop vs 2-hop KG traversal: CAELUS -> Tauri -> Rust
    g1 = await store.get_kg_neighbors("caelus", depth=1)
    targets_1 = {e["target"] for e in g1["edges"]}
    assert targets_1 == {"tauri"}  # sqlite link was removed on edit

    g2 = await store.get_kg_neighbors("caelus", depth=2)
    targets_2 = {e["target"] for e in g2["edges"]}
    assert {"tauri", "rust"}.issubset(targets_2)

    nodes = await store.search_kg_nodes("tau")
    assert any(n["id"] == "tauri" for n in nodes)

    # HybridRetriever enriches obsidian_note hits with 1-hop kg_neighbors
    retriever = HybridRetriever(store=store, embedding_engine=EmbeddingEngine(cfg), config=cfg)
    hits = await retriever.retrieve("CAELUS Tauri", limit=3, categories=["obsidian_note"])
    assert len(hits) >= 1
    caelus_hit = next(h for h in hits if (h.metadata or {}).get("title") == "CAELUS")
    assert "tauri" in (caelus_hit.metadata or {}).get("kg_neighbors", [])
    store.close()


@pytest.mark.asyncio
async def test_obsidian_write_containment_and_autodream_export(tmp_path: Path):
    vault_dir = tmp_path / "Vault"
    vault_dir.mkdir()
    vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir, auto_export_memories=True))

    # Writes are automatically scoped into _caelus/
    written = vault.write_note("daily_summary", "# Daily\nAll good.")
    assert written == (vault_dir / "_caelus" / "daily_summary.md").resolve()
    assert written.exists()

    vault.write_note("daily_summary", "Appended line.", append=True)
    assert "Appended line." in written.read_text(encoding="utf-8")

    # Traversal outside vault is blocked
    with pytest.raises(Exception):
        vault.write_note("../../outside.md", "escape")

    # AutoDream exports curated memories but skips conversation_history
    cfg = MemoryConfig(db_path=str(tmp_path / "dream_obs.db"), fts_enabled=True, embedding_enabled=False)
    store = SQLiteMemoryStore(cfg)
    await store.store(MemoryRecord(id="fact-1", content="User likes Rust and Python", category="facts"))
    await store.store(MemoryRecord(id="hist-1", content="Raw chat line", category="conversation_history"))

    dream = AutoDreamConsolidator(store=store, obsidian_vault=vault)
    await dream.run_once()

    exported_fact = vault_dir / "_caelus" / "memories" / "facts" / "fact-1.md"
    assert exported_fact.exists()
    assert not (vault_dir / "_caelus" / "memories" / "conversation_history").exists()
    store.close()


@pytest.mark.asyncio
async def test_core_service_obsidian_tools_and_quarantine(tmp_path: Path):
    vault_dir = tmp_path / "SvcVault"
    vault_dir.mkdir()
    (vault_dir / "Project.md").write_text("# Project\nLinked to [[Architecture]].\n", encoding="utf-8")

    cfg = CaelusConfig(
        workspace_root=tmp_path,
        memory=MemoryConfig(
            db_path=str(tmp_path / "svc_obs.db"),
            fts_enabled=True,
            embedding_enabled=False,
            min_relevance_score=0.0,
        ),
        obsidian=ObsidianConfig(enabled=True, vault_path=vault_dir),
    )
    ledger = AuditLedger(
        log_path=tmp_path / "obs_audit.jsonl",
        checkpoint_path=tmp_path / "obs_cp.db",
        master_key=b"O" * 32,
    )
    svc = CaelusCoreService(cfg=cfg, audit_ledger=ledger, enforce_mutex=False)
    await svc.start()
    await svc.wait_for_warmup(timeout=30.0)
    try:
        from caelus.security.approval_manager import ApprovalResponse

        async def _approve_tool(request):
            return ApprovalResponse(request_id=request.request_id, approved=True)

        svc.firewall.approval_manager.handler = _approve_tool
        health = svc.health_check()
        assert health["obsidian_enabled"] is True
        assert health["kg_stats"]["nodes"] >= 2
        assert health["kg_stats"]["edges"] >= 1

        vault_hits = await svc.firewall.execute_tool("search_obsidian_vault", {"query": "Architecture"})
        assert isinstance(vault_hits, list) and len(vault_hits) >= 1

        kg_res = await svc.firewall.execute_tool("query_knowledge_graph", {"entity": "project", "depth": 1})
        assert isinstance(kg_res, dict)
        assert any(e["target"] == "architecture" for e in kg_res["edges"])

        write_msg = await svc.firewall.execute_tool(
            "write_obsidian_note",
            {"relative_path": "notes/decision", "content": "# Decision\nUse [[SQLite]]."},
        )
        assert isinstance(write_msg, str) and "written" in write_msg.lower()
        assert (vault_dir / "_caelus" / "notes" / "decision.md").exists()

        # Quarantine blocks all 3 Obsidian/KG tools fail-closed (even without an approval handler!)
        svc.set_quarantine_mode(True)
        svc.firewall.approval_manager.handler = None
        from caelus.protocols import PermissionDeniedError
        with pytest.raises(PermissionDeniedError, match="(?i)quarantine"):
            await svc.firewall.execute_tool("search_obsidian_vault", {"query": "Architecture"})
        with pytest.raises(PermissionDeniedError, match="(?i)quarantine"):
            await svc.firewall.execute_tool("query_knowledge_graph", {"entity": "project"})
        with pytest.raises(PermissionDeniedError, match="(?i)quarantine"):
            await svc.firewall.execute_tool(
                "write_obsidian_note",
                {"relative_path": "notes/blocked", "content": "nope"},
            )
    finally:
        await svc.stop()
        # health_check() after stop() must not crash
        post_stop_health = svc.health_check()
        assert post_stop_health["status"] == "stopped"
        assert post_stop_health["kg_stats"] == {"nodes": 0, "edges": 0}


@pytest.mark.asyncio
async def test_obsidian_adversarial_regressions(tmp_path: Path):
    # 1. Empty or relative vault_path resolves to None (never CWD)
    assert ObsidianConfig(enabled=True, vault_path="").resolved_vault_path is None  # type: ignore[arg-type]
    assert ObsidianConfig(enabled=True, vault_path=Path("")).resolved_vault_path is None
    assert ObsidianConfig(enabled=True, vault_path="relative/dir").resolved_vault_path is None  # type: ignore[arg-type]
    assert ObsidianConfig(enabled=True, vault_path=None).resolved_vault_path is None

    # 2. Image/file embeds ![[diagram.png]] are not parsed as wikilinks
    parsed = parse_markdown_note("See ![[diagram.png]] and [[RealLink]].", "Note")
    assert parsed.wikilinks == ["reallink"]

    # 3. _caelus/ traversal, drive-letter, and case-insensitive safe_caelus_folder bypasses blocked
    assert ObsidianConfig(enabled=True, caelus_folder=".Obsidian").safe_caelus_folder == "_caelus"
    assert ObsidianConfig(enabled=True, caelus_folder=".obsidian.").safe_caelus_folder == "_caelus"
    vault_dir = tmp_path / "SecVault"
    vault_dir.mkdir()
    vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))
    for bad_rel in ["_caelus/../Private.md", "sub/../../Private.md", ".obsidian/evil.md", "C:evil.md"]:
        with pytest.raises(ValueError):
            vault.write_note(bad_rel, "bad")
    assert not (vault_dir / "Private.md").exists()

    # 4. Stem collisions across folders, frontmatter title != stem, deleted note pruning, and LIKE wildcard escaping
    (vault_dir / "sub").mkdir()
    (vault_dir / "arch.md").write_text("---\ntitle: System Architecture\n---\nLinks to [[Tauri]].\n", encoding="utf-8")
    (vault_dir / "sub" / "arch.md").write_text("# Sub Arch\nLinks to [[Rust]].\n", encoding="utf-8")

    cfg = MemoryConfig(db_path=str(tmp_path / "adv.db"), fts_enabled=True, embedding_enabled=False, min_relevance_score=0.0)
    store = SQLiteMemoryStore(cfg)
    r1 = await vault.sync_vault_to_store(store)
    assert r1 == {"scanned": 2, "updated": 2, "skipped": 0}
    r2 = await vault.sync_vault_to_store(store)
    assert r2 == {"scanned": 2, "updated": 0, "skipped": 2}

    # Frontmatter title != stem still gets kg_neighbors via vault_rel_path/kg_node_id
    retriever = HybridRetriever(store=store, embedding_engine=EmbeddingEngine(cfg), config=cfg)
    # Also seed 25 conversation_history rows mentioning Tauri to verify no category post-filter starvation
    for i in range(25):
        await store.store(MemoryRecord(id=f"hist-{i}", content=f"Tauri chat line {i}", category="conversation_history"))
    hits = await retriever.retrieve("Tauri", limit=5, categories=["obsidian_note"])
    assert len(hits) >= 1
    sys_arch = next(h for h in hits if (h.metadata or {}).get("title") == "System Architecture")
    assert "tauri" in (sys_arch.metadata or {}).get("kg_neighbors", [])

    # LIKE wildcard '_' does not match arbitrary chars, and empty query returns []
    assert await store.search_kg_nodes("") == []
    assert await store.search_kg_nodes("_") == []

    # Deleting a note prunes stale memories & kg_nodes on next sync
    (vault_dir / "sub" / "arch.md").unlink()
    await vault.sync_vault_to_store(store)
    assert store.get_kg_node_sync("sub/arch") is None

    # 5. AutoDream does not export deleted duplicate facts and sync does not re-ingest _caelus/memories/
    await store.store(MemoryRecord(id="dup-1", content="User prefers dark mode", category="facts", created_at=10.0))
    await store.store(MemoryRecord(id="dup-2", content="user  prefers dark mode", category="facts", created_at=20.0))
    dream = AutoDreamConsolidator(store=store, obsidian_vault=vault)
    await dream.run_once()
    assert not (vault_dir / "_caelus" / "memories" / "facts" / "dup-1.md").exists()
    sync_after = await vault.sync_vault_to_store(store)
    assert sync_after["updated"] == 0  # exported dup-2.md was NOT re-ingested as obsidian_note
    store.close()


def test_clean_markdown_excerpt_strips_frontmatter_and_raw_syntax():
    body = (
        "---\n"
        "title: My Note\n"
        "tags: [project]\n"
        "---\n\n"
        "# My Note\n"
        "Uses **Tauri** and [[Rust|the Rust backend]], see [docs](https://example.com).\n\n"
        "## Details\n"
        "- item with `code`\n"
        "> quoted *text*\n"
    )
    excerpt = clean_markdown_excerpt(body, title="My Note")
    assert excerpt == (
        "Uses Tauri and the Rust backend, see docs.\n\n"
        "Details\n"
        "item with code\n"
        "quoted text"
    )
    for raw in ("---", "#", "**", "[[", "]]"):
        assert raw not in excerpt


def test_clean_markdown_excerpt_keeps_other_headings_and_code():
    body = "# Other Heading\n\n```python\n# not a heading\nx = 1  # **kept**\n```\n"
    excerpt = clean_markdown_excerpt(body, title="My Note")
    assert excerpt.startswith("Other Heading")
    assert "# not a heading" in excerpt


def test_clean_markdown_excerpt_preserves_body_between_hr_rules():
    raw_note = (
        "---\n"
        "title: HR Note\n"
        "---\n\n"
        "---\n"
        "Section inside horizontal rules\n"
        "key: value inside body after rule\n"
        "---\n"
        "Trailing paragraph.\n"
    )
    parsed = parse_markdown_note(raw_note, fallback_title="HR Note")
    assert "Section inside horizontal rules" in parsed.body

    excerpt_from_parsed = clean_markdown_excerpt(parsed.body, title=parsed.title, strip_frontmatter=False)
    assert "Section inside horizontal rules" in excerpt_from_parsed
    assert "key: value inside body after rule" in excerpt_from_parsed
    assert "Trailing paragraph." in excerpt_from_parsed

    prose_with_rules = "---\nImportant body prose\n---\nMore text.\n"
    assert "Important body prose" in clean_markdown_excerpt(prose_with_rules)


@pytest.mark.asyncio
async def test_list_markdown_files_os_walk_onerror_preserves_indexed_notes(tmp_path: Path, monkeypatch):
    import hashlib

    vault_dir = tmp_path / "Vault"
    sub_dir = vault_dir / "projects"
    sub_dir.mkdir(parents=True)
    ok_note = vault_dir / "root.md"
    sub_note = sub_dir / "roadmap.md"
    ok_note.write_text("# Root\nRoot body.\n", encoding="utf-8")
    sub_note.write_text("# Roadmap\nProject details.\n", encoding="utf-8")

    store = SQLiteMemoryStore(
        MemoryConfig(db_path=str(tmp_path / "mem.db"), fts_enabled=True, embedding_enabled=False)
    )
    vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))
    stat_cache = {}
    first = await vault.sync_vault_to_store(store, stat_cache=stat_cache)
    assert first["updated"] == 2
    assert "projects/roadmap.md" in stat_cache

    roadmap_mem_id = f"obs-{hashlib.sha256(b'projects/roadmap.md').hexdigest()[:16]}"
    root_mem_id = f"obs-{hashlib.sha256(b'root.md').hexdigest()[:16]}"
    assert store.get_kg_node_sync("roadmap") is not None
    assert await store.get(roadmap_mem_id) is not None

    real_walk = os.walk

    def flaky_subdir_walk(top, *args, **kwargs):
        onerror = kwargs.get("onerror")
        for root, dirs, files in real_walk(top, *args, **kwargs):
            if Path(root) == vault_dir and "projects" in dirs:
                dirs.remove("projects")
                if onerror is not None:
                    onerror(PermissionError(13, "Transient directory error", str(sub_dir)))
            yield root, dirs, files

    monkeypatch.setattr(os, "walk", flaky_subdir_walk)

    # 1. Warm stat_cache preserves both stat_cache entry and SQLite note/KG node
    second = await vault.sync_vault_to_store(store, stat_cache=stat_cache)
    assert second["scanned"] == 1
    assert "projects/roadmap.md" in stat_cache
    assert store.get_kg_node_sync("roadmap") is not None
    assert await store.get(roadmap_mem_id) is not None

    # 2. stat_cache=None also preserves SQLite note and KG node
    third = await vault.sync_vault_to_store(store, stat_cache=None)
    assert third["scanned"] == 1
    assert store.get_kg_node_sync("roadmap") is not None
    assert await store.get(roadmap_mem_id) is not None

    # 3. Root-level os.walk error preserves all indexed notes and KG nodes
    def flaky_root_walk(top, *args, **kwargs):
        onerror = kwargs.get("onerror")
        if onerror is not None:
            onerror(PermissionError(13, "Root directory unreadable", str(vault_dir)))
        return iter(())

    monkeypatch.setattr(os, "walk", flaky_root_walk)
    fourth = await vault.sync_vault_to_store(store, stat_cache=None)
    assert fourth["scanned"] == 0
    assert store.get_kg_node_sync("roadmap") is not None
    assert store.get_kg_node_sync("root") is not None
    assert await store.get(roadmap_mem_id) is not None
    assert await store.get(root_mem_id) is not None

    store.close()
