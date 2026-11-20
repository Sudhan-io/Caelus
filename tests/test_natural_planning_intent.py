"""Tests for natural language planning intent detection and strengthened memory retrieval."""

import asyncio
import time
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from caelus.tasks.planner import TaskPlanner, detect_planning_intent
from caelus.tasks.models import TaskPlan, TaskStep
from caelus.memory.hybrid import HybridRetriever
from caelus.types import ChatChunk, MemoryRecord


# ============================================================================
# 1. Natural Planning Intent Detection Unit Tests
# ============================================================================

def test_detect_planning_intent_slash_command():
    """Verify /plan slash commands with and without objectives."""
    # Empty /plan
    is_plan, obj = detect_planning_intent("/plan")
    assert is_plan is True
    assert obj is None

    # Empty /plan with trailing spaces
    is_plan, obj = detect_planning_intent("  /plan   ")
    assert is_plan is True
    assert obj is None

    # /plan with objective
    is_plan, obj = detect_planning_intent("/plan refactor authentication flow")
    assert is_plan is True
    assert obj == "refactor authentication flow"

    # Multi-line /plan
    is_plan, obj = detect_planning_intent("/plan\nsetup redis and postgres")
    assert is_plan is True
    assert obj == "setup redis and postgres"


def test_detect_planning_intent_natural_language_phrases():
    """Verify various natural language planning requests trigger intent detection."""
    test_cases = [
        ("Create a plan to refactor database schema", "refactor database schema"),
        ("Please create a plan for migrating to postgres", "migrating to postgres"),
        ("Plan out the deployment pipeline", "the deployment pipeline"),
        ("Please generate a task plan for caching layer", "caching layer"),
        ("Generate a plan to clean up docker images", "clean up docker images"),
        ("Let's make a plan to migrate data", "migrate data"),
        ("Can you plan the release process?", "the release process"),
        ("Could you please make a plan to optimize SQL queries", "optimize SQL queries"),
        ("I need a plan to build the desktop client", "build the desktop client"),
        ("We need to plan out the testing phase", "the testing phase"),
        ("Devise a plan for disaster recovery", "disaster recovery"),
    ]

    for utterance, expected_fragment in test_cases:
        is_plan, obj = detect_planning_intent(utterance)
        assert is_plan is True, f"Failed to detect intent for: '{utterance}'"
        assert obj is not None, f"Expected non-empty objective for: '{utterance}'"
        assert expected_fragment.lower() in obj.lower(), f"Expected '{expected_fragment}' in '{obj}'"


def test_detect_planning_intent_negative_cases():
    """Verify informational queries about existing plans or non-planning queries are rejected."""
    non_planning_inputs = [
        "What is your plan?",
        "What's the plan?",
        "Do you have a plan for tonight?",
        "Explain the plan to me",
        "Describe the plan",
        "Show me the plan",
        "Status of the plan?",
        "How is the plan progressing?",
        "Tell me about the plan",
        "What was the plan again?",
        "Hello Caelus, how are you?",
        "Write a python script to calculate fibonacci",
        "What time is it in Tokyo?",
        "",
        "   ",
        None,
    ]

    for text in non_planning_inputs:
        is_plan, obj = detect_planning_intent(text)
        assert is_plan is False, f"Erroneously detected planning intent for: '{text}'"
        assert obj is None, f"Objective should be None for: '{text}'"


# ============================================================================
# 2. HybridRetriever Context Strengthening Tests
# ============================================================================

