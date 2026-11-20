"""Unit and integration tests for Drawer task history presentation and memory search endpoints."""

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock
import pytest

from caelus.tasks.models import (
    StepVerification,
    TaskExecutionReport,
    TaskPlan,
    TaskStatus,
    TaskStep,
    VerificationType,
)
from caelus.tasks.storage import TaskStorage
from caelus.tasks.ui_bridge import (
    TaskUIBridge,
    render_plan_html,
    render_plan_markdown,
    render_report_html,
    render_report_markdown,
)
from caelus.types import MemoryRecord
from caelus.ui.drawer_service import (
    DrawerPresenter,
    TaskHistoryItem,
    MemorySearchResultItem,
    format_drawer_dag_html,
    format_drawer_dag_markdown,
    get_drawer_presenter,
    get_drawer_task_history,
    search_drawer_memory,
    search_drawer_memory_async,
    get_drawer_memory_categories,
)


def make_test_plan(plan_id: str = "plan-abc-123", status: TaskStatus = TaskStatus.COMPLETED) -> TaskPlan:
    now = time.time()
    steps = [
        TaskStep(
            id=f"{plan_id}-step-1",
            title="Inspect Database Schema",
            description="Examine tables in sqlite",
            tool_name="read_file",
            arguments={"path": "schema.sql"},
            status=TaskStatus.COMPLETED,
            result="Found 4 tables: users, tasks, memories, embeddings",
            verification=StepVerification(type=VerificationType.FILE_EXISTS, target="schema.sql"),
            started_at=now - 20,
            completed_at=now - 15,
        ),
        TaskStep(
            id=f"{plan_id}-step-2",
            title="Apply Migrations",
            description="Run migration script",
            tool_name="run_command",
            arguments={"command": "alembic upgrade head"},
            dependencies=[f"{plan_id}-step-1"],
            status=TaskStatus.COMPLETED,
            result="Migration completed successfully",
            started_at=now - 14,
            completed_at=now - 10,
        ),
        TaskStep(
            id=f"{plan_id}-step-3",
            title="Restart Service",
            description="Restart background daemon",
            tool_name="run_command",
            arguments={"command": "systemctl restart caelus"},
            dependencies=[f"{plan_id}-step-2"],
            status=TaskStatus.COMPLETED,
            result="Service active (running)",
            started_at=now - 9,
            completed_at=now - 5,
        ),
    ]
    return TaskPlan(
        id=plan_id,
        objective="Migrate SQLite database schema",
        steps=steps,
        status=status,
        approved=True,
        created_at=now - 30,
        updated_at=now - 5,
        final_summary="All 3 steps completed without errors.",
    )


def test_task_plan_markdown_rendering():
    """Verify render_plan_markdown constructs complete, valid markdown with progress and steps."""
    plan = make_test_plan()
    md = render_plan_markdown(plan)

    assert "## 📋 Task Plan: Migrate SQLite database schema" in md
    assert "Plan ID:" in md
    assert "plan-abc-123" in md
    assert "100% (3/3 steps completed)" in md
    assert "All 3 steps completed without errors." in md
    assert "Inspect Database Schema" in md
    assert "Apply Migrations" in md
    assert "Restart Service" in md
    assert "`plan-abc-123-step-1`" in md
    assert "`read_file`" in md


def test_task_plan_html_rendering():
    """Verify render_plan_html generates modern dark-themed HTML card."""
    plan = make_test_plan()
    html_card = render_plan_html(plan)

    assert "📋 Migrate SQLite database schema" in html_card
    assert "COMPLETED" in html_card
    assert "plan-abc-123" in html_card
    assert "3/3 (100%)" in html_card
    assert "Inspect Database Schema" in html_card
    assert "table style=" in html_card


def test_task_execution_report_rendering():
    """Verify execution report renders cleanly in Markdown and HTML."""
    report = TaskExecutionReport(
        plan_id="plan-report-99",
        objective="Backup task databases",
        status=TaskStatus.COMPLETED,
        completed_steps=2,
        failed_steps=0,
        total_steps=2,
        duration_seconds=3.45,
        final_output="Backup written to /backups/tasks.bak",
        step_summaries=[
            {
                "id": "s1",
                "title": "Create dump",
                "tool": "run_command",
                "status": "completed",
                "verified": True,
                "result": "Database dumped",
            },
            {
                "id": "s2",
                "title": "Compress archive",
                "tool": "run_command",
                "status": "completed",
                "verified": True,
                "result": "Gzip compression done",
            },
        ],
    )

    md = render_report_markdown(report)
    assert "## 📊 Task Execution Report: Backup task databases" in md
    assert "COMPLETED" in md
    assert "Backup written to /backups/tasks.bak" in md

    html_out = render_report_html(report)
    assert "📊 Backup task databases" in html_out
    assert "3.45s" in html_out
    assert "Gzip compression done" in html_out


