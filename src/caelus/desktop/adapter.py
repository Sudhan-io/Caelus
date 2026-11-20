"""Caelus Desktop Backend Adapter.

Bridges the existing Phase 2 AgentWorker, AgentOrchestrator, VoicePipeline,
and ExecutionFirewall to the versioned CaelusWebChannelBridge IPC.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, Slot

from caelus.agent.orchestrator import AgentOrchestrator
from caelus.app import AgentWorker, sanitize_error_message
from caelus.config import CaelusConfig, get_config
from caelus.desktop.ipc_bridge import IPCMessage, CaelusWebChannelBridge
from caelus.gateway.router import ModelGateway
from caelus.memory.context_compactor import ContextCompactor
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.speech.pipeline import VoicePipeline
from caelus.ui.bridge import CompanionState, UIBridge

logger = logging.getLogger(__name__)


class DesktopBackendAdapter(QObject):
    """Bridges Phase 2 core systems to the desktop Webview IPC."""

    def __init__(
        self,
        bridge: CaelusWebChannelBridge,
        config: Optional[CaelusConfig] = None,
        gateway: Optional[ModelGateway] = None,
        firewall: Optional[ExecutionFirewall] = None,
        voice_pipeline: Optional[VoicePipeline] = None,
        retriever: Optional[HybridRetriever] = None,
        compactor: Optional[ContextCompactor] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        parent: Optional[QObject] = None,
    ):
        super().__init__(parent)
        self.ipc = bridge
        self.config = config or get_config()
        self.gateway = gateway or ModelGateway()

        # Initialize Memory Subsystem if not provided
        self.memory_store = memory_store
        self.embedding_engine = None
        self.retriever = retriever
        self.compactor = compactor

        if self.memory_store is None and getattr(self.config, "memory", None):
            try:
                self.memory_store = SQLiteMemoryStore(self.config.memory)
                self.embedding_engine = EmbeddingEngine(self.config.memory)
                if self.retriever is None:
                    self.retriever = HybridRetriever(
                        store=self.memory_store,
                        embedding_engine=self.embedding_engine,
                        config=self.config.memory,
                    )
                if self.compactor is None:
                    self.compactor = ContextCompactor(
                        store=self.memory_store,
                        config=self.config.memory,
                    )
            except Exception as e:
                logger.warning("Memory subsystem initialization failed: %s", e)

        # Initialize ExecutionFirewall
        self.firewall = firewall or ExecutionFirewall(
            memory_store=self.memory_store,
            retriever=self.retriever,
        )

        # Use an internal UIBridge to maintain full compatibility with AgentWorker signals
        self.ui_bridge = UIBridge()

        # Initialize Voice Pipeline if not provided
        self.voice_pipeline = voice_pipeline
        if self.voice_pipeline is None:
            try:
                self.voice_pipeline = VoicePipeline(
                    gateway=self.gateway,
                    retriever=self.retriever,
                    compactor=self.compactor,
                    firewall=self.firewall,
                )
            except Exception as e:
                logger.info("Voice pipeline unavailable or audio dependencies missing: %s", e)
                self.voice_pipeline = None

        if self.voice_pipeline and hasattr(self.voice_pipeline, "bridge"):
            self.voice_pipeline.bridge = self.ui_bridge

        self._setup_approval_handler()

        self.worker = AgentWorker(
            gateway=self.gateway,
            bridge=self.ui_bridge,
            firewall=self.firewall,
            voice_pipeline=self.voice_pipeline,
            retriever=self.retriever,
            compactor=self.compactor,
            memory_store=self.memory_store,
        )

        # Restore previous active session history into worker
        if self.memory_store:
            try:
                saved = self.memory_store._sync_load_session("default")
                if saved:
                    self.worker.history = list(saved)
                    logger.info("Restored %d history messages into desktop adapter.", len(saved))
            except Exception as e:
                logger.debug("Session restore: %s", e)

        self._pending_approvals: Dict[str, Any] = {}

        self._connect_signals()
        self._register_ipc_handlers()

    def _setup_approval_handler(self) -> None:
        """Wires up the firewall approval manager to the UI bridge."""
        async def ui_approval_handler(req: ApprovalRequest) -> ApprovalResponse:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            if hasattr(self.ui_bridge, "companion_state_changed"):
                try:
                    self.ui_bridge.companion_state_changed.emit(CompanionState.WAITING_APPROVAL.value)
                except Exception:
                    pass
            self.ui_bridge.approval_requested.emit(req, future)
            return await future

        if hasattr(self.firewall, "approval_manager") and self.firewall.approval_manager:
            self.firewall.approval_manager.register_handler(ui_approval_handler)

    def start(self) -> None:
        """Start the background worker thread."""
        self.worker.start()

    def stop(self) -> None:
        """Stop worker thread, voice pipeline, and close resources."""
        self.worker.stop()
        if self.voice_pipeline and hasattr(self.voice_pipeline, "capture"):
            try:
                self.voice_pipeline.capture.cancel()
            except Exception:
                pass
        if self.memory_store:
            try:
                self.memory_store.close()
            except Exception:
                pass

    def _connect_signals(self) -> None:
        """Connect UIBridge signals to IPC broadcasts."""
        self.ui_bridge.token_chunk.connect(self._on_token_chunk)
        self.ui_bridge.thought_chunk.connect(self._on_thought_chunk)
        self.ui_bridge.status_updated.connect(self._on_status_updated)
        self.ui_bridge.companion_state_changed.connect(self._on_state_changed)
        self.ui_bridge.turn_finished.connect(self._on_turn_finished)
        self.ui_bridge.live_transcription.connect(self._on_transcription)
        self.ui_bridge.audio_level_changed.connect(self._on_audio_level)
        self.ui_bridge.task_plan_created.connect(self._on_task_plan_created)
        self.ui_bridge.task_step_progress.connect(self._on_task_step_progress)
        self.ui_bridge.approval_requested.connect(self._on_approval_requested)

    def _register_ipc_handlers(self) -> None:
        """Register handlers for commands received from the frontend."""
        self.ipc.register_handler("agent.prompt", self._handle_prompt)
        self.ipc.register_handler("agent.cancel", self._handle_cancel)
        self.ipc.register_handler("agent.barge_in", self._handle_cancel)
        self.ipc.register_handler("voice.ptt_press", self._handle_ptt_press)
        self.ipc.register_handler("voice.ptt_release", self._handle_ptt_release)
        self.ipc.register_handler("security.approval_response", self._handle_approval_response)

    # ------------------ IPC Command Handlers ------------------

    def _handle_prompt(self, msg: IPCMessage) -> None:
        text = msg.payload.get("text", "").strip()
        if not text:
            return
        logger.info("Desktop prompt received: %s", text[:80])
        self.worker.submit_user_message(text)

    def _handle_cancel(self, msg: IPCMessage) -> None:
        logger.info("Cancellation / Barge-in requested from frontend")
        if hasattr(self.worker, "barge_in"):
            self.worker.barge_in()

    def _handle_ptt_press(self, msg: IPCMessage) -> None:
        logger.debug("PTT press received from frontend")
        if hasattr(self.worker, "start_push_to_talk"):
            self.worker.start_push_to_talk()
        elif hasattr(self.worker, "submit_listen"):
            self.worker.submit_listen()

    def _handle_ptt_release(self, msg: IPCMessage) -> None:
        logger.debug("PTT release received from frontend")
        if hasattr(self.worker, "stop_push_to_talk"):
            self.worker.stop_push_to_talk()

    def _handle_approval_response(self, msg: IPCMessage) -> None:
        req_id = msg.reply_to or msg.payload.get("request_id")
        future = self._pending_approvals.pop(req_id, None)
        if future is None:
            logger.warning("No pending approval future found for request id: %s", req_id)
            return
        
        approved = bool(msg.payload.get("approved", False))
        reason = msg.payload.get("reason", "User authorized via desktop interface")
        resp = ApprovalResponse(
            request_id=str(req_id),
            approved=approved,
            double_confirmed=bool(msg.payload.get("double_confirmed", False)),
            reason=reason,
        )
        self.ui_bridge.approval_responded.emit(resp)
        if hasattr(future, "get_loop"):
            loop = future.get_loop()
            if not future.done():
                if loop.is_running():
                    loop.call_soon_threadsafe(lambda: future.set_result(resp) if not future.done() else None)
                else:
                    future.set_result(resp)
        else:
            if not future.done():
                future.set_result(resp)

    # ------------------ Core Event Callbacks ------------------

    @Slot(str)
    def _on_token_chunk(self, token: str) -> None:
        self.ipc.emit_event("agent.token", {"token": token, "kind": "answer"})

    @Slot(str)
    def _on_thought_chunk(self, thought: str) -> None:
        self.ipc.emit_event("agent.token", {"token": thought, "kind": "thought"})

    @Slot(str)
    def _on_status_updated(self, status: str) -> None:
        self.ipc.emit_event("agent.status", {"status": status})

    @Slot(str)
    def _on_state_changed(self, state_str: str) -> None:
        self.ipc.emit_event("agent.state", {"state": state_str})

    @Slot()
    def _on_turn_finished(self) -> None:
        self.ipc.emit_event("agent.turn_complete", {})

    @Slot(str)
    def _on_transcription(self, text: str) -> None:
        self.ipc.emit_event("voice.transcription", {"text": text, "is_final": True})

    @Slot(float)
    def _on_audio_level(self, level: float) -> None:
        self.ipc.emit_event("voice.audio_level", {"level": level})

    def _on_task_plan_created(self, *args) -> None:
        if len(args) == 3:
            plan_id, objective, count = args
            self.ipc.emit_event("task.plan_created", {"plan_id": plan_id, "objective": objective, "count": count})
        elif len(args) == 1 and isinstance(args[0], dict):
            self.ipc.emit_event("task.plan_created", args[0])

    def _on_task_step_progress(self, *args) -> None:
        if len(args) == 3:
            plan_id, step_id, status = args
            self.ipc.emit_event("task.step_progress", {"plan_id": plan_id, "step_id": step_id, "status": status})
        elif len(args) == 1 and isinstance(args[0], dict):
            self.ipc.emit_event("task.step_progress", args[0])

    def _on_approval_requested(self, req: Any, future: Any) -> None:
        req_id = getattr(req, "request_id", None) or str(id(req))
        self._pending_approvals[req_id] = future
        self.ipc.emit_event("security.approval_request", {
            "request_id": req_id,
            "tool_name": getattr(req, "tool_name", "unknown"),
            "arguments": getattr(req, "arguments", {}),
            "reason": getattr(req, "reason", "Security confirmation required"),
            "tier": getattr(req, "tier", 3),
        })
