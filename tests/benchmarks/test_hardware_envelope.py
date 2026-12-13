"""Phase 8 Hardware Envelope Benchmarks for Lenovo LOQ (RTX 3050 6GB VRAM, 16GB RAM, Windows 11)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from caelus.config import MemoryConfig
from caelus.gateway.resource_governor import ResourceGovernor
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.tools.uia import reset_abort_event, signal_abort_event
from caelus.types import MemoryRecord


def test_hardware_resource_governor_rtx3050_policy():
    gov = ResourceGovernor(single_gpu_model_policy=True, ram_critical_pct=85.0)
    snap = gov.get_snapshot()
    assert snap.ram_total_gb > 0
    assert gov.single_gpu_model_policy is True
    assert gov.ram_critical_pct == 85.0


def test_hardware_uia_abort_event_under_10ms():
    reset_abort_event()
    try:
        t0 = time.perf_counter()
        signal_abort_event()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert elapsed_ms < 10.0
    finally:
        reset_abort_event()


@pytest.mark.asyncio
async def test_hardware_sqlite_fts5_query_envelope(tmp_path: Path):
    mem_cfg = MemoryConfig(db_path=str(tmp_path / "bench_memory.db"), embedding_enabled=False)
    store = SQLiteMemoryStore(mem_cfg)
    try:
        for i in range(100):
            await store.store(
                MemoryRecord(id=f"bench-{i}", content=f"CAELUS hardware envelope test record {i} RTX 3050")
            )
        t0 = time.perf_counter()
        hits = await store.search_lexical("RTX 3050", limit=10)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        assert len(hits) == 10
        assert elapsed_ms < 250.0
    finally:
        store.close()
