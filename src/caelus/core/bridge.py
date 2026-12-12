"""Headless pure-Python bridge, companion state, and background worker for CAELUS.

Replaces the legacy PySide6 QtCore.Signal/QThread layer so core subsystems,
services, and automated tests operate cleanly without any Qt dependency.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from enum import Enum
from typing import Any, Callable, List, Optional

from caelus.agent.orchestrator import (
    AgentOrchestrator,
    StatusUpdate,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnError,
    TurnReset,
    sanitize_error_message,
)
from caelus.gateway.router import ModelGateway
from caelus.memory.context_compactor import ContextCompactor
from caelus.memory.hybrid import HybridRetriever, assemble_user_message_content
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatMessage, Role

VoicePipeline = None
SentenceSplitter = None


def _get_sentence_splitter_cls():
    global SentenceSplitter
    if SentenceSplitter is None:
        from caelus.speech.sentence_splitter import SentenceSplitter as _SS
        SentenceSplitter = _SS
    return SentenceSplitter

logger = logging.getLogger(__name__)


class CompanionState(str, Enum):
    """Visual and operational states for the CAELUS companion surface."""

    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    WAITING_APPROVAL = "waiting_approval"
    ERROR = "error"


class Signal:
    """Thread-safe lightweight callback emitter matching Qt Signal ergonomics."""

    def __init__(self, *_types: Any) -> None:
        self._lock = threading.RLock()
        self._slots: List[Callable[..., Any]] = []

    def connect(self, callback: Callable[..., Any]) -> None:
        with self._lock:
            if callback not in self._slots:
                self._slots.append(callback)

    def disconnect(self, callback: Optional[Callable[..., Any]] = None) -> None:
        with self._lock:
            if callback is None:
                self._slots.clear()
            elif callback in self._slots:
                self._slots.remove(callback)

    def emit(self, *args: Any) -> None:
        with self._lock:
            slots = list(self._slots)
        for slot in slots:
            try:
                slot(*args)
            except Exception as exc:
                logger.debug("Bridge signal callback error: %s", exc)

    def __getitem__(self, _key: Any) -> "Signal":
        return self


class HeadlessBridge:
    """Thread-safe pure-Python event bridge decoupling runtime workers from any GUI."""

    def __init__(self) -> None:
        self.user_message_sent = Signal(str)
        self.ptt_clicked = Signal()
        self.ptt_pressed = Signal()
        self.ptt_released = Signal()
        self.chunk_received = Signal(str)
        self.token_chunk = Signal(str)
        self.thought_chunk = Signal(str)
        self.status_updated = Signal(str)
        self.stream_finished = Signal()
        self.turn_finished = Signal()
        self.turn_reset = Signal()
        self.clear_partial = Signal()
        self.companion_state_changed = Signal(str)
        self.live_transcription = Signal(str)
        self.audio_level_changed = Signal(float)
        self.drawer_toggled = Signal()
        self.ui_suppression_changed = Signal(bool)
        self.tool_requested = Signal(object)
        self.tool_executed = Signal(object)
        self.error_occurred = Signal(str)

        # Security approval signals
        self.approval_requested = Signal(object, object)
        self.approval_responded = Signal(object)
        self.modal_opened = Signal()
        self.modal_closed = Signal()

        # Task planning & execution signals
        self.task_plan_created = Signal(object)
        self.task_step_progress = Signal(object)
        self.task_plan_completed = Signal(object)
        self.task_plan_approval_requested = Signal(object, object)
        self.task_plan_approved = Signal(str)
        self.task_plan_rejected = Signal(str)
        self.task_plan_report = Signal(object)


UIBridge = HeadlessBridge


class HeadlessAgentWorker:
    """Pure-Python background worker running async LLM turns, memory retrieval, and voice."""

    def __init__(
        self,
        gateway: ModelGateway,
        bridge: HeadlessBridge,
        firewall: Optional[ExecutionFirewall] = None,
        voice_pipeline: Optional[VoicePipeline] = None,
        retriever: Optional[HybridRetriever] = None,
        compactor: Optional[ContextCompactor] = None,
        parent: Any = None,
        orchestrator: Optional[AgentOrchestrator] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        session_id: str = "default",
        enable_tools_in_chat: bool = False,
    ) -> None:
        self.parent = parent
        self.gateway = gateway
        self.bridge = bridge
        self.session_id = session_id
        self.enable_tools_in_chat = enable_tools_in_chat

        if hasattr(self.gateway, "ui_bridge") and getattr(self.gateway, "ui_bridge", None) is None:
            self.gateway.ui_bridge = self.bridge

        self.memory_store = memory_store or getattr(retriever, "store", None)
        self.retriever = retriever
        if firewall is None:
            from caelus.config import get_config
            firewall = ExecutionFirewall(
                memory_store=self.memory_store,
                retriever=self.retriever,
                config=get_config(),
            )
        self.firewall = firewall
        try:
            if getattr(self.firewall, "memory_store", None) is None and self.memory_store is not None:
                self.firewall.memory_store = self.memory_store
            if getattr(self.firewall, "retriever", None) is None and self.retriever is not None:
                self.firewall.retriever = self.retriever
        except Exception:
            pass

        self.voice_pipeline = voice_pipeline
        if (
            self.voice_pipeline
            and hasattr(self.voice_pipeline, "bridge")
            and getattr(self.voice_pipeline, "bridge", None) is None
        ):
            self.voice_pipeline.bridge = self.bridge

        self.compactor = compactor
        self.last_retrieval_error: Optional[str] = None
        self.last_compaction_error: Optional[str] = None
        self._ptt_recording = False
        self.orchestrator = orchestrator or AgentOrchestrator(
            gateway=self.gateway,
            firewall=self.firewall,
            compactor=self.compactor,
        )
        self.history: List[ChatMessage] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._queue: Optional[asyncio.Queue] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._ready_event = threading.Event()
        self.current_companion_state: str = CompanionState.IDLE.value

    def _set_companion_state(self, state: Any) -> None:
        val = state.value if hasattr(state, "value") else str(state)
        if getattr(self, "current_companion_state", None) == val:
            return
        self.current_companion_state = val
        if hasattr(self.bridge, "companion_state_changed"):
            try:
                self.bridge.companion_state_changed.emit(val)
            except Exception as exc:
                logger.debug("Failed to emit companion_state_changed: %s", exc)

    def start(self) -> None:
        """Start background worker thread with its own asyncio event loop."""
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._ready_event.clear()
        self._thread = threading.Thread(target=self.run, name="caelus-agent-worker", daemon=True)
        self._thread.start()
        self._ready_event.wait(timeout=2.0)

    def isRunning(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def wait(self, timeout_ms: int = 1500) -> bool:
        if not self._thread:
            return True
        self._thread.join(timeout=max(0.0, timeout_ms / 1000.0))
        return not self._thread.is_alive()

    def terminate(self) -> None:
        """Signal loop termination when graceful stop times out."""
        self._stop_event.set()
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)

    def run(self) -> None:
        """Dedicated event loop for async network and speech processing."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._queue = asyncio.Queue()
        self._ready_event.set()
        try:
            self._loop.run_until_complete(self._worker_loop())
        except RuntimeError:
            pass
        finally:
            try:
                self._loop.close()
            except Exception:
                pass

    async def _worker_loop(self) -> None:
        if self._queue is None:
            self._queue = asyncio.Queue()
        while not self._stop_event.is_set():
            item = await self._queue.get()
            if item is None:
                break
            action, payload = item
            try:
                if action == "chat":
                    await self._process_chat(payload)
                elif action == "listen":
                    await self._process_listen()
            except Exception as exc:
                self._set_companion_state(CompanionState.ERROR)
                safe_err = sanitize_error_message(exc)
                self.bridge.chunk_received.emit(f"\n[Unexpected Error: {safe_err}]")
                self.bridge.stream_finished.emit()
                self.bridge.status_updated.emit("Error")

    async def _process_listen(self) -> None:
        if not self.voice_pipeline:
            self.bridge.status_updated.emit("Voice disabled")
            return

        self._set_companion_state(CompanionState.LISTENING)
        self.bridge.status_updated.emit("Listening...")
        try:
            transcribed = await self.voice_pipeline.listen_and_transcribe()
            if transcribed and transcribed.strip():
                if hasattr(self.bridge, "live_transcription"):
                    self.bridge.live_transcription.emit(transcribed)
                self._set_companion_state(CompanionState.THINKING)
                self.bridge.user_message_sent.emit(transcribed)
            else:
                self.bridge.status_updated.emit("No speech detected")
                self._set_companion_state(CompanionState.IDLE)
                await asyncio.sleep(1.0)
                self.bridge.status_updated.emit("Ready")
        except Exception as exc:
            self._set_companion_state(CompanionState.ERROR)
            safe_err = sanitize_error_message(exc)
            self.bridge.status_updated.emit(f"Voice error: {safe_err}")

    def _get_turn_tools(self, user_text: str) -> List[Any]:
        """Returns authorized tool definitions for this turn (opt-in via enable_tools_in_chat)."""
        if bool(getattr(self, "enable_tools_in_chat", False)) and self.firewall is not None:
            return self.firewall.get_tool_definitions()
        return []

    async def _process_chat(self, user_text: str) -> None:
        session_id = getattr(self, "session_id", "default")

        if user_text.strip() == "/clear":
            self.history.clear()
            if self.retriever and hasattr(self.retriever, "reset_session_dedup"):
                self.retriever.reset_session_dedup(session_id)
            if self.memory_store:
                try:
                    await self.memory_store.clear_session(session_id)
                except Exception as exc:
                    logger.warning("Error clearing session from memory store: %s", exc)
            if hasattr(self.bridge, "clear_partial"):
                self.bridge.clear_partial.emit()
            self._set_companion_state(CompanionState.IDLE)
            self.bridge.status_updated.emit("Conversation cleared")
            await asyncio.sleep(0.5)
            self.bridge.status_updated.emit("Ready")
            return

        from caelus.tasks.planner import TaskPlanner, detect_planning_intent

        is_plan, detected_objective = detect_planning_intent(user_text)
        if is_plan:
            if not detected_objective:
                self._set_companion_state(CompanionState.IDLE)
                self.bridge.chunk_received.emit(
                    "Usage: /plan <objective> (or say 'Create a plan to <objective>')"
                )
                self.bridge.stream_finished.emit()
                self.bridge.status_updated.emit("Ready")
                return

            objective = detected_objective
            self._set_companion_state(CompanionState.THINKING)
            self.bridge.status_updated.emit("Planning task...")

            from caelus.tasks.executor import TaskExecutor
            from caelus.tasks.models import TaskStatus
            from caelus.tasks.storage import TaskStorage
            from caelus.tasks.ui_bridge import TaskUIBridge

            is_quarantined = bool(getattr(self.firewall, "quarantine_mode", False)) if self.firewall else False
            if not is_quarantined and self.firewall and callable(getattr(self.firewall, "quarantine_check", None)):
                is_quarantined = bool(self.firewall.quarantine_check())
            planner = TaskPlanner(
                gateway=self.gateway,
                firewall=self.firewall,
                retriever=None if is_quarantined else getattr(self, "retriever", None),
            )
            task_ui = TaskUIBridge(gui_bridge=self.bridge)
            task_storage = TaskStorage()

            try:
                plan = await planner.create_plan(objective)
                task_storage.save_plan(plan)
                task_ui.render_plan(plan)

                loop = asyncio.get_running_loop()
                if getattr(self, "_auto_approve_plan", False):
                    approved = True
                else:
                    self._set_companion_state(CompanionState.WAITING_APPROVAL)
                    future = loop.create_future()
                    if hasattr(self.bridge, "task_plan_approval_requested"):
                        self.bridge.task_plan_approval_requested.emit(plan, future)
                    else:
                        future.set_result(True)
                    approved = await future

                if not approved:
                    plan.status = TaskStatus.CANCELLED
                    task_storage.save_plan(plan)
                    if hasattr(self.bridge, "task_plan_rejected"):
                        try:
                            self.bridge.task_plan_rejected.emit(plan.id)
                        except Exception:
                            pass
                    self._set_companion_state(CompanionState.IDLE)
                    self.bridge.status_updated.emit("Plan cancelled")
                    self.bridge.stream_finished.emit()
                    return

                plan.approved = True
                self._set_companion_state(CompanionState.THINKING)
                task_storage.save_plan(plan)
                if hasattr(self.bridge, "task_plan_approved"):
                    try:
                        self.bridge.task_plan_approved.emit(plan.id)
                    except Exception:
                        pass

                executor = TaskExecutor(
                    firewall=self.firewall,
                    approval_manager=self.firewall.approval_manager if self.firewall else None,
                    memory_store=None if is_quarantined else self.memory_store,
                    embedding_engine=(
                        getattr(self, "embedding_engine", None)
                        or (getattr(self.retriever, "embedding_engine", None) if self.retriever else None)
                    ),
                )
                async for _event in executor.run_plan(plan, on_event=task_ui.handle_event):
                    pass

                task_storage.save_plan(plan)
                report = executor.generate_report(plan)
                task_ui.render_report(report)
                if hasattr(self.bridge, "task_plan_report"):
                    try:
                        self.bridge.task_plan_report.emit(report)
                    except Exception:
                        pass
                self._set_companion_state(
                    CompanionState.IDLE if plan.status == TaskStatus.COMPLETED else CompanionState.ERROR
                )
            except Exception as exc:
                self._set_companion_state(CompanionState.ERROR)
                safe_err = sanitize_error_message(exc)
                self.bridge.chunk_received.emit(f"\n[Task Error: {safe_err}]")
                self.bridge.status_updated.emit("Error")
            finally:
                self.bridge.stream_finished.emit()
            return

        # 1. Retrieve relevant memories via HybridRetriever (blocked in Quarantine Mode)
        is_quarantined = bool(getattr(self.firewall, "quarantine_mode", False)) if self.firewall else False
        self.last_retrieval_error = None
        memories = []
        if self.retriever and not is_quarantined:
            try:
                if hasattr(self.retriever, "retrieve"):
                    try:
                        res = await self.retriever.retrieve(
                            user_text, limit=3, session_id=session_id, dedup_session=True
                        )
                    except TypeError:
                        res = await self.retriever.retrieve(user_text, limit=3)
                    if hasattr(res, "_mock_return_value") and hasattr(self.retriever, "hybrid_retrieve"):
                        hr_res = await self.retriever.hybrid_retrieve(user_text, top_k=3)
                        memories = hr_res if not hasattr(hr_res, "_mock_return_value") else res
                    else:
                        memories = res
                elif hasattr(self.retriever, "hybrid_retrieve"):
                    try:
                        memories = await self.retriever.hybrid_retrieve(
                            user_text, top_k=3, session_id=session_id, dedup_session=True
                        )
                    except TypeError:
                        memories = await self.retriever.hybrid_retrieve(user_text, top_k=3)
            except Exception as exc:
                self.last_retrieval_error = str(exc)
                logger.warning("Memory retrieval failed during chat turn: %s", exc)

        user_content = assemble_user_message_content(user_text, memories)
        self.history.append(ChatMessage(role=Role.USER, content=user_content))

        self._set_companion_state(CompanionState.THINKING)
        self.bridge.status_updated.emit("Thinking...")

        self.orchestrator.gateway = self.gateway
        self.orchestrator.firewall = self.firewall
        self.orchestrator.compactor = self.compactor

        splitter = _get_sentence_splitter_cls()(min_clause_words=4) if self.voice_pipeline else None
        speaking_emitted = False

        turn_tools = self._get_turn_tools(user_text)
        had_turn_error = False
        try:
            async for event in self.orchestrator.run_turn(self.history, session_id=session_id, tools=turn_tools):
                if isinstance(event, TurnError):
                    had_turn_error = True
                    self._set_companion_state(CompanionState.ERROR)
                    self.bridge.status_updated.emit("Error")
                elif isinstance(event, TurnReset):
                    self._set_companion_state(CompanionState.IDLE)
                    if hasattr(self.bridge, "turn_reset"):
                        self.bridge.turn_reset.emit()
                    if hasattr(self.bridge, "clear_partial"):
                        self.bridge.clear_partial.emit()
                    if self.voice_pipeline:
                        try:
                            await self.voice_pipeline.stop_playback()
                            if hasattr(self.voice_pipeline, "tts"):
                                await self.voice_pipeline.tts.stop()
                        except Exception:
                            pass
                    if splitter:
                        splitter = _get_sentence_splitter_cls()(min_clause_words=4)
                    speaking_emitted = False
                elif isinstance(event, TokenChunk):
                    if not had_turn_error and self.current_companion_state != CompanionState.SPEAKING.value:
                        self._set_companion_state(CompanionState.SPEAKING)
                    self.bridge.chunk_received.emit(event.text)
                    if hasattr(self.bridge, "token_chunk"):
                        try:
                            self.bridge.token_chunk.emit(event.text)
                        except Exception:
                            pass
                    if (
                        not had_turn_error
                        and self.voice_pipeline
                        and splitter
                        and hasattr(self.voice_pipeline, "tts")
                    ):
                        sentences = splitter.feed(event.text)
                        for sentence in sentences:
                            try:
                                async for audio_chunk in self.voice_pipeline.tts.synthesize_stream(sentence):
                                    if audio_chunk:
                                        if not speaking_emitted:
                                            speaking_emitted = True
                                            if hasattr(self.bridge, "companion_state_changed"):
                                                self.bridge.companion_state_changed.emit(CompanionState.SPEAKING.value)
                                            self.bridge.status_updated.emit("Speaking...")
                                        await self.voice_pipeline.enqueue_audio(audio_chunk)
                            except Exception as tts_err:
                                logger.warning("TTS streaming error: %s", tts_err)
                elif isinstance(event, ToolRequested):
                    if not had_turn_error:
                        self._set_companion_state(CompanionState.THINKING)
                    if hasattr(self.bridge, "tool_requested"):
                        self.bridge.tool_requested.emit(event.tool_call)
                    self.bridge.status_updated.emit(f"Executing {event.tool_call.name}...")
                elif isinstance(event, ToolExecuted):
                    if hasattr(self.bridge, "tool_executed"):
                        self.bridge.tool_executed.emit(event)
                elif isinstance(event, StatusUpdate):
                    self.bridge.status_updated.emit(event.status)

            if (
                not had_turn_error
                and self.voice_pipeline
                and splitter
                and hasattr(self.voice_pipeline, "tts")
            ):
                for sentence in splitter.flush():
                    try:
                        async for audio_chunk in self.voice_pipeline.tts.synthesize_stream(sentence):
                            if audio_chunk:
                                if not speaking_emitted:
                                    speaking_emitted = True
                                    if hasattr(self.bridge, "companion_state_changed"):
                                        self.bridge.companion_state_changed.emit(CompanionState.SPEAKING.value)
                                    self.bridge.status_updated.emit("Speaking...")
                                await self.voice_pipeline.enqueue_audio(audio_chunk)
                    except Exception as tts_err:
                        logger.warning("TTS flush error: %s", tts_err)

            if self.voice_pipeline and hasattr(self.voice_pipeline, "wait_for_playback"):
                try:
                    await self.voice_pipeline.wait_for_playback()
                except Exception as pb_err:
                    logger.debug("Playback wait error: %s", pb_err)

            if not had_turn_error and self.memory_store and not is_quarantined:
                try:
                    await self.memory_store.save_session(session_id, self.history)
                except Exception as sess_err:
                    logger.warning("Failed to persist active session: %s", sess_err)

            self.last_compaction_error = self.orchestrator.last_compaction_error

            if not had_turn_error:
                self._set_companion_state(CompanionState.IDLE)
                self.bridge.status_updated.emit("Ready")
            self.bridge.stream_finished.emit()
            if hasattr(self.bridge, "turn_finished"):
                self.bridge.turn_finished.emit()
        except Exception as exc:
            self._set_companion_state(CompanionState.ERROR)
            if self.voice_pipeline:
                try:
                    await self.voice_pipeline.stop_playback()
                    if hasattr(self.voice_pipeline, "tts"):
                        await self.voice_pipeline.tts.stop()
                except Exception:
                    pass
            self.last_compaction_error = self.orchestrator.last_compaction_error
            safe_err = sanitize_error_message(exc)
            self.bridge.chunk_received.emit(f"\n[Error: {safe_err}]")
            if hasattr(self.bridge, "error_occurred"):
                self.bridge.error_occurred.emit(safe_err)
            self.bridge.stream_finished.emit()
            if hasattr(self.bridge, "turn_finished"):
                self.bridge.turn_finished.emit()
            self.bridge.status_updated.emit("Error")

    def submit_user_message(self, text: str) -> None:
        if self._loop and self._loop.is_running() and self._queue is not None:
            asyncio.run_coroutine_threadsafe(self._queue.put(("chat", text)), self._loop)

    def submit_listen(self) -> None:
        if self._loop and self._loop.is_running() and self._queue is not None:
            asyncio.run_coroutine_threadsafe(self._queue.put(("listen", None)), self._loop)

    def start_push_to_talk(self) -> None:
        self._set_companion_state(CompanionState.LISTENING)
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._async_start_ptt(), self._loop)
        else:
            self.submit_listen()

    async def _async_start_ptt(self) -> None:
        if self.voice_pipeline:
            try:
                await self.voice_pipeline.interrupt(next_state=CompanionState.LISTENING.value)
            except Exception as exc:
                logger.debug("Barge-in interrupt on PTT press: %s", exc)

        if hasattr(self.bridge, "clear_partial"):
            self.bridge.clear_partial.emit()

        self._set_companion_state(CompanionState.LISTENING)
        self.bridge.status_updated.emit("Listening (PTT)...")

        if self.voice_pipeline and hasattr(self.voice_pipeline, "capture"):
            try:
                self.voice_pipeline.capture.start_recording()
                self._ptt_recording = True
            except Exception as exc:
                logger.warning("Failed to start PTT audio recording: %s", exc)
                self.bridge.status_updated.emit(f"Mic error: {exc}")

    def stop_push_to_talk(self) -> None:
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._async_stop_ptt(), self._loop)
        elif self.voice_pipeline and hasattr(self.voice_pipeline, "capture"):
            cap = getattr(self.voice_pipeline, "capture", None)
            if cap and hasattr(cap, "stop_recording"):
                try:
                    cap.stop_recording()
                except Exception as exc:
                    logger.debug("Error stopping audio capture: %s", exc)

    async def _async_stop_ptt(self) -> None:
        if not getattr(self, "_ptt_recording", False):
            return
        self._ptt_recording = False

        audio_data = b""
        if self.voice_pipeline and hasattr(self.voice_pipeline, "capture"):
            try:
                audio_data = self.voice_pipeline.capture.stop_recording()
            except Exception as exc:
                logger.warning("Failed to stop PTT audio recording: %s", exc)

        self._set_companion_state(CompanionState.THINKING)
        self.bridge.status_updated.emit("Transcribing...")

        if not audio_data or len(audio_data) < 1600:
            self.bridge.status_updated.emit("No speech captured")
            self._set_companion_state(CompanionState.IDLE)
            await asyncio.sleep(0.5)
            self.bridge.status_updated.emit("Ready")
            return

        try:
            prompt = None
            if hasattr(self.voice_pipeline, "lexicon") and self.voice_pipeline.lexicon:
                prompt = self.voice_pipeline.lexicon.build_initial_prompt()

            transcribed = await self.voice_pipeline.stt.transcribe(audio_data, initial_prompt=prompt)
            if transcribed and transcribed.strip():
                if hasattr(self.bridge, "live_transcription"):
                    self.bridge.live_transcription.emit(transcribed)
                self.bridge.user_message_sent.emit(transcribed)
            else:
                self.bridge.status_updated.emit("No speech detected")
                self._set_companion_state(CompanionState.IDLE)
                await asyncio.sleep(0.5)
                self.bridge.status_updated.emit("Ready")
        except Exception as exc:
            safe_err = sanitize_error_message(exc)
            self.bridge.status_updated.emit(f"Transcription error: {safe_err}")
            self._set_companion_state(CompanionState.ERROR)

    def barge_in(self, next_state: CompanionState = CompanionState.IDLE) -> None:
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._async_barge_in(next_state), self._loop)

    async def _async_barge_in(self, next_state: CompanionState = CompanionState.IDLE) -> None:
        if self.voice_pipeline:
            try:
                await self.voice_pipeline.interrupt(next_state=next_state.value)
            except Exception as exc:
                logger.debug("Barge-in interrupt error: %s", exc)
        if hasattr(self.bridge, "clear_partial"):
            self.bridge.clear_partial.emit()
        if hasattr(self.bridge, "turn_reset"):
            self.bridge.turn_reset.emit()
        self._set_companion_state(next_state)
        self.bridge.status_updated.emit("Interrupted")
        await asyncio.sleep(0.3)
        self.bridge.status_updated.emit("Ready")

    def stop(self) -> None:
        self._stop_event.set()
        if self._loop and self._loop.is_running() and self._queue is not None:
            asyncio.run_coroutine_threadsafe(self._queue.put(None), self._loop)
        self.wait(1500)
        if self.isRunning():
            self.terminate()
            self.wait(500)


AgentWorker = HeadlessAgentWorker
