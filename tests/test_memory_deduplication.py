"""Unit tests for vector similarity deduplication in memory ingestion (WP-2.4.2 / MEM-P2-01)."""

import math
from pathlib import Path
import pytest
from unittest.mock import AsyncMock, MagicMock

from shamu.config import MemoryConfig
from shamu.memory.sqlite import SQLiteMemoryStore as SQLiteStoreAlias
from shamu.memory.store import SQLiteMemoryStore as StoreAlias
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.tasks.executor import ingest_task_execution_report
from shamu.tasks.models import TaskExecutionReport, TaskPlan, TaskStatus, TaskStep
from shamu.types import MemoryRecord


def normalize(vec):
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm > 0 else vec


@pytest.fixture
def temp_store(tmp_path: Path):
    db_file = tmp_path / "test_dedup.db"
    store = SQLiteMemoryStore(MemoryConfig(db_path=str(db_file), fts_enabled=True))
    yield store
    store.close()


def test_memory_module_aliases():
    """Verify shamu.memory.sqlite and shamu.memory.store export SQLiteMemoryStore."""
    assert SQLiteStoreAlias is SQLiteMemoryStore
    assert StoreAlias is SQLiteMemoryStore


@pytest.mark.asyncio
async def test_store_deduplication_threshold_merge(temp_store: SQLiteMemoryStore):
    """Verify that records with vector similarity >= 0.92 merge into existing record."""
    # Base vector: 4-dimensional
    vec1 = normalize([1.0, 0.05, 0.0, 0.0])
    rec1 = MemoryRecord(
        id="mem-original",
        content="Task Plan 'Migrate DB' executed successfully. Modified: schema.sql",
        category="task_execution",
        metadata={"run": 1, "status": "ok"},
    )
    res_id1 = await temp_store.store(rec1, embedding=vec1, deduplicate=True)
    assert res_id1 == "mem-original"

    # Near identical vector: similarity ~0.999 > 0.92
    vec2 = normalize([1.0, 0.06, 0.0, 0.0])
    rec2 = MemoryRecord(
        id="mem-duplicate",
        content="Task Plan 'Migrate DB' executed successfully with updated schema. Modified: schema.sql",
        category="task_execution",
        metadata={"run": 2, "extra_info": "checked"},
    )

    # Ingest with deduplicate=True
    res_id2 = await temp_store.store(rec2, embedding=vec2, deduplicate=True, similarity_threshold=0.92)

    # Must merge into 'mem-original' rather than creating 'mem-duplicate'
    assert res_id2 == "mem-original"

    # Verify only 1 record exists in store
    recent = temp_store.list_recent_memories(limit=10)
    assert len(recent) == 1
    stored = recent[0]
    assert stored.id == "mem-original"
    assert "updated schema" in stored.content
    assert stored.metadata.get("deduplicated") is True
    assert stored.metadata.get("merged_from_id") == "mem-duplicate"
    assert stored.metadata.get("run") == 2
    assert stored.metadata.get("extra_info") == "checked"
    assert stored.metadata.get("update_count") == 2


@pytest.mark.asyncio
async def test_store_distinct_vector_no_deduplication(temp_store: SQLiteMemoryStore):
    """Verify that records with vector similarity < 0.92 are stored separately."""
    vec1 = normalize([1.0, 0.0, 0.0, 0.0])
    rec1 = MemoryRecord(
        id="mem-1",
        content="Database backup completed",
        category="task_execution",
    )
    await temp_store.store(rec1, embedding=vec1, deduplicate=True)

    # Orthogonal / distinct vector: similarity 0.0 < 0.92
    vec2 = normalize([0.0, 1.0, 0.0, 0.0])
    rec2 = MemoryRecord(
        id="mem-2",
        content="Frontend UI assets bundled",
        category="task_execution",
    )
    res_id2 = await temp_store.store(rec2, embedding=vec2, deduplicate=True, similarity_threshold=0.92)

    assert res_id2 == "mem-2"
    recent = temp_store.list_recent_memories(limit=10)
    assert len(recent) == 2


@pytest.mark.asyncio
async def test_store_with_deduplication_helper(temp_store: SQLiteMemoryStore):
    """Verify store_with_deduplication returns (record_id, is_merged)."""
    vec1 = normalize([0.5, 0.5, 0.5, 0.5])
    rec1 = MemoryRecord(id="rec-alpha", content="Initial authentication flow implemented")
    target_id1, is_merged1 = await temp_store.store_with_deduplication(rec1, embedding=vec1)
    assert target_id1 == "rec-alpha"
    assert is_merged1 is False

    # Near duplicate vector
    vec2 = normalize([0.5, 0.51, 0.49, 0.5])
    rec2 = MemoryRecord(id="rec-beta", content="Initial authentication flow refined")
    target_id2, is_merged2 = await temp_store.store_with_deduplication(rec2, embedding=vec2)
    assert target_id2 == "rec-alpha"
    assert is_merged2 is True


@pytest.mark.asyncio
async def test_ingest_task_execution_report_deduplication(temp_store: SQLiteMemoryStore):
    """Verify ingest_task_execution_report merges duplicate runs into existing task memory."""
    mock_engine = MagicMock()
    mock_engine.is_available.return_value = True

    # Two slightly varying embeddings for successive runs
    vec1 = normalize([1.0, 0.1, 0.0, 0.0])
    vec2 = normalize([1.0, 0.12, 0.0, 0.0])

    mock_engine.embed_text_async = AsyncMock(side_effect=[vec1, vec2])

    report1 = TaskExecutionReport(
        plan_id="plan-deploy-1",
        objective="Deploy landing page",
        status=TaskStatus.COMPLETED,
        completed_steps=2,
        failed_steps=0,
        total_steps=2,
        duration_seconds=1.2,
        final_output="Deployed v1",
        step_summaries=[{"id": "s1", "title": "Build", "status": "completed"}],
    )

    id1 = await ingest_task_execution_report(report1, memory_store=temp_store, embedding_engine=mock_engine)
    assert id1 == "task-plan-deploy-1"

    # Second run of same/similar task
    report2 = TaskExecutionReport(
        plan_id="plan-deploy-2",
        objective="Deploy landing page",
        status=TaskStatus.COMPLETED,
        completed_steps=2,
        failed_steps=0,
        total_steps=2,
        duration_seconds=1.5,
        final_output="Deployed v2",
        step_summaries=[{"id": "s1", "title": "Build", "status": "completed"}],
    )

    id2 = await ingest_task_execution_report(report2, memory_store=temp_store, embedding_engine=mock_engine)

    # Should merge into the first task record
    assert id2 == "task-plan-deploy-1"
    recent = temp_store.list_recent_memories(limit=5)
    assert len(recent) == 1
    assert recent[0].id == "task-plan-deploy-1"
    assert recent[0].metadata.get("deduplicated") is True
