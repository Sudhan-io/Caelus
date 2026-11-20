"""Tests for MEM-P0-01 (Task Execution Report Memory Ingestion) and DEF-INT-01 (search_local_history fix).

Verifies that:
1. Completed and failed TaskPlans produce structured episodic memory records in SQLiteMemoryStore.
2. Modified file paths across steps (write_file, append_file, delete_file) are properly extracted.
3. 384-d vector embeddings are generated and stored alongside task reports.
4. Subsequent user queries (e.g. "What did you change in the last task?") successfully retrieve the task summary via HybridRetriever.
5. The firewall tool search_local_history routes through HybridRetriever with clean Markdown formatting (no raw Python dataclass reprs).
6. TaskRunner is exported as a backwards-compatible alias to TaskExecutor with completion callback support.
"""

from pathlib import Path
from typing import Any, Dict, List
import pytest

from caelus.config import MemoryConfig
from caelus.memory.embedding import EmbeddingEngine, MockEmbeddingBackend
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.approval_manager import ApprovalManager
from caelus.security.firewall import ExecutionFirewall, HistorySearchResult
from caelus.tasks.executor import (
    TaskExecutor,
    TaskRunner,
    format_task_episodic_memory,
    ingest_task_execution_report,
)
from caelus.tasks.models import (
    TaskExecutionReport,
    TaskPlan,
    TaskStatus,
    TaskStep,
)


@pytest.fixture
def memory_setup(tmp_path: Path):
    db_file = tmp_path / "test_task_memory.db"
    cfg = MemoryConfig(
        db_path=str(db_file),
        fts_enabled=True,
        hybrid_rrf_k=60,
        max_retrieved_memories=5,
    )
    store = SQLiteMemoryStore(cfg)
    mock_backend = MockEmbeddingBackend(dim=384)
    embedding_engine = EmbeddingEngine(cfg, backend=mock_backend)
    retriever = HybridRetriever(store, embedding_engine, cfg)
    yield {
        "cfg": cfg,
        "store": store,
        "embedding_engine": embedding_engine,
        "retriever": retriever,
        "tmp_path": tmp_path,
    }
    store.close()


def test_format_task_episodic_memory_extracts_modified_files():
    plan = TaskPlan(
        id="plan-test-01",
        objective="Refactor auth router and configuration",
        steps=[
            TaskStep(
                id="step-1",
                title="Create new auth router",
                tool_name="write_file",
                arguments={"path": "src/caelus/auth.py", "content": "# auth logic"},
                status=TaskStatus.COMPLETED,
                result="File written successfully: src/caelus/auth.py",
            ),
            TaskStep(
                id="step-2",
                title="Append router registration",
                tool_name="append_file",
                arguments={"path": "src/caelus/app.py", "content": "\ninclude_router(auth)"},
                status=TaskStatus.COMPLETED,
                result="Appended successfully to: src/caelus/app.py",
            ),
        ],
        status=TaskStatus.COMPLETED,
        final_summary="Successfully refactored auth module",
    )
    report = TaskExecutionReport(
        plan_id=plan.id,
        objective=plan.objective,
        status=plan.status,
        total_steps=2,
        completed_steps=2,
        failed_steps=0,
        duration_seconds=1.25,
        step_summaries=[
            {
                "id": "step-1",
                "title": "Create new auth router",
                "tool": "write_file",
                "status": "completed",
                "result": "File written successfully: src/caelus/auth.py",
            },
            {
                "id": "step-2",
                "title": "Append router registration",
                "tool": "append_file",
                "status": "completed",
                "result": "Appended successfully to: src/caelus/app.py",
            },
        ],
        final_output="Successfully refactored auth module",
    )

    rec = format_task_episodic_memory(report, plan)
    assert rec.id == "task-plan-test-01"
    assert rec.category == "task_execution"
    assert rec.source == "task_executor"
    assert "Task Execution Report for: Refactor auth router" in rec.content
    assert "Status: SUCCESS" in rec.content
    assert "src/caelus/auth.py" in rec.content
    assert "src/caelus/app.py" in rec.content
    assert "src/caelus/auth.py" in rec.metadata["modified_files"]
    assert "src/caelus/app.py" in rec.metadata["modified_files"]


@pytest.mark.asyncio
async def test_task_executor_auto_ingestion_on_success(memory_setup):
    store = memory_setup["store"]
    embedding_engine = memory_setup["embedding_engine"]
    tmp_path = memory_setup["tmp_path"]

    fw = ExecutionFirewall(workspace_root=tmp_path, memory_store=store)
    executor = TaskExecutor(
        firewall=fw,
        memory_store=store,
        embedding_engine=embedding_engine,
    )

    async def auto_approve(req):
        from caelus.security.approval_manager import ApprovalResponse
        return ApprovalResponse(request_id=req.request_id, approved=True)

    executor.register_approval_handler(auto_approve)

    test_file = tmp_path / "created_file.txt"
    plan = TaskPlan(
        id="plan-auto-01",
        objective="Create configuration file for service",
        approved=True,
        steps=[
            TaskStep(
                id="step-1",
                title="Write configuration",
                tool_name="write_file",
                arguments={"path": str(test_file), "content": "KEY=VALUE\n"},
            ),
        ],
    )

    report = await executor.execute(plan)
    assert report.completed_steps == 1
    assert report.status == TaskStatus.COMPLETED

    # Verify episodic memory was automatically persisted in store
    saved_rec = await store.get("task-plan-auto-01")
    assert saved_rec is not None
    assert saved_rec.category == "task_execution"
    assert "Create configuration file for service" in saved_rec.content
    assert str(test_file) in saved_rec.content

    # Verify dense vector embedding was stored
    cursor = store._conn.cursor()
    cursor.execute("SELECT dims FROM embeddings WHERE memory_id = ?;", ("task-plan-auto-01",))
    row = cursor.fetchone()
    cursor.close()
    assert row is not None
    assert row["dims"] == 384


