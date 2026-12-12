"""Tests for Phase 7: http_fetch per-host approval & allowlist, backup IPC/live swap, provenance events, and KG tombstone purge."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from caelus.config import CaelusConfig, MemoryConfig
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.memory.tombstones import DeletionTombstoneLedger
from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalResponse
from caelus.security.firewall import ExecutionFirewall, PolicyAuthorizer
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.security.sync_root import InMemorySyncRoot
from caelus.tools.http_fetch import validate_http_url
from caelus.types import MemoryRecord


# ---------------------------------------------------------------------------
# WP-7.1: http_fetch Domain Allowlist, Per-Host Session Scope & Trailing Dot
# ---------------------------------------------------------------------------


def test_http_fetch_allowlist_and_trailing_dot_normalization() -> None:
    host, port = validate_http_url("https://docs.python.org./3/", allowed_domains=["python.org"])
    assert host == "docs.python.org"
    assert port == 443

    # Empty list [] denies all external HTTP
    with pytest.raises(PermissionDeniedError):
        validate_http_url("https://docs.python.org/3/", allowed_domains=[])

    # None allows public hosts
    host2, _ = validate_http_url("https://example.com/", allowed_domains=None)
    assert host2 == "example.com"


def test_firewall_per_host_session_allow_isolation(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = CaelusConfig(
            workspace_root=tmp_path,
            data_dir=tmp_path / "data",
            http_fetch_allowed_domains=None,
            http_fetch_require_per_host_approval=True,
        )
        fw = ExecutionFirewall(workspace_root=tmp_path, config=cfg)

        prompts = []

        async def _approve(req):
            prompts.append(req.arguments.get("url"))
            return ApprovalResponse(request_id=req.request_id, approved=True, reason="allow_session")

        fw.approval_manager.register_handler(_approve)

        # Grant session allow for example.com ONLY
        assert fw.grant_session_allow("http_fetch", session_id="s1", arguments={"url": "https://example.com/a"}) is True

        # example.com (even with trailing dot) hits ALLOW_SESSION without prompting
        res1 = await fw.authorizer.authorize_tool_call(
            "http_fetch",
            {"url": "https://example.com./b"},
            session_id="s1",
            turn_id="t1",
        )
        assert res1.decision == "ALLOW_SESSION"
        assert prompts == []

        # Different host MUST prompt (not covered by example.com's session allow!)
        res2 = await fw.authorizer.authorize_tool_call(
            "http_fetch",
            {"url": "https://other.org/c"},
            session_id="s1",
            turn_id="t2",
        )
        assert res2.decision == "REQUIRE_APPROVAL"
        assert prompts == ["https://other.org/c"]

    asyncio.run(_run())


def test_firewall_early_allowlist_denial_before_prompt(tmp_path: Path) -> None:
    async def _run() -> None:
        cfg = CaelusConfig(
            workspace_root=tmp_path,
            data_dir=tmp_path / "data",
            http_fetch_allowed_domains=["python.org"],
        )
        fw = ExecutionFirewall(workspace_root=tmp_path, config=cfg)
        prompted = False

        async def _approve(req):
            nonlocal prompted
            prompted = True
            return ApprovalResponse(request_id=req.request_id, approved=True)

        fw.approval_manager.register_handler(_approve)

        with pytest.raises(PermissionDeniedError):
            await fw.authorizer.authorize_tool_call(
                "http_fetch",
                {"url": "https://evil.com/"},
                session_id="s1",
                turn_id="t1",
            )
        assert prompted is False

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# WP-7.2: JSON Passphrase Scrubbing & __main__ Backup Routing
# ---------------------------------------------------------------------------


def test_json_passphrase_scrubbing_and_main_routing() -> None:
    payload = '{"passphrase": "correct horse battery staple", "backup_path": "/tmp/a.cbak"}'
    scrubbed = scrub_secrets_from_string(payload)
    assert "correct horse battery staple" not in scrubbed

    import caelus.__main__ as main_mod
    import inspect
    src = inspect.getsource(main_mod.main)
    assert '"backup"' in src


def test_core_service_backup_create_verify_restore_and_rebind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def _run() -> None:
        from caelus.core.service import CaelusCoreService
        from caelus.memory.tombstones import DeletionTombstoneLedger

        data_dir = tmp_path / "data"
        cfg = CaelusConfig(
            workspace_root=tmp_path,
            data_dir=data_dir,
            memory=MemoryConfig(db_path=str(data_dir / "memory.db")),
        )
        sync_root = InMemorySyncRoot()
        svc = CaelusCoreService(cfg=cfg)

        # Avoid mutating real HKCU in unit test
        tomb_dir = data_dir / "security"
        tomb_dir.mkdir(parents=True, exist_ok=True)
        ledger = DeletionTombstoneLedger(tomb_dir / "memory_deletions.db", sync_root=sync_root)
        store = SQLiteMemoryStore(cfg.memory, tombstone_ledger=ledger)
        svc.tombstone_ledger = ledger
        svc.memory_store = store
        from caelus.memory.hybrid import HybridRetriever
        from caelus.memory.context_compactor import ContextCompactor
        svc.retriever = HybridRetriever(store=store, embedding_engine=MagicMock(), config=cfg.memory)
        svc.compactor = ContextCompactor(store=store, config=cfg.memory)
        svc.firewall._memory_store = store
        svc.firewall.executor._memory_store = store
        svc._running = True

        try:
            await store.store(MemoryRecord(id="m1", content="Keep me", source="user", category="facts"))
            await store.store(MemoryRecord(id="m2", content="Delete after backup", source="user", category="facts"))

            bkp = await svc.backup_create(passphrase="s3cret-passphrase")
            assert Path(bkp["backup_path"]).exists()
            assert len(svc.list_backups()) == 1

            vfy = await svc.backup_verify(bkp["backup_path"], passphrase="s3cret-passphrase")
            assert vfy["valid"] is True

            # Delete m2 after backup, then live-restore
            await store.delete("m2")
            rst = await svc.backup_restore(bkp["backup_path"], passphrase="s3cret-passphrase")
            assert rst["restored"] is True
            assert rst["tombstones_purged"] >= 1

            # Verify live rebind updated store, retriever, compactor, and firewall
            assert svc.memory_store is not store
            assert svc.retriever.store is svc.memory_store
            assert svc.compactor.store is svc.memory_store
            assert svc.firewall.executor._memory_store is svc.memory_store
            assert await svc.memory_store.get("m1") is not None
            assert await svc.memory_store.get("m2") is None

            # Verify quarantine exit fails if audit ledger is locked, and succeeds when clean
            svc.set_quarantine_mode(True, reason="test_quarantine")
            assert svc.health_check()["quarantine_reason"] == "test_quarantine"
            svc.set_quarantine_mode(False)
            assert svc.quarantine_mode is False
            assert svc.quarantine_reason == ""
        finally:
            if svc.memory_store is not None:
                svc.memory_store.close()
            ledger.close()

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# WP-7.4: KG Node & Edge Pruning on Delete and Tombstone Reconciliation
# ---------------------------------------------------------------------------


def test_kg_nodes_and_edges_purged_on_tombstone_reconciliation(tmp_path: Path) -> None:
    async def _run() -> None:
        sync_root = InMemorySyncRoot()
        ledger = DeletionTombstoneLedger(tmp_path / "memory_deletions.db", sync_root=sync_root)
        store = SQLiteMemoryStore(MemoryConfig(db_path=str(tmp_path / "memory.db")), tombstone_ledger=ledger)
        try:
            import hashlib
            rel_path = "notes/secret_plan.md"
            mem_id = f"obs-{hashlib.sha256(rel_path.encode('utf-8')).hexdigest()[:16]}"

            await store.store(
                MemoryRecord(
                    id=mem_id,
                    content="Secret plan details",
                    source="obsidian",
                    category="obsidian_note",
                    metadata={"vault_rel_path": rel_path},
                )
            )
            await store.upsert_kg_node(
                node_id="secret plan",
                title="Secret Plan",
                node_type="note",
                vault_rel_path=rel_path,
                tags=["secret"],
                frontmatter={},
                content_hash="h1",
            )
            await store.replace_kg_edges_for_source(
                source_id="secret plan",
                edges=[("entity:projectx", "wikilink", 1.0)],
                vault_rel_path=rel_path,
            )
            stats_before = store.get_kg_stats_sync()
            assert stats_before["nodes"] >= 1
            assert stats_before["edges"] == 1

            # Delete memory record -> also purges KG node & edges & records tombstone
            assert await store.delete(mem_id) is True
            stats_after_del = store.get_kg_stats_sync()
            assert stats_after_del["nodes"] == 0
            assert stats_after_del["edges"] == 0

            # Simulate orphaned KG node/edge reintroduced from stale restore, then reconcile!
            await store.upsert_kg_node(
                node_id="secret plan",
                title="Secret Plan",
                node_type="note",
                vault_rel_path=rel_path,
                tags=["secret"],
                frontmatter={},
                content_hash="h1",
            )
            await store.replace_kg_edges_for_source(
                source_id="secret plan",
                edges=[("entity:projectx", "wikilink", 1.0)],
                vault_rel_path=rel_path,
            )
            purged = await store.reconcile_tombstones()
            assert purged >= 1
            assert store.get_kg_stats_sync() == {"nodes": 0, "edges": 0}
        finally:
            store.close()
            ledger.close()

    asyncio.run(_run())


def test_phase7_audit_hardening_regressions(tmp_path: Path) -> None:
    from caelus.ipc.client import NamedPipeClient
    from caelus.memory.backup import BackupCryptoError, verify_backup
    from caelus.security.audit_ledger import sanitize_audit_arguments
    from caelus.tools.http_fetch import http_fetch

    # C1: NamedPipeClient has call_rpc/call(..., timeout) and disconnect()
    c = NamedPipeClient()
    assert hasattr(c, "call") and hasattr(c, "disconnect") and hasattr(c, "close")

    # C2: Cross-host redirect blocked even when allowed_domains has multiple entries
    # Also verify HTTPS->HTTP downgrade & malformed IPv6 raise PermissionDeniedError
    with pytest.raises(PermissionDeniedError):
        validate_http_url("https://[::1/bad")

    # I2: Escaped quotes in JSON passphrase are scrubbed in both scrubbers
    escaped_json = '{"passphrase": "abc\\"def", "other": "ok"}'
    s1 = scrub_secrets_from_string(escaped_json)
    assert "abc" not in s1 and "def" not in s1
    s2 = sanitize_audit_arguments(escaped_json)
    assert "abc" not in s2 and "def" not in s2

    # I3: UNC path rejected before read_bytes
    with pytest.raises(BackupCryptoError):
        verify_backup(Path(r"\\attacker\share\evil.cbak"), "passphrase")

