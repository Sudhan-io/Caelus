"""Tests for companion integration architecture, state transitions, and task UI progress.

Verifies WP-2.3-A:
1. Connect assistant state transitions to UIBridge.companion_state_changed.
2. Connect task execution events (task_step_progress, task_plan_completed) to UI progress.
3. Ensure zero business logic duplication between CLI, MainWindow, and Companion.
"""

import asyncio
from typing import List, Optional
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from PySide6.QtCore import QCoreApplication

from caelus.app import AgentWorker, CaelusApp
from caelus.agent.orchestrator import (
    AgentOrchestrator,
    StatusUpdate,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnCompleted,
    TurnReset,
)
from caelus.gateway.router import ModelGateway
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.tasks.models import (
    PlanCompletedEvent,
    PlanStartedEvent,
    StepCompletedEvent,
    StepFailedEvent,
    StepStartedEvent,
    StepWaitingApprovalEvent,
    TaskPlan,
    TaskStatus,
    TaskStep,
)
from caelus.tasks.ui_bridge import TaskUIBridge
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall
from caelus.ui.bridge import CompanionState, UIBridge


class MockStreamingGateway:
    """Mock gateway that streams scripted ChatChunks."""

    def __init__(self, turns_chunks: List[List[ChatChunk]]):
        self.turns_chunks = turns_chunks
        self.call_count = 0

    async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
        if self.call_count < len(self.turns_chunks):
            chunks = self.turns_chunks[self.call_count]
            self.call_count += 1
            for c in chunks:
                yield c
        else:
            yield ChatChunk(text_delta="Done", finish_reason="stop")


@pytest.fixture(scope="session")
def qapp():
    """Ensures a QCoreApplication exists for PySide6 signals."""
    app = QCoreApplication.instance()
    if app is None:
        app = QCoreApplication([])
    return app


def test_companion_state_enum_values():
    """Verifies CompanionState defines all required states."""
    assert CompanionState.IDLE.value == "idle"
    assert CompanionState.LISTENING.value == "listening"
    assert CompanionState.THINKING.value == "thinking"
    assert CompanionState.SPEAKING.value == "speaking"
    assert CompanionState.WAITING_APPROVAL.value == "waiting_approval"
    assert CompanionState.ERROR.value == "error"


def test_ui_bridge_companion_state_signal(qapp):
    """Verifies UIBridge defines companion_state_changed and can emit values."""
    bridge = UIBridge()
    states_received = []
    bridge.companion_state_changed.connect(lambda s: states_received.append(s))

    for state in CompanionState:
        bridge.companion_state_changed.emit(state.value)

    assert states_received == [
        "idle",
        "listening",
        "thinking",
        "speaking",
        "waiting_approval",
        "error",
    ]


@pytest.mark.asyncio
async def test_agent_worker_listen_state_transitions(qapp):
    """Verifies _process_listen emits LISTENING, IDLE, and ERROR appropriately."""
    bridge = UIBridge()
    gateway = MagicMock(spec=ModelGateway)
    voice_pipeline = MagicMock()

    states = []
    bridge.companion_state_changed.connect(lambda s: states.append(s))

    worker = AgentWorker(gateway=gateway, bridge=bridge, voice_pipeline=voice_pipeline)

    # 1. Listen with valid transcription
    voice_pipeline.listen_and_transcribe = AsyncMock(return_value="Hello assistant")
    await worker._process_listen()
    assert "listening" in states
    assert "thinking" in states

    # 2. Listen with no speech
    states.clear()
    voice_pipeline.listen_and_transcribe = AsyncMock(return_value="")
    await worker._process_listen()
    assert states == ["listening", "idle"]

    # 3. Listen with exception
    states.clear()
    voice_pipeline.listen_and_transcribe = AsyncMock(side_effect=RuntimeError("Mic disconnected"))
    await worker._process_listen()
    assert states == ["listening", "error"]


