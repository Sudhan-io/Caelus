"""SHAMU Native Windows Desktop Application Runner (PySide6)."""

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

from shamu.config import ShamuConfig, get_config
from shamu.protocols import PermissionDeniedError
from shamu.types import ChatMessage, Role, ToolCall
from shamu.gateway.router import ModelGateway
from shamu.speech.pipeline import VoicePipeline
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.memory.embedding import EmbeddingEngine
from shamu.memory.hybrid import HybridRetriever, format_retrieved_context
from shamu.memory.context_compactor import ContextCompactor
from shamu.security.firewall import ExecutionFirewall, SecurityFirewall
from shamu.security.approval_manager import ApprovalRequest, ApprovalResponse
from shamu.security.audit import AuditLogger
from shamu.ui.window import MainWindow, UIBridge
from shamu.ui.tray import ShamuTrayIcon
from shamu.ui.hotkey import GlobalHotkeyListener
from shamu.ui.modal import ApprovalModal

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
    ):
        super().__init__(parent)
        self.gateway = gateway
        self.bridge = bridge
        if hasattr(self.gateway, "ui_bridge") and getattr(self.gateway, "ui_bridge", None) is None:
            self.gateway.ui_bridge = self.bridge
        self.firewall = firewall or ExecutionFirewall()
        self.voice_pipeline = voice_pipeline
        self.retriever = retriever
        self.compactor = compactor
        self.last_retrieval_error: Optional[str] = None
        self.last_compaction_error: Optional[str] = None
        self.history: List[ChatMessage] = []
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._queue = asyncio.Queue()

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
                safe_err = sanitize_error_message(e)
                self.bridge.chunk_received.emit(f"\n[Unexpected Error: {safe_err}]")
                self.bridge.stream_finished.emit()
                self.bridge.status_updated.emit("Error")

    async def _process_listen(self):
        if not self.voice_pipeline:
            self.bridge.status_updated.emit("Voice disabled")
            return

        self.bridge.status_updated.emit("Listening...")
        try:
            transcribed = await self.voice_pipeline.listen_and_transcribe()
            if transcribed and transcribed.strip():
                self.bridge.user_message_sent.emit(transcribed)
            else:
                self.bridge.status_updated.emit("No speech detected")
                await asyncio.sleep(1.0)
                self.bridge.status_updated.emit("Ready")
        except Exception as e:
            safe_err = sanitize_error_message(e)
            self.bridge.status_updated.emit(f"Voice error: {safe_err}")

    async def _process_chat(self, user_text: str):
        # 1. Retrieve relevant memories via HybridRetriever
        self.last_retrieval_error = None
        if self.retriever:
            try:
                # Prioritize retrieve() as the canonical interface; fallback to hybrid_retrieve() if mocked/custom
                if hasattr(self.retriever, "hybrid_retrieve") and not hasattr(self.retriever, "_is_canonical_retriever"):
                    memories = await self.retriever.hybrid_retrieve(user_text, top_k=3)
                elif hasattr(self.retriever, "retrieve"):
                    memories = await self.retriever.retrieve(user_text, limit=3)
                else:
                    memories = []
                if memories:
                    context_str = format_retrieved_context(memories)
                    if self.history and self.history[0].role == Role.SYSTEM:
                        base_prompt = self.history[0].content or ""
                        if "### Retrieved Relevant Knowledge & Context:" in base_prompt:
                            base_prompt = base_prompt.split("### Retrieved Relevant Knowledge & Context:")[0].rstrip()
                        if base_prompt:
                            self.history[0].content = f"{base_prompt}\n\n{context_str}"
                        else:
                            self.history[0].content = context_str
                    else:
                        self.history.insert(0, ChatMessage(role=Role.SYSTEM, content=context_str))
            except Exception as e:
                self.last_retrieval_error = str(e)
                logger.warning("Memory retrieval failed during chat turn: %s", e)

        self.history.append(ChatMessage(role=Role.USER, content=user_text))

        # 2. Compact history with ContextCompactor if context budget exceeded
        self.last_compaction_error = None
        if self.compactor:
            try:
                compacted, _ = await self.compactor.compact(self.history)
                self.history = list(compacted)
            except Exception as e:
                self.last_compaction_error = str(e)
                logger.warning("Context compaction failed during chat turn: %s", e)

        self.bridge.status_updated.emit("Thinking...")

        session_id = getattr(self, "session_id", "desktop-session")
        turn_counter = 0
        max_tool_turns = 5
        executed_id_cache: Dict[str, str] = {}

        try:
            while turn_counter < max_tool_turns:
                turn_counter += 1
                turn_id = f"turn-{len(self.history)}-{turn_counter}"
                tools = self.firewall.get_tool_definitions()

                full_reply = []
                completed_tool_calls: List[ToolCall] = []
                current_streaming_call: Optional[ToolCall] = None
                response_call_cache: Dict[str, str] = {}

                async for chunk in self.gateway.stream_chat(self.history, tools=tools):
                    if chunk.reset_turn:
                        full_reply.clear()
                        completed_tool_calls.clear()
                        current_streaming_call = None
                        if hasattr(self.bridge, "turn_reset"):
                            self.bridge.turn_reset.emit()
                        if hasattr(self.bridge, "clear_partial"):
                            self.bridge.clear_partial.emit()

                    if chunk.text_delta:
                        self.bridge.chunk_received.emit(chunk.text_delta)
                        full_reply.append(chunk.text_delta)

                    if chunk.is_tool_call and chunk.tool_call_delta:
                        tc = chunk.tool_call_delta
                        if current_streaming_call is not None:
                            is_prev_complete = is_complete_json_object(current_streaming_call.arguments)
                            is_diff_id = bool(tc.id and current_streaming_call.id and tc.id != current_streaming_call.id)
                            is_diff_name = bool(tc.name and current_streaming_call.name and tc.name != current_streaming_call.name)
                            is_diff_distinct = is_prev_complete and not tc.arguments.startswith(current_streaming_call.arguments)

                            if is_diff_id or is_diff_name or is_diff_distinct or (is_prev_complete and tc.arguments == current_streaming_call.arguments):
                                completed_tool_calls.append(current_streaming_call)
                                current_streaming_call = tc.model_copy()
                            else:
                                if tc.id and not current_streaming_call.id:
                                    current_streaming_call.id = tc.id
                                if tc.name and not current_streaming_call.name:
                                    current_streaming_call.name = tc.name
                                current_streaming_call.arguments = tc.arguments
                        else:
                            current_streaming_call = tc.model_copy()

                if current_streaming_call is not None:
                    completed_tool_calls.append(current_streaming_call)
                    current_streaming_call = None

                reply_text = "".join(full_reply)

                if not completed_tool_calls:
                    if reply_text:
                        self.history.append(ChatMessage(role=Role.ASSISTANT, content=reply_text))
                    break

                # Record assistant message containing tool calls
                self.history.append(
                    ChatMessage(
                        role=Role.ASSISTANT,
                        content=reply_text or None,
                        tool_calls=completed_tool_calls,
                    )
                )

                # Process all completed tool calls strictly via ExecutionFirewall
                for idx, tc in enumerate(completed_tool_calls):
                    if isinstance(tc.arguments, str):
                        raw_args = tc.arguments.strip()
                        try:
                            args_dict = json.loads(raw_args) if raw_args else {}
                        except Exception:
                            args_dict = raw_args
                    elif isinstance(tc.arguments, dict):
                        args_dict = tc.arguments
                    else:
                        args_dict = {}

                    # Deduplication key combines ID (if available) or tool name + arguments
                    if tc.id:
                        dedup_key = tc.id
                    else:
                        try:
                            dedup_key = f"{tc.name}:{json.dumps(args_dict, sort_keys=True)}"
                        except Exception:
                            dedup_key = f"{tc.name}:{tc.arguments}"

                    # Finding B: Duplicate calls within the SAME assistant response do not execute twice.
                    # Explicit tool IDs repeated across turns (hallucinated duplicate IDs) are also reused.
                    cached_result: Optional[str] = None
                    if dedup_key in response_call_cache:
                        cached_result = response_call_cache[dedup_key]
                    elif tc.id and tc.id in executed_id_cache:
                        cached_result = executed_id_cache[tc.id]

                    if cached_result is not None:
                        self.history.append(
                            ChatMessage(
                                role=Role.TOOL,
                                content=cached_result,
                                name=tc.name,
                                tool_call_id=tc.id or None,
                            )
                        )
                        continue

                    self.bridge.status_updated.emit(f"Executing {tc.name}...")

                    res_str = ""
                    try:
                        if not isinstance(args_dict, dict):
                            raise ValueError(f"Arguments for tool '{tc.name}' must be a JSON object.")

                        tool_result = await self.firewall.execute_tool(
                            tool_name=tc.name,
                            arguments=args_dict,
                            session_id=session_id,
                            turn_id=turn_id,
                        )

                        if hasattr(tool_result, "stdout") and hasattr(tool_result, "stderr"):
                            res_str = tool_result.stdout
                            if tool_result.stderr:
                                res_str += f"\n[stderr]: {tool_result.stderr}"
                        else:
                            res_str = str(tool_result)

                    except PermissionDeniedError as pde:
                        safe_err = sanitize_error_message(pde)
                        res_str = f"Permission denied for tool '{tc.name}': {safe_err}"
                    except Exception as err:
                        safe_err = sanitize_error_message(err)
                        res_str = f"Error executing tool '{tc.name}': {safe_err}"

                    # Cache result for within-response deduplication and across-turn duplicate IDs
                    response_call_cache[dedup_key] = res_str
                    if tc.id:
                        executed_id_cache[tc.id] = res_str

                    self.history.append(
                        ChatMessage(
                            role=Role.TOOL,
                            content=res_str,
                            name=tc.name,
                            tool_call_id=tc.id or None,
                        )
                    )

                self.bridge.status_updated.emit("Thinking...")

                # SEC-01-C: If tool-turn limit reached, request one final assistant response with tools disabled
                if turn_counter >= max_tool_turns:
                    self.bridge.status_updated.emit("Finalizing response...")
                    final_reply = []
                    try:
                        async for chunk in self.gateway.stream_chat(self.history, tools=None):
                            if chunk.text_delta:
                                self.bridge.chunk_received.emit(chunk.text_delta)
                                final_reply.append(chunk.text_delta)
                        final_text = "".join(final_reply)
                        if final_text:
                            self.history.append(ChatMessage(role=Role.ASSISTANT, content=final_text))
                    except Exception as exc:
                        safe_exc = sanitize_error_message(exc)
                        self.bridge.chunk_received.emit(f"\n[Error: {safe_exc}]")
                    break

            self.bridge.stream_finished.emit()
            self.bridge.status_updated.emit("Ready")

        except Exception as e:
            safe_err = sanitize_error_message(e)
            self.bridge.chunk_received.emit(f"\n[Error: {safe_err}]")
            self.bridge.stream_finished.emit()
            self.bridge.status_updated.emit("Error")

    def submit_user_message(self, text: str):
        """Enqueues user message into background asyncio loop."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(("chat", text)), self._loop)

    def submit_listen(self):
        """Enqueues voice listen action into background asyncio loop."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(("listen", None)), self._loop)

    def stop(self):
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._queue.put(None), self._loop)
        self.wait(1000)