@pytest.mark.asyncio
async def test_task_executor_auto_ingestion_on_failure(memory_setup):
    store = memory_setup["store"]
    embedding_engine = memory_setup["embedding_engine"]
    tmp_path = memory_setup["tmp_path"]

    fw = ExecutionFirewall(workspace_root=tmp_path, memory_store=store)
    executor = TaskExecutor(
        firewall=fw,
        memory_store=store,
        embedding_engine=embedding_engine,
    )

    async def auto_approve(req):
        from caelus.security.approval_manager import ApprovalResponse
        return ApprovalResponse(request_id=req.request_id, approved=True)

    executor.register_approval_handler(auto_approve)

    plan = TaskPlan(
        id="plan-fail-01",
        objective="Execute invalid operation",
        approved=True,
        steps=[
            TaskStep(
                id="step-fail",
                title="Read non-existent file",
                tool_name="read_file",
                arguments={"path": str(tmp_path / "does_not_exist.txt")},
            ),
        ],
    )

    report = await executor.execute(plan, abort_on_failure=True)
    assert report.failed_steps == 1
    assert report.status == TaskStatus.FAILED

    saved_rec = await store.get("task-plan-fail-01")
    assert saved_rec is not None
    assert saved_rec.category == "task_execution"
    assert "Status: FAILED" in saved_rec.content
    assert "Execute invalid operation" in saved_rec.content


@pytest.mark.asyncio
async def test_subsequent_user_query_retrieves_task_summary(memory_setup):
    store = memory_setup["store"]
    embedding_engine = memory_setup["embedding_engine"]
    retriever = memory_setup["retriever"]
    tmp_path = memory_setup["tmp_path"]

    fw = ExecutionFirewall(workspace_root=tmp_path, memory_store=store)
    executor = TaskExecutor(
        firewall=fw,
        memory_store=store,
        embedding_engine=embedding_engine,
    )

    async def auto_approve(req):
        from caelus.security.approval_manager import ApprovalResponse
        return ApprovalResponse(request_id=req.request_id, approved=True)

    executor.register_approval_handler(auto_approve)

    modified_file = tmp_path / "settings.json"
    plan = TaskPlan(
        id="plan-query-01",
        objective="Update billing settings configuration",
        approved=True,
        steps=[
            TaskStep(
                id="step-1",
                title="Write billing settings",
                tool_name="write_file",
                arguments={"path": str(modified_file), "content": '{"tier": "enterprise"}'},
            ),
        ],
    )
    await executor.execute(plan)

    # User subsequently asks what was changed in the last task
    query = "What did you change in the last task regarding billing settings?"
    results = await retriever.retrieve(query, limit=3)

    assert len(results) >= 1
    top = results[0]
    assert top.id == "task-plan-query-01"
    assert top.category == "task_execution"
    assert "Update billing settings configuration" in top.content
    assert str(modified_file) in top.content


@pytest.mark.asyncio
async def test_firewall_search_local_history_routes_through_hybrid_retriever(memory_setup):
    store = memory_setup["store"]
    retriever = memory_setup["retriever"]
    embedding_engine = memory_setup["embedding_engine"]
    tmp_path = memory_setup["tmp_path"]

    fw = ExecutionFirewall(
        workspace_root=tmp_path,
        memory_store=store,
        retriever=retriever,
    )
    executor = TaskExecutor(
        firewall=fw,
        memory_store=store,
        embedding_engine=embedding_engine,
    )

    # Ingest a task
    target_path = tmp_path / "security_policy.yaml"
    plan = TaskPlan(
        id="plan-fw-01",
        objective="Establish Zero-Trust network security policy",
        approved=True,
        steps=[
            TaskStep(
                id="step-1",
                title="Write security policy",
                tool_name="write_file",
                arguments={"path": str(target_path), "content": "zero_trust: true"},
            ),
        ],
    )
    await executor.execute(plan)

    # Invoke search_local_history tool through firewall
    res = await fw.execute_tool(
        tool_name="search_local_history",
        arguments={"query": "Zero-Trust network security policy"},
    )

    # Must be a list for backward compatibility
    assert isinstance(res, list)
    assert isinstance(res, HistorySearchResult)
    assert len(res) >= 1
    assert "Establish Zero-Trust" in res[0].content

    # Converting to string must format clean Markdown, NOT raw dataclass repr or internal row IDs
    rendered_str = str(res)
    assert rendered_str.startswith("### Local History Search Results:")
    assert "[task_execution] Task Execution Report for: Establish Zero-Trust" in rendered_str
    assert "MemoryRecord(" not in rendered_str
    assert "id='task-plan-fw-01'" not in rendered_str


def test_task_runner_alias_and_callbacks():
    assert TaskRunner is TaskExecutor

    fw = ExecutionFirewall()
    runner = TaskRunner(firewall=fw)

    callback_called = False

    def on_done(report: TaskExecutionReport, plan: TaskPlan):
        nonlocal callback_called
        callback_called = True

    runner.register_completion_callback(on_done)
    assert len(runner._completion_callbacks) == 1