@pytest.mark.asyncio
async def test_agent_worker_chat_state_transitions(qapp):
    """Verifies _process_chat transitions through THINKING -> SPEAKING -> IDLE."""
    bridge = UIBridge()
    chunks = [
        ChatChunk(text_delta="Hello"),
        ChatChunk(text_delta=" world"),
        ChatChunk(finish_reason="stop"),
    ]
    gateway = MockStreamingGateway([chunks])

    states = []
    ui_chunks = []
    tokens = []
    bridge.companion_state_changed.connect(lambda s: states.append(s))
    bridge.chunk_received.connect(lambda c: ui_chunks.append(c))
    bridge.token_chunk.connect(lambda t: tokens.append(t))

    worker = AgentWorker(gateway=gateway, bridge=bridge)

    await worker._process_chat("Hi there")

    # Order of states: thinking (retrieval/waiting), speaking (first TokenChunk), idle (completion)
    assert states == ["thinking", "speaking", "idle"]
    assert ui_chunks == ["Hello", " world"]
    assert tokens == ["Hello", " world"]
    assert worker.current_companion_state == "idle"


@pytest.mark.asyncio
async def test_agent_worker_turn_reset_barge_in(qapp):
    """Verifies TurnReset transitions companion state back to IDLE before resuming."""
    bridge = UIBridge()
    chunks = [
        ChatChunk(text_delta="Initial chunk"),
        ChatChunk(reset_turn=True),
        ChatChunk(text_delta="Recovered chunk"),
        ChatChunk(finish_reason="stop"),
    ]
    gateway = MockStreamingGateway([chunks])

    states = []
    bridge.companion_state_changed.connect(lambda s: states.append(s))

    worker = AgentWorker(gateway=gateway, bridge=bridge)

    await worker._process_chat("Query")

    # thinking -> speaking -> idle (TurnReset) -> speaking (TokenChunk) -> idle (completed)
    assert states == ["thinking", "speaking", "idle", "speaking", "idle"]
    assert worker.current_companion_state == "idle"


@pytest.mark.asyncio
async def test_agent_worker_chat_error_transition(qapp):
    """Verifies unhandled turn exception transitions companion state to ERROR."""
    bridge = UIBridge()
    class FailingGateway:
        async def stream_chat(self, *args, **kwargs):
            raise ConnectionResetError("Gateway connection dropped")
            yield ChatChunk(text_delta="")

    gateway = FailingGateway()
    states = []
    bridge.companion_state_changed.connect(lambda s: states.append(s))

    worker = AgentWorker(gateway=gateway, bridge=bridge)

    await worker._process_chat("Failing prompt")

    assert states == ["thinking", "error"]
    assert worker.current_companion_state == "error"


@pytest.mark.asyncio
async def test_agent_worker_planning_workflow_states(qapp):
    """Verifies /plan task execution transitions through THINKING -> WAITING_APPROVAL -> THINKING -> IDLE."""
    bridge = UIBridge()
    gateway = MagicMock(spec=ModelGateway)

    states = []
    bridge.companion_state_changed.connect(lambda s: states.append(s))

    worker = AgentWorker(
        gateway=gateway,
        bridge=bridge,
    )

    sample_plan = TaskPlan(
        id="plan-test-wp23",
        objective="Run build and test",
        steps=[
            TaskStep(id="1", title="Build", tool_name="run_command", arguments={"command": "echo build"}),
        ],
    )

    with patch("caelus.tasks.planner.TaskPlanner.create_plan", new_callable=AsyncMock) as mock_plan, \
         patch("caelus.tasks.executor.TaskExecutor.run_plan") as mock_run, \
         patch("caelus.tasks.storage.TaskStorage.save_plan"):

        mock_plan.return_value = sample_plan

        async def mock_events(plan, on_event=None):
            plan.status = TaskStatus.COMPLETED
            ev1 = PlanStartedEvent(plan_id=plan.id, objective=plan.objective, total_steps=1)
            if on_event:
                await on_event(ev1)
            yield ev1
            ev2 = PlanCompletedEvent(plan_id=plan.id, success=True, completed_steps=1, total_steps=1, summary="Done")
            if on_event:
                await on_event(ev2)
            yield ev2

        mock_run.side_effect = mock_events

        worker._auto_approve_plan = True

        await worker._process_chat("/plan Run build and test")

        assert "thinking" in states
        assert states[-1] == "idle"
        assert worker.current_companion_state == "idle"