class ShamuApp:
    """Master controller managing Qt application lifecycle."""

    def __init__(
        self,
        cfg: Optional[ShamuConfig] = None,
        gateway: Optional[ModelGateway] = None,
        firewall: Optional[ExecutionFirewall] = None,
    ):
        self._set_dpi_awareness()
        self.qapp = QApplication.instance() or QApplication(sys.argv)
        self.qapp.setApplicationName("SHAMU")
        self.qapp.setQuitOnLastWindowClosed(False)

        self.cfg = cfg or get_config()
        self.gateway = gateway or ModelGateway()
        self.firewall = firewall or ExecutionFirewall()
        self.audit = self.firewall.audit_ledger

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

        try:
            self.voice_pipeline = VoicePipeline(gateway=self.gateway)
        except Exception:
            self.voice_pipeline = None

        self.bridge = UIBridge()
        self.window = MainWindow(self.bridge)
        self.worker = AgentWorker(
            self.gateway,
            self.bridge,
            firewall=self.firewall,
            voice_pipeline=self.voice_pipeline,
            retriever=self.retriever,
            compactor=self.compactor,
        )

        self._setup_approval_handler()

        self.tray = ShamuTrayIcon(
            on_toggle_window=self.toggle_window,
            on_ptt=self.on_ptt_triggered,
            on_quit=self.quit,
        )

        self.hotkey = GlobalHotkeyListener()

        self._connect_signals()

    def _setup_approval_handler(self):
        async def ui_approval_handler(req: ApprovalRequest) -> ApprovalResponse:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            self.bridge.approval_requested.emit(req, future)
            return await future

        self.firewall.approval_manager.register_handler(ui_approval_handler)

    @Slot(object, object)
    def _on_approval_requested(self, req: ApprovalRequest, future: Any):
        try:
            now = time.time()
            timeout_left = max(1.0, req.expires_at - now) if req.expires_at > 0 else 30.0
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
        self.bridge.approval_requested.connect(self._on_approval_requested)
        self.bridge.ptt_clicked.connect(self.on_ptt_triggered)
        self.hotkey.hotkey_triggered.connect(self.on_global_hotkey)

    def toggle_window(self):
        if self.window.isVisible() and not self.window.isMinimized():
            self.window.hide()
        else:
            self.window.show()
            self.window.raise_()
            self.window.activateWindow()

    def on_ptt_triggered(self):
        self.window.show()
        self.window.activateWindow()
        self.worker.submit_listen()

    def on_global_hotkey(self):
        self.toggle_window()

    def quit(self):
        self.hotkey.stop()
        self.worker.stop()
        if self.memory_store:
            try:
                self.memory_store.close()
            except Exception:
                pass
        self.tray.hide()
        self.qapp.quit()

    def run(self) -> int:
        self.tray.show()
        self.window.show()
        self.worker.start()
        self.hotkey.start()
        return self.qapp.exec()


def main():
    app = ShamuApp()
    sys.exit(app.run())


if __name__ == "__main__":
    main()