@pytest.mark.asyncio
async def test_retrieve_task_context_formatting():
    """Verify retrieve_task_context extracts and formats episodic task memories."""
    mock_store = AsyncMock()
    mock_embedding = AsyncMock()
    mock_config = MagicMock()
    mock_config.max_retrieved_memories = 3

    records = [
        MemoryRecord(
            id="mem-1",
            content="Task Plan 'Migrate DB' executed successfully. Modified files: db/schema.sql, db/models.py",
            category="task_execution",
            created_at=time.time() - 100,
        ),
        MemoryRecord(
            id="mem-2",
            content="Task Plan 'Refactor Auth' executed successfully. Modified files: auth/tokens.py",
            category="task_execution",
            created_at=time.time() - 50,
        ),
    ]

    retriever = HybridRetriever(store=mock_store, embedding_engine=mock_embedding, config=mock_config)
    retriever.retrieve = AsyncMock(return_value=records)

    context = await retriever.retrieve_task_context("database refactoring", limit=2)

    retriever.retrieve.assert_awaited_once_with(
        query="database refactoring",
        limit=2,
        categories=["task_execution", "task_history", "facts", "preference"],
        boost_recent=True,
    )
    assert "Relevant Prior Task & Execution Context" in context
    assert "Task Plan 'Migrate DB'" in context
    assert "Task Plan 'Refactor Auth'" in context


@pytest.mark.asyncio
async def test_retrieve_task_context_empty():
    """Verify retrieve_task_context returns empty string when no relevant memories exist."""
    mock_store = AsyncMock()
    mock_embedding = AsyncMock()
    mock_config = MagicMock()

    retriever = HybridRetriever(store=mock_store, embedding_engine=mock_embedding, config=mock_config)
    retriever.retrieve = AsyncMock(return_value=[])

    context = await retriever.retrieve_task_context("brand new objective", limit=3)
    assert context == ""


def test_recency_boost_logic():
    """Verify that _apply_recency_boost ranks fresher records higher for equal base RRF."""
    retriever = HybridRetriever(store=MagicMock(), embedding_engine=MagicMock(), config=MagicMock())

    now = time.time()
    old_record = MemoryRecord(
        id="old-1",
        content="Old execution",
        category="task_execution",
        created_at=now - 200000,  # > 2 days ago
        score=0.5,
    )
    new_record = MemoryRecord(
        id="new-1",
        content="New execution",
        category="task_execution",
        created_at=now - 60,  # 1 min ago
        score=0.5,
    )

    records = [old_record, new_record]
    retriever._apply_recency_boost(records, "task plan")
    assert new_record.score > old_record.score, "Recent record must receive higher boost"


# ============================================================================
# 3. TaskPlanner Auto-Retrieval of Context Tests
# ============================================================================

@pytest.mark.asyncio
async def test_task_planner_auto_retrieval():
    """Verify TaskPlanner automatically invokes retriever.retrieve_task_context when context is None."""
    mock_gateway = MagicMock()
    json_response = (
        '{"objective": "Refactor database", "steps": [{"id": "step-1", "title": "Check schema", '
        '"tool_call": {"name": "read_file", "arguments": {"path": "schema.sql"}}, '
        '"dependencies": [], "tier": 1}]}'
    )

    async def mock_stream(messages, tools=None):
        yield ChatChunk(text_delta=json_response)

    mock_gateway.stream_chat = mock_stream

    mock_retriever = AsyncMock()
    mock_retriever.retrieve_task_context = AsyncMock(
        return_value="Past Task Execution History:\n- Previous migration ran on schema.sql"
    )

    planner = TaskPlanner(gateway=mock_gateway, retriever=mock_retriever)
    plan = await planner.create_plan("Refactor database")

    mock_retriever.retrieve_task_context.assert_awaited_once_with("Refactor database", limit=3)
    assert plan.objective == "Refactor database"
    assert len(plan.steps) == 1