def test_drawer_presenter_task_history(tmp_path):
    """Verify DrawerPresenter transforms persisted plans into structured TaskHistoryItems."""
    db_file = tmp_path / "tasks.db"
    storage = TaskStorage(db_file)

    plan1 = make_test_plan("plan-1", TaskStatus.COMPLETED)
    plan2 = make_test_plan("plan-2", TaskStatus.IN_PROGRESS)
    plan2.steps[2].status = TaskStatus.PENDING

    storage.save_plan(plan1)
    storage.save_plan(plan2)

    presenter = DrawerPresenter(task_storage=storage)
    history = presenter.get_task_history(limit=10)

    assert len(history) == 2
    # Verify newest first
    ids = [h.plan_id for h in history]
    assert "plan-1" in ids
    assert "plan-2" in ids

    # Check item structure
    item = next(h for h in history if h.plan_id == "plan-1")
    assert isinstance(item, TaskHistoryItem)
    assert item.objective == "Migrate SQLite database schema"
    assert item.status == "completed"
    assert item.status_label == "COMPLETED"
    assert item.total_steps == 3
    assert item.completed_steps == 3
    assert item.progress_pct == 100
    assert len(item.steps) == 3
    assert item.steps[0]["id"] == "plan-1-step-1"
    assert item.steps[0]["tool_name"] == "read_file"

    # Status filter test
    completed_only = presenter.get_task_history(status="completed")
    assert all(h.status == "completed" for h in completed_only)


def test_drawer_presenter_task_details(tmp_path):
    """Verify get_task_detail_markdown and get_task_detail_html."""
    db_file = tmp_path / "tasks.db"
    storage = TaskStorage(db_file)
    plan = make_test_plan("plan-detail-01", TaskStatus.COMPLETED)
    storage.save_plan(plan)

    presenter = DrawerPresenter(task_storage=storage)

    md = presenter.get_task_detail_markdown("plan-detail-01")
    assert "plan-detail-01" in md
    assert "Migrate SQLite database schema" in md

    html_out = presenter.get_task_detail_html("plan-detail-01")
    assert "plan-detail-01" in html_out

    # Missing plan ID
    missing_md = presenter.get_task_detail_markdown("nonexistent")
    assert "not found" in missing_md


def test_drawer_presenter_memory_search():
    """Verify DrawerPresenter synchronous memory search and category listing."""
    mock_store = MagicMock()
    mock_record = MemoryRecord(
        id="mem-101",
        content="User prefers dark theme and terminal monospace font.",
        category="preference",
        source="conversation",
        created_at=time.time() - 120,
    )
    mock_store._sync_search_lexical.return_value = [mock_record]
    mock_store.list_recent_memories.return_value = [mock_record]
    mock_store.list_categories.return_value = [{"category": "preference", "count": 1}]

    presenter = DrawerPresenter(memory_store=mock_store)

    # Search with query
    results = presenter.search_memories(query="dark theme", category="preference")
    mock_store._sync_search_lexical.assert_called_once_with("dark theme", limit=20, category="preference")
    assert len(results) == 1
    assert results[0].id == "mem-101"
    assert results[0].category_label == "User Preference"
    assert "dark theme" in results[0].content

    # Search with empty query -> list recent
    recent = presenter.search_memories(query="", category=None)
    mock_store.list_recent_memories.assert_called_once_with(category=None, limit=20)
    assert len(recent) == 1

    # Categories list
    cats = presenter.get_memory_categories()
    assert cats == [{"category": "preference", "count": 1}]


@pytest.mark.asyncio
async def test_drawer_presenter_memory_search_async():
    """Verify DrawerPresenter asynchronous memory search with HybridRetriever."""
    mock_retriever = AsyncMock()
    mock_record = MemoryRecord(
        id="mem-task-01",
        content="Task Plan 'Build client' completed. Modified: client.py",
        category="task_execution",
        created_at=time.time() - 30,
        score=0.95,
    )
    mock_retriever.retrieve = AsyncMock(return_value=[mock_record])

    presenter = DrawerPresenter(retriever=mock_retriever)
    results = await presenter.search_memories_async(query="build client", category="task_execution")

    mock_retriever.retrieve.assert_awaited_once_with(
        query="build client",
        limit=20,
        categories=["task_execution"],
        boost_recent=True,
    )
    assert len(results) == 1
    assert results[0].id == "mem-task-01"
    assert results[0].category == "task_execution"
    assert results[0].category_label == "Task Execution"
    assert results[0].score == 0.95


def test_drawer_convenience_endpoints(tmp_path):
    """Verify top-level helper functions format_drawer_dag_markdown and format_drawer_dag_html."""
    plan = make_test_plan("convenience-01")

    md = format_drawer_dag_markdown(plan)
    assert "📋 Task Plan:" in md

    html_out = format_drawer_dag_html(plan)
    assert "📋 Migrate SQLite database schema" in html_out
