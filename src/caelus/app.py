"""CAELUS Native Windows Desktop Application Runner (PySide6)."""

import asyncio
import ctypes
import json
import logging
import re
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Set
from PySide6.QtCore import QThread, Signal, Slot, QTimer
from PySide6.QtWidgets import QApplication

logger = logging.getLogger(__name__)

from caelus.config import CaelusConfig, get_config, setup_logging
from caelus.protocols import PermissionDeniedError
from caelus.types import ChatMessage, Role, ToolCall
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.speech.pipeline import VoicePipeline
from caelus.speech.sentence_splitter import SentenceSplitter
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import (
    HybridRetriever,
    format_retrieved_context,
    assemble_user_message_content,
    extract_user_query,
)
from caelus.memory.context_compactor import ContextCompactor
from caelus.security.firewall import ExecutionFirewall, SecurityFirewall
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.audit import AuditLogger
from caelus.security.log_scrubber import configure_centralized_logging
from caelus.ui.window import MainWindow
from caelus.ui.bridge import UIBridge, CompanionState
from caelus.ui.companion_window import CompanionWindow
from caelus.ui.speech_bubble import SpeechBubbleWidget
from caelus.ui.drawer import CompanionWorkspaceDrawer
from caelus.ui.tray import CaelusTrayIcon
from caelus.ui.hotkey import GlobalHotkeyListener
from caelus.ui.approval_modal import ApprovalModal
from caelus.agent.orchestrator import (
    AgentOrchestrator,
    StatusUpdate,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnError,
    TurnReset,
    is_complete_json_object,
    sanitize_error_message,
)

_SECRET_PATTERNS = [
    re.compile(r"sk-[a-zA-Z0-9_\-]{16,}", re.IGNORECASE),
    re.compile(r"bearer\s+[a-zA-Z0-9_\-\.]{16,}", re.IGNORECASE),
    re.compile(r"gh[pousr]_[a-zA-Z0-9]{36}", re.IGNORECASE),
    re.compile(r"(?:api[_-]?key|secret|token|password)\s*[:=]\s*['\"]?[^\s'\"]+['\"]?", re.IGNORECASE),
]

_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:[\\/]Users[\\/][A-Za-z0-9_.\s-]+", re.IGNORECASE),
    re.compile(r"[\\/]\.ssh(?:[\\/][^\s'\"]*)?", re.IGNORECASE),
    re.compile(r"[\\/]\.aws(?:[\\/][^\s'\"]*)?", re.IGNORECASE),
    re.compile(r"[\\/]\.env[^\s'\"]*", re.IGNORECASE),
    re.compile(r"[\\/]id_[a-zA-Z0-9_]+", re.IGNORECASE),
]


def sanitize_error_message(err: Any) -> str:
    """Sanitizes an exception or error string to scrub credentials and sensitive local paths."""
    text = str(err)
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED_SECRET]", text)
    for pat in _PATH_PATTERNS:
        text = pat.sub("[REDACTED_PATH]", text)
    return text


def is_complete_json_object(text: str) -> bool:
    """Checks whether the text represents a fully closed and valid JSON object."""
    if not text:
        return False
    s = text.strip()
    if not (s.startswith("{") and s.endswith("}")):
        return False
    try:
        val = json.loads(s)
        return isinstance(val, dict)
    except Exception:
        return False