@pytest.mark.asyncio
async def test_task_planner_graceful_without_retriever():
    """Verify TaskPlanner creates plans cleanly when retriever is None or fails."""
    mock_gateway = MagicMock()
    json_response = (
        '{"objective": "Clean logs", "steps": [{"id": "step-1", "title": "Find logs", '
        '"tool_call": {"name": "read_file", "arguments": {"path": "app.log"}}, '
        '"dependencies": [], "tier": 1}]}'
    )

    async def mock_stream(messages, tools=None):
        yield ChatChunk(text_delta=json_response)

    mock_gateway.stream_chat = mock_stream

    # No retriever
    planner_no_retriever = TaskPlanner(gateway=mock_gateway, retriever=None)
    plan = await planner_no_retriever.create_plan("Clean logs")
    assert plan.objective == "Clean logs"
    assert len(plan.steps) == 1

    # Retriever raises error
    mock_bad_retriever = AsyncMock()
    mock_bad_retriever.retrieve_task_context = AsyncMock(side_effect=RuntimeError("DB locked"))
    planner_error_retriever = TaskPlanner(gateway=mock_gateway, retriever=mock_bad_retriever)
    plan2 = await planner_error_retriever.create_plan("Clean logs")
    assert plan2.objective == "Clean logs"
    assert len(plan2.steps) == 1


# ============================================================================
# 4. End-to-End Voice & Natural Intent Wiring Tests
# ============================================================================

@pytest.mark.asyncio
async def test_app_worker_processes_natural_planning_intent():
    """Verify desktop AgentWorker._process_chat handles natural voice planning input."""
    from caelus.app import AgentWorker
    from PySide6.QtCore import QObject, Signal

    class DummyBridge(QObject):
        status_updated = Signal(str)
        chunk_received = Signal(str)
        stream_finished = Signal()
        task_plan_approval_requested = Signal(object, object)
        task_plan_approved = Signal(str)

    bridge = DummyBridge()

    mock_gateway = MagicMock()
    json_response = (
        '{"objective": "Deploy app", "steps": [{"id": "step-1", "title": "Check config", '
        '"tool_call": {"name": "read_file", "arguments": {"path": "config.yaml"}}, '
        '"dependencies": [], "tier": 1}]}'
    )

    async def mock_stream(messages, tools=None):
        yield ChatChunk(text_delta=json_response)

    mock_gateway.stream_chat = mock_stream

    mock_firewall = MagicMock()
    mock_firewall.approval_manager = MagicMock()
    mock_retriever = AsyncMock()
    mock_retriever.retrieve_task_context = AsyncMock(return_value="")

    worker = AgentWorker(gateway=mock_gateway, bridge=bridge, firewall=mock_firewall, retriever=mock_retriever)
    worker._auto_approve_plan = True

    statuses = []
    bridge.status_updated.connect(lambda s: statuses.append(s))

    with patch("caelus.tasks.executor.TaskExecutor.run_plan") as mock_run_plan:
        async def fake_run_plan(plan, on_event=None):
            plan.approved = True
            if False:
                yield None

        mock_run_plan.side_effect = fake_run_plan

        # Send natural voice text: "Please create a plan to deploy app"
        await worker._process_chat("Please create a plan to deploy app")

        assert any("Planning task..." in s for s in statuses)


@pytest.mark.asyncio
async def test_cli_repl_voice_and_natural_planning_intent():
    """Verify CLI CaelusREPL routes natural voice planning inputs to execute_plan."""
    from caelus.cli import CaelusREPL
    from rich.console import Console
    import io

    mock_gateway = MagicMock()
    mock_gateway.ollama.model = "test-model"
    mock_gateway.openrouter.model = "test-cloud"
    mock_gateway.policy.value = "local_only"

    console = Console(file=io.StringIO())
    repl = CaelusREPL(gateway=mock_gateway, console=console)
    repl._auto_approve_plan = True

    repl.execute_plan = AsyncMock()

    # Simulate voice transcribed output: "Let's make a plan to migrate data"
    mock_voice = AsyncMock()
    mock_voice.listen_and_transcribe = AsyncMock(return_value="Let's make a plan to migrate data")
    repl.voice_pipeline = mock_voice

    await repl.execute_voice_listen()

    repl.execute_plan.assert_awaited_once_with("migrate data")