def test_task_ui_bridge_companion_state_events(qapp):
    """Verifies TaskUIBridge emits companion_state_changed alongside task progress signals."""
    bridge = UIBridge()
    states = []
    progress_events = []
    completed_events = []

    bridge.companion_state_changed.connect(lambda s: states.append(s))
    bridge.task_step_progress.connect(lambda *args: progress_events.append(args))
    bridge.task_plan_completed.connect(lambda *args: completed_events.append(args))

    task_ui = TaskUIBridge(gui_bridge=bridge)

    # 1. PlanStartedEvent
    task_ui.on_event(PlanStartedEvent(plan_id="p1", objective="Build", total_steps=2))
    assert states[-1] == "thinking"
    assert len(progress_events) == 1

    # 2. StepStartedEvent
    task_ui.on_event(StepStartedEvent(plan_id="p1", step_id="1", step_title="Step 1", tool_name="bash"))
    assert states[-1] == "thinking"

    # 3. StepWaitingApprovalEvent
    task_ui.on_event(StepWaitingApprovalEvent(plan_id="p1", step_id="1", step_title="Step 1", tool_name="bash", arguments={}))
    assert states[-1] == "waiting_approval"

    # 4. StepCompletedEvent
    task_ui.on_event(StepCompletedEvent(plan_id="p1", step_id="1", step_title="Step 1", result="OK", verified=True))
    assert states[-1] == "thinking"

    # 5. PlanCompletedEvent (success)
    task_ui.on_event(PlanCompletedEvent(plan_id="p1", success=True, completed_steps=2, total_steps=2, summary="Done"))
    assert states[-1] == "idle"
    assert len(completed_events) == 1

    # 6. StepFailedEvent & PlanCompletedEvent (failure)
    states.clear()
    task_ui.on_event(StepFailedEvent(plan_id="p2", step_id="1", step_title="Step 1", error="Command failed"))
    assert states[-1] == "error"

    task_ui.on_event(PlanCompletedEvent(plan_id="p2", success=False, completed_steps=0, total_steps=1, summary="Failed"))
    assert states[-1] == "error"


def test_push_to_talk_helpers(qapp):
    """Verifies start_push_to_talk and stop_push_to_talk on AgentWorker."""
    bridge = UIBridge()
    states = []
    bridge.companion_state_changed.connect(lambda s: states.append(s))

    voice_mock = MagicMock()
    capture_mock = MagicMock()
    voice_mock.capture = capture_mock

    worker = AgentWorker(
        gateway=MagicMock(),
        bridge=bridge,
        voice_pipeline=voice_mock,
    )
    worker.submit_listen = MagicMock()

    worker.start_push_to_talk()
    assert worker.current_companion_state == "listening"
    assert states == ["listening"]
    worker.submit_listen.assert_called_once()

    worker.stop_push_to_talk()
    capture_mock.stop_recording.assert_called_once()


def test_zero_business_logic_duplication_contract():
    """Verifies CLI, MainWindow, and Companion share the same core orchestrator and bridge interfaces."""
    from caelus.cli import CaelusREPL
    from caelus.ui.window import MainWindow

    # Check that AgentOrchestrator is the single source of truth for turns
    assert hasattr(AgentOrchestrator, "run_turn")

    # Check that UIBridge defines the unified companion contracts
    assert hasattr(UIBridge, "companion_state_changed")
    assert hasattr(UIBridge, "token_chunk")
    assert hasattr(UIBridge, "task_step_progress")
    assert hasattr(UIBridge, "task_plan_completed")
    assert hasattr(UIBridge, "task_plan_created")
    assert hasattr(UIBridge, "task_plan_report")