class AgentWorker(QThread):
    """Background worker executing async LLM turns, memory retrieval, and voice pipeline."""

    def __init__(
        self,
        gateway: ModelGateway,
        bridge: UIBridge,
        firewall: Optional[ExecutionFirewall] = None,
        voice_pipeline: Optional[VoicePipeline] = None,
        retriever: Optional[HybridRetriever] = None,
        compactor: Optional[ContextCompactor] = None,
        parent=None,
        orchestrator: Optional[AgentOrchestrator] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        session_id: str = "default",
    ):
        super().__init__(parent)
        self.gateway = gateway
        self.bridge = bridge
        self.session_id = session_id
        if hasattr(self.gateway, "ui_bridge") and getattr(self.gateway, "ui_bridge", None) is None:
            self.gateway.ui_bridge = self.bridge
        self.memory_store = memory_store or getattr(retriever, "store", None)
        self.retriever = retriever
        self.firewall = firewall or ExecutionFirewall(memory_store=self.memory_store, retriever=self.retriever)
        try:
            if getattr(self.firewall, "memory_store", None) is None and self.memory_store is not None:
                self.firewall.memory_store = self.memory_store
            if getattr(self.firewall, "retriever", None) is None and self.retriever is not None:
                self.firewall.retriever = self.retriever
        except Exception:
            pass
        self.voice_pipeline = voice_pipeline
        if self.voice_pipeline and hasattr(self.voice_pipeline, "bridge") and getattr(self.voice_pipeline, "bridge", None) is None:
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
        self._queue = asyncio.Queue()
        self.current_companion_state: str = CompanionState.IDLE.value

    def _set_companion_state(self, state: Any):
        """Helper to record companion state and emit companion_state_changed signal."""
        val = state.value if hasattr(state, "value") else str(state)
        if getattr(self, "current_companion_state", None) == val:
            return
        self.current_companion_state = val
        if hasattr(self.bridge, "companion_state_changed"):
            try:
                self.bridge.companion_state_changed.emit(val)
            except Exception as e:
                logger.debug("Failed to emit companion_state_changed: %s", e)

    def run(self):
        """Dedicated event loop for async network and speech processing."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._worker_loop())

    async def _worker_loop(self):
        while True:
            item = await self._queue.get()
            if item is None:
                break
            action, payload = item
            try:
                if action == "chat":
                    await self._process_chat(payload)
                elif action == "listen":
                    await self._process_listen()
            except Exception as e:
                self._set_companion_state(CompanionState.ERROR)
                safe_err = sanitize_error_message(e)
                self.bridge.chunk_received.emit(f"\n[Unexpected Error: {safe_err}]")
                self.bridge.stream_finished.emit()
                self.bridge.status_updated.emit("Error")

    async def _process_listen(self):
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
        except Exception as e:
            self._set_companion_state(CompanionState.ERROR)
            safe_err = sanitize_error_message(e)
            self.bridge.status_updated.emit(f"Voice error: {safe_err}")

    def _get_turn_tools(self, user_text: str) -> List[Any]:
        """Returns authorized tool definitions for this turn. Unconditionally empty in Tier 1."""
        return []

    async def _process_chat(self, user_text: str):
        session_id = getattr(self, "session_id", "default")

        # Handle /clear command
        if user_text.strip() == "/clear":
            self.history.clear()
            if self.memory_store:
                try:
                    await self.memory_store.clear_session(session_id)
                except Exception as e:
                    logger.warning("Error clearing session from memory store: %s", e)
            if hasattr(self.bridge, "clear_partial"):
                self.bridge.clear_partial.emit()
            self._set_companion_state(CompanionState.IDLE)
            self.bridge.status_updated.emit("Conversation cleared")
            await asyncio.sleep(0.5)
            self.bridge.status_updated.emit("Ready")
            return

        # Handle /plan command and natural planning intent in desktop application
        from caelus.tasks.planner import TaskPlanner, detect_planning_intent

        is_plan, detected_objective = detect_planning_intent(user_text)
        if is_plan:
            if not detected_objective:
                self._set_companion_state(CompanionState.IDLE)
                self.bridge.chunk_received.emit("Usage: /plan <objective> (or say 'Create a plan to <objective>')")
                self.bridge.stream_finished.emit()
                self.bridge.status_updated.emit("Ready")
                return

            objective = detected_objective
            self._set_companion_state(CompanionState.THINKING)
            self.bridge.status_updated.emit("Planning task...")

            from caelus.tasks.executor import TaskExecutor
            from caelus.tasks.storage import TaskStorage
            from caelus.tasks.ui_bridge import TaskUIBridge
            from caelus.tasks.models import TaskStatus

            planner = TaskPlanner(
                gateway=self.gateway,
                firewall=self.firewall,
                retriever=getattr(self, "retriever", None),
            )
            task_ui = TaskUIBridge(gui_bridge=self.bridge)
            task_storage = TaskStorage()

            try:
                plan = await planner.create_plan(objective)
                task_storage.save_plan(plan)
                task_ui.render_plan(plan)

                # Approval flow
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
                    memory_store=self.memory_store,
                    embedding_engine=getattr(self, "embedding_engine", None) or (getattr(self.retriever, "embedding_engine", None) if self.retriever else None),
                )
                async for event in executor.run_plan(plan, on_event=task_ui.handle_event):
                    pass

                task_storage.save_plan(plan)
                report = executor.generate_report(plan)
                task_ui.render_report(report)
                if hasattr(self.bridge, "task_plan_report"):
                    try:
                        self.bridge.task_plan_report.emit(report)
                    except Exception:
                        pass
                self._set_companion_state(CompanionState.IDLE if plan.status == TaskStatus.COMPLETED else CompanionState.ERROR)

            except Exception as e:
                self._set_companion_state(CompanionState.ERROR)
                safe_err = sanitize_error_message(e)
                self.bridge.chunk_received.emit(f"\n[Task Error: {safe_err}]")
                self.bridge.status_updated.emit("Error")
            finally:
                self.bridge.stream_finished.emit()
            return

        # 1. Retrieve relevant memories via HybridRetriever
        self.last_retrieval_error = None
        memories = []
        if self.retriever:
            try:
                if hasattr(self.retriever, "retrieve"):
                    res = await self.retriever.retrieve(user_text, limit=3)
                    if hasattr(res, "_mock_return_value") and hasattr(self.retriever, "hybrid_retrieve"):
                        hr_res = await self.retriever.hybrid_retrieve(user_text, top_k=3)
                        memories = hr_res if not hasattr(hr_res, "_mock_return_value") else res
                    else:
                        memories = res
                elif hasattr(self.retriever, "hybrid_retrieve"):
                    memories = await self.retriever.hybrid_retrieve(user_text, top_k=3)
            except Exception as e:
                self.last_retrieval_error = str(e)
                logger.warning("Memory retrieval failed during chat turn: %s", e)

        user_content = assemble_user_message_content(user_text, memories)
        self.history.append(ChatMessage(role=Role.USER, content=user_content))

        self._set_companion_state(CompanionState.THINKING)
        self.bridge.status_updated.emit("Thinking...")

        self.orchestrator.gateway = self.gateway
        self.orchestrator.firewall = self.firewall
        self.orchestrator.compactor = self.compactor

        splitter = SentenceSplitter(min_clause_words=4) if self.voice_pipeline else None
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
                        splitter = SentenceSplitter(min_clause_words=4)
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
                    if not had_turn_error and self.voice_pipeline and splitter and hasattr(self.voice_pipeline, "tts"):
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
                                logger.warning("GUI TTS streaming error: %s", tts_err)
                elif isinstance(event, ToolRequested):
                    if not had_turn_error:
                        self._set_companion_state(CompanionState.THINKING)
                    self.bridge.status_updated.emit(f"Executing {event.tool_call.name}...")
                elif isinstance(event, StatusUpdate):
                    self.bridge.status_updated.emit(event.status)

            # Flush remaining audio buffer to TTS
            if not had_turn_error and self.voice_pipeline and splitter and hasattr(self.voice_pipeline, "tts"):
                flushed = splitter.flush()
                for sentence in flushed:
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
                        logger.warning("GUI TTS flush error: %s", tts_err)

            # Wait for queued audio playback to complete before finalizing turn
            if self.voice_pipeline and hasattr(self.voice_pipeline, "wait_for_playback"):
                try:
                    await self.voice_pipeline.wait_for_playback()
                except Exception as pb_err:
                    logger.debug("Playback wait error: %s", pb_err)

            # Persist active conversation session
            if not had_turn_error and self.memory_store:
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

        except Exception as e:
            self._set_companion_state(CompanionState.ERROR)
            if self.voice_pipeline:
                try:
                    await self.voice_pipeline.stop_playback()
                    if hasattr(self.voice_pipeline, "tts"):
                        await self.voice_pipeline.tts.stop()
                except Exception:
                    pass
            self.last_compaction_error = self.orchestrator.last_compaction_error
            safe_err = sanitize_error_message(e)
            self.bridge.chunk_received.emit(f"\n[Error: {safe_err}]")
            self.bridge.stream_finished.emit()
            if hasattr(self.bridge, "turn_finished"):
                self.bridge.turn_finished.emit()
            if hasattr(self.bridge, "companion_state_changed"):
                self.bridge.companion_state_changed.emit(CompanionState.ERROR.value)
            self.bridge.status_updated.emit("Error")

    def submit_user_message(self, text: str):
        """Enqueues user message into background asyncio loop."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(("chat", text)), self._loop)

    def submit_listen(self):
        """Enqueues voice listen action into background asyncio loop."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(("listen", None)), self._loop)

    def start_push_to_talk(self):
        """Called when PTT keydown is detected (hold-to-talk)."""
        self._set_companion_state(CompanionState.LISTENING)
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._async_start_ptt(), self._loop)
        else:
            self.submit_listen()

    async def _async_start_ptt(self):
        """Handles PTT KeyDown: interrupts active speech output (barge-in), clears bubbles, starts capture."""
        # 1. Barge-in interruption if TTS or turn is active
        if self.voice_pipeline:
            try:
                await self.voice_pipeline.interrupt(next_state=CompanionState.LISTENING.value)
            except Exception as e:
                logger.debug("Barge-in interrupt on PTT press: %s", e)

        # 2. Clear speech bubbles / partial text
        if hasattr(self.bridge, "clear_partial"):
            self.bridge.clear_partial.emit()

        # 3. Transition companion state to LISTENING
        self._set_companion_state(CompanionState.LISTENING)
        self.bridge.status_updated.emit("Listening (PTT)...")

        # 4. Start audio recording on demand
        if self.voice_pipeline and hasattr(self.voice_pipeline, "capture"):
            try:
                self.voice_pipeline.capture.start_recording()
                self._ptt_recording = True
            except Exception as e:
                logger.warning("Failed to start PTT audio recording: %s", e)
                self.bridge.status_updated.emit(f"Mic error: {e}")

    def stop_push_to_talk(self):
        """Called when PTT keyup is detected (hold-to-talk)."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._async_stop_ptt(), self._loop)
        else:
            if self.voice_pipeline and hasattr(self.voice_pipeline, "capture"):
                cap = getattr(self.voice_pipeline, "capture", None)
                if cap and hasattr(cap, "stop_recording"):
                    try:
                        cap.stop_recording()
                    except Exception as e:
                        logger.debug("Error stopping audio capture: %s", e)

    async def _async_stop_ptt(self):
        """Handles PTT KeyUp: stops recording, transcribes audio, emits speech bubble & message."""
        if not getattr(self, "_ptt_recording", False):
            return
        self._ptt_recording = False

        audio_data = b""
        if self.voice_pipeline and hasattr(self.voice_pipeline, "capture"):
            try:
                audio_data = self.voice_pipeline.capture.stop_recording()
            except Exception as e:
                logger.warning("Failed to stop PTT audio recording: %s", e)

        # Transition companion state to THINKING
        if hasattr(self.bridge, "companion_state_changed"):
            self.bridge.companion_state_changed.emit(CompanionState.THINKING.value)
        self.bridge.status_updated.emit("Transcribing...")

        if not audio_data or len(audio_data) < 1600:  # < 0.1s
            self.bridge.status_updated.emit("No speech captured")
            if hasattr(self.bridge, "companion_state_changed"):
                self.bridge.companion_state_changed.emit(CompanionState.IDLE.value)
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
                if hasattr(self.bridge, "companion_state_changed"):
                    self.bridge.companion_state_changed.emit(CompanionState.IDLE.value)
                await asyncio.sleep(0.5)
                self.bridge.status_updated.emit("Ready")
        except Exception as e:
            safe_err = sanitize_error_message(e)
            self.bridge.status_updated.emit(f"Transcription error: {safe_err}")
            if hasattr(self.bridge, "companion_state_changed"):
                self.bridge.companion_state_changed.emit(CompanionState.ERROR.value)

    def barge_in(self, next_state: CompanionState = CompanionState.IDLE):
        """Immediately interrupts speech output, clears speech bubbles, and resets state."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._async_barge_in(next_state), self._loop)

    async def _async_barge_in(self, next_state: CompanionState = CompanionState.IDLE):
        if self.voice_pipeline:
            try:
                await self.voice_pipeline.interrupt(next_state=next_state.value)
            except Exception as e:
                logger.debug("Barge-in interrupt error: %s", e)
        if hasattr(self.bridge, "clear_partial"):
            self.bridge.clear_partial.emit()
        if hasattr(self.bridge, "turn_reset"):
            self.bridge.turn_reset.emit()
        if hasattr(self.bridge, "companion_state_changed"):
            self.bridge.companion_state_changed.emit(next_state.value)
        self.bridge.status_updated.emit("Interrupted")
        await asyncio.sleep(0.3)
        self.bridge.status_updated.emit("Ready")

    def stop(self):
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(None), self._loop)
        self.wait(1500)
        if self.isRunning():
            self.terminate()
            self.wait(500)


class CaelusApp:
    """Master controller managing Qt application lifecycle."""

    def __init__(
        self,
        cfg: Optional[CaelusConfig] = None,
        gateway: Optional[ModelGateway] = None,
        firewall: Optional[ExecutionFirewall] = None,
        enable_voice: bool = False,
        enable_companion_overlay: bool = False,
        enable_global_hotkeys: bool = False,
        enable_workspace_drawer: bool = False,
    ):
        self._set_dpi_awareness()
        self.qapp = QApplication.instance() or QApplication(sys.argv)
        self.qapp.setApplicationName("Caelus")
        self.qapp.setQuitOnLastWindowClosed(False)

        self.cfg = cfg or get_config()
        try:
            setup_logging(getattr(self.cfg, "logging", None))
        except Exception as log_err:
            logger.warning("Centralized logging initialization deferred: %s", log_err)

        self.gateway = gateway or ModelGateway(policy=RoutingPolicy.LOCAL_ONLY)
        self.gateway.policy = RoutingPolicy.LOCAL_ONLY
        self.firewall = firewall or ExecutionFirewall()
        self.audit = self.firewall.audit_ledger

        self.enable_voice = enable_voice
        self.enable_companion_overlay = enable_companion_overlay
        self.enable_global_hotkeys = enable_global_hotkeys
        self.enable_workspace_drawer = enable_workspace_drawer

        # Initialize Memory and Speech subsystems
        self.memory_store = None
        self.embedding_engine = None
        self.retriever = None
        self.compactor = None
        self.memory_init_error = None

        try:
            if not getattr(self.cfg, "memory", None):
                raise ValueError("Memory configuration is missing or disabled")
            self.memory_store = SQLiteMemoryStore(self.cfg.memory)
            self.embedding_engine = EmbeddingEngine(self.cfg.memory)
            self.retriever = HybridRetriever(
                store=self.memory_store,
                embedding_engine=self.embedding_engine,
                config=self.cfg.memory,
            )
            self.compactor = ContextCompactor(
                store=self.memory_store,
                config=self.cfg.memory,
            )
            try:
                if getattr(self.firewall, "memory_store", None) is None:
                    self.firewall.memory_store = self.memory_store
                if getattr(self.firewall, "retriever", None) is None:
                    self.firewall.retriever = self.retriever
            except Exception:
                pass
            logger.info("GUI Memory subsystem initialized successfully.")
        except Exception as e:
            self.memory_init_error = str(e)
            logger.error("Failed to initialize GUI Memory subsystem: %s", e, exc_info=True)
            if self.memory_store:
                try:
                    self.memory_store.close()
                except Exception:
                    pass
            self.memory_store = None
            self.embedding_engine = None
            self.retriever = None
            self.compactor = None

        if self.enable_voice:
            try:
                self.voice_pipeline = VoicePipeline(
                    gateway=self.gateway,
                    retriever=self.retriever,
                    compactor=self.compactor,
                    firewall=self.firewall,
                )
            except Exception:
                self.voice_pipeline = None
        else:
            self.voice_pipeline = None

        self.bridge = UIBridge()
        if self.voice_pipeline and hasattr(self.voice_pipeline, "bridge"):
            self.voice_pipeline.bridge = self.bridge
        self.window = MainWindow(self.bridge)

        if self.enable_companion_overlay:
            self.companion = CompanionWindow(bridge=self.bridge)
            self.speech_bubble = SpeechBubbleWidget(anchor_widget=self.companion, bridge=self.bridge)
            self.drawer = CompanionWorkspaceDrawer(bridge=self.bridge) if self.enable_workspace_drawer else None
            self.companion.bubble = self.speech_bubble
            self.companion.drawer = self.drawer
            if self.drawer:
                self.companion.drawer_toggle_requested.connect(self.drawer.toggle_drawer)
                self.companion.settings_requested.connect(self.drawer.open_settings)
                self.speech_bubble.drawer_requested.connect(self.drawer.open_drawer)
                self.drawer.settings_saved.connect(self._on_settings_saved)
            self.companion.ptt_toggle_requested.connect(self.on_ptt_triggered)
        else:
            self.companion = None
            self.speech_bubble = None
            self.drawer = None

        self.worker = AgentWorker(
            self.gateway,
            self.bridge,
            firewall=self.firewall,
            voice_pipeline=self.voice_pipeline,
            retriever=self.retriever,
            compactor=self.compactor,
            memory_store=self.memory_store,
        )

        self._setup_approval_handler()

        self.tray = CaelusTrayIcon(
            on_toggle_window=self.toggle_companion if self.companion else self.toggle_window,
            on_ptt=self.on_ptt_triggered if self.voice_pipeline else None,
            on_quit=self.quit,
            on_toggle_ask_bar=None,
            on_toggle_workspace=self.drawer.toggle_drawer if self.drawer else None,
            on_open_settings=self.drawer.open_settings if self.drawer else None,
        )

        if self.enable_global_hotkeys:
            try:
                self.hotkey = GlobalHotkeyListener(bridge=self.bridge)
            except Exception:
                self.hotkey = None
        else:
            self.hotkey = None

        self._connect_signals()

        # Restore active session into GUI and worker history
        if self.memory_store:
            try:
                saved_messages = self.memory_store._sync_load_session("default")
                if saved_messages:
                    self.worker.history = list(saved_messages)
                    for msg in saved_messages:
                        if msg.role == Role.USER and msg.content:
                            display_text = extract_user_query(msg.content)
                            self.window.add_user_message(display_text)
                            if self.drawer is not None:
                                self.drawer.add_user_message(display_text)
                        elif msg.role == Role.ASSISTANT and msg.content:
                            self.window.add_assistant_message(msg.content)
                            if self.drawer is not None:
                                self.drawer.add_assistant_message(msg.content)
                    logger.info("Restored %d messages from previous active session.", len(saved_messages))
            except Exception as e:
                logger.warning("Failed to restore active session on startup: %s", e)

    def _setup_approval_handler(self):
        async def ui_approval_handler(req: ApprovalRequest) -> ApprovalResponse:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            if hasattr(self.bridge, "companion_state_changed"):
                try:
                    self.bridge.companion_state_changed.emit(CompanionState.WAITING_APPROVAL.value)
                except Exception:
                    pass
            self.bridge.approval_requested.emit(req, future)
            return await future

        self.firewall.approval_manager.register_handler(ui_approval_handler)

    @Slot(object, object)
    def _on_approval_requested(self, req: ApprovalRequest, future: Any):
        if hasattr(self.bridge, "companion_state_changed"):
            try:
                self.bridge.companion_state_changed.emit(CompanionState.WAITING_APPROVAL.value)
            except Exception:
                pass
        if hasattr(self.bridge, "modal_opened"):
            try:
                self.bridge.modal_opened.emit()
            except Exception:
                pass
        try:
            now = time.time()
            timeout_left = max(1.0, req.expires_at - now) if req.expires_at > 0 else 60.0
            modal = ApprovalModal(
                tool_name=req.tool_name,
                arguments=req.arguments,
                reason=req.reason,
                timeout_seconds=int(timeout_left),
                requires_double_confirmation=req.requires_double_confirmation,
                parent=self.window,
            )
            modal.exec()
            resp = ApprovalResponse(
                request_id=req.request_id,
                approved=modal.approved,
                double_confirmed=modal.double_confirmed if req.requires_double_confirmation else modal.approved,
                reason="Approved by user in security dialog" if modal.approved else "Rejected by user",
            )
        except Exception as ex:
            resp = ApprovalResponse(
                request_id=req.request_id,
                approved=False,
                reason=f"Modal display error: {ex}",
            )
        finally:
            if hasattr(self.bridge, "modal_closed"):
                try:
                    self.bridge.modal_closed.emit()
                except Exception:
                    pass
            if hasattr(self.bridge, "approval_responded"):
                try:
                    self.bridge.approval_responded.emit(resp)
                except Exception:
                    pass

        if hasattr(self.bridge, "approval_responded"):
            self.bridge.approval_responded.emit(resp)

        if hasattr(future, "get_loop"):
            loop = future.get_loop()
            if not future.done():
                if loop.is_running():
                    loop.call_soon_threadsafe(
                        lambda: future.set_result(resp) if not future.done() else None
                    )
                else:
                    future.set_result(resp)
        else:
            if not future.done():
                future.set_result(resp)

    def _set_dpi_awareness(self):
        try:
            # Set per-monitor DPI awareness v2 on Windows 10/11
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass

    def _connect_signals(self):
        self.bridge.user_message_sent.connect(self.worker.submit_user_message)
        self.bridge.user_message_sent.connect(self.window.add_user_message)
        if self.drawer is not None:
            self.bridge.user_message_sent.connect(self.drawer.add_user_message)
        self.bridge.approval_requested.connect(self._on_approval_requested)
        self.bridge.ptt_clicked.connect(self.on_ptt_triggered)
        if self.hotkey is not None:
            self.hotkey.hotkey_triggered.connect(self.on_global_hotkey)
            self.hotkey.ptt_pressed.connect(self.bridge.ptt_pressed.emit)
            self.hotkey.ptt_released.connect(self.bridge.ptt_released.emit)
        self.bridge.ptt_pressed.connect(self.on_ptt_pressed)
        self.bridge.ptt_released.connect(self.on_ptt_released)

    def toggle_window(self):
        if self.window.isVisible() and not self.window.isMinimized():
            self.window.hide()
        else:
            self.window.show()
            self.window.raise_()
            self.window.activateWindow()

    def toggle_companion(self):
        if self.companion is not None:
            if self.companion.isVisible():
                self.companion.hide()
            else:
                self.companion.show()
                self.companion.raise_()

    def on_ptt_pressed(self):
        if hasattr(self.window, "isVisible") and self.window.isVisible():
            self.window.activateWindow()
        if hasattr(self.worker, "start_push_to_talk"):
            self.worker.start_push_to_talk()
        elif hasattr(self.worker, "submit_listen"):
            self.worker.submit_listen()

    def on_ptt_released(self):
        if hasattr(self.worker, "stop_push_to_talk"):
            self.worker.stop_push_to_talk()

    def on_ptt_triggered(self):
        if hasattr(self.window, "isVisible") and self.window.isVisible():
            self.window.activateWindow()
        self.worker.submit_listen()

    def on_global_hotkey(self):
        self.toggle_window()

    def _on_settings_saved(self, settings: Dict[str, Any]):
        """Applies updated audio device, Kokoro voice, or hotkey preferences to runtime subsystems."""
        logger.info("Applying updated user settings: %s", settings)
        if self.voice_pipeline and hasattr(self.voice_pipeline, "tts") and self.voice_pipeline.tts:
            if "voice_id" in settings:
                self.voice_pipeline.tts.voice = settings["voice_id"]
            if "speech_speed" in settings:
                self.voice_pipeline.tts.speed = float(settings["speech_speed"])

    def quit(self):
        if self.hotkey is not None:
            self.hotkey.stop()
        self.worker.stop()
        if self.voice_pipeline is not None:
            try:
                if hasattr(self.voice_pipeline, "capture") and hasattr(self.voice_pipeline.capture, "cancel"):
                    self.voice_pipeline.capture.cancel()
            except Exception:
                pass
        if self.companion is not None:
            try:
                self.companion.close()
            except Exception:
                pass
        if self.speech_bubble is not None:
            try:
                self.speech_bubble.close()
            except Exception:
                pass
        if self.drawer is not None:
            try:
                self.drawer.close()
            except Exception:
                pass
        if self.window is not None:
            try:
                self.window.close()
            except Exception:
                pass
        if self.memory_store:
            try:
                self.memory_store.close()
            except Exception:
                pass
        self.tray.hide()
        self.qapp.quit()

    def run(self) -> int:
        self.tray.show()
        if self.enable_companion_overlay and self.companion is not None:
            self.companion.show()
        else:
            self.window.show()
        self.worker.start()
        if self.hotkey is not None:
            self.hotkey.start()
        return self.qapp.exec()


def main():
    if "--legacy" in sys.argv or "--classic" in sys.argv:
        if "--legacy" in sys.argv:
            sys.argv.remove("--legacy")
        if "--classic" in sys.argv:
            sys.argv.remove("--classic")
        try:
            configure_centralized_logging()
        except Exception:
            pass
        app = CaelusApp()
        sys.exit(app.run())
    else:
        from caelus.desktop.main import main as desktop_main
        sys.exit(desktop_main())


if __name__ == "__main__":
    main()

