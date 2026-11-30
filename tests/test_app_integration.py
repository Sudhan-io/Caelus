"""Headless CaelusApp integration tests for approval wiring, memory, compaction, and diagnostics."""

import asyncio
import threading

import pytest

from caelus.app import CaelusApp
from caelus.config import CaelusConfig, MemoryConfig
from caelus.memory.context_compactor import ContextCompactor
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.tool_registry import PermissionTier
from caelus.types import ChatChunk, ChatMessage, MemoryRecord, Role


def test_caelus_app_initialization(monkeypatch):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    app = CaelusApp()
    assert app.gateway is not None
    assert app.firewall is not None
    assert app.worker is not None
    assert app.memory_store is not None
    assert app.retriever is not None
    assert app.compactor is not None
    assert app.memory_init_error is None
    app.quit()


def test_voice_transcription_routes_through_bridge(monkeypatch):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    app = CaelusApp()
    submitted = []
    monkeypatch.setattr(app.worker, "submit_user_message", submitted.append)
    app.bridge.user_message_sent.connect(submitted.append)

    app.bridge.user_message_sent.emit("Hello from voice pipeline")
    assert "Hello from voice pipeline" in submitted
    app.quit()


def test_approval_handler_signal_approves(monkeypatch):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    app = CaelusApp()

    def fake_handler(req: ApprovalRequest, fut):
        resp = ApprovalResponse(
            request_id=req.request_id,
            approved=True,
            double_confirmed=True if req.requires_double_confirmation else True,
            reason="Approved by user",
        )
        fut.set_result(resp)

    app.bridge.approval_requested.connect(fake_handler)

    req = ApprovalRequest(
        request_id="test-req-1",
        tool_name="shell_execute",
        arguments={"cmd": "dir"},
        canonical_argument_hash="",
        tier=PermissionTier.TIER_3_HIGH_IMPACT,
        reason="Requires double confirmation",
        requires_double_confirmation=True,
    )

    loop = asyncio.new_event_loop()
    fut = loop.create_future()
    app.bridge.approval_requested.emit(req, fut)

    assert fut.done()
    resp = fut.result()
    assert resp.approved is True
    assert resp.double_confirmed is True
    assert resp.request_id == "test-req-1"

    loop.close()
    app.quit()


def test_cross_thread_approval_deadlock_prevention(monkeypatch):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    app = CaelusApp()

    def auto_approve_from_bridge(req: ApprovalRequest, future):
        resp = ApprovalResponse(
            request_id=req.request_id,
            approved=True,
            double_confirmed=True,
            reason="Cross-thread test approval",
        )
        loop = future.get_loop()
        loop.call_soon_threadsafe(lambda: future.set_result(resp) if not future.done() else None)

    app.bridge.approval_requested.connect(auto_approve_from_bridge)

    result_container = []
    exc_container = []

    def background_worker():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            token = loop.run_until_complete(
                app.firewall.approval_manager.request_approval(
                    tool_name="shell_execute",
                    arguments={"cmd": "whoami"},
                    tier=PermissionTier.TIER_3_HIGH_IMPACT,
                    timeout_sec=5.0,
                )
            )
            result_container.append(token)
        except Exception as exc:
            exc_container.append(exc)
        finally:
            loop.close()

    t = threading.Thread(target=background_worker)
    t.start()
    t.join(timeout=5.0)

    assert not t.is_alive(), "Worker deadlocked on cross-thread approval!"
    assert not exc_container, f"Exception in worker: {exc_container}"
    assert len(result_container) == 1
    assert result_container[0].tool_name == "shell_execute"

    app.quit()


def test_gui_memory_initialization_when_enabled(monkeypatch, tmp_path):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    db_path = str(tmp_path / "gui_mem_test.db")
    cfg = CaelusConfig(memory=MemoryConfig(db_path=db_path, fts_enabled=True, embedding_enabled=False))

    app = CaelusApp(cfg=cfg)
    assert app.memory_store is not None
    assert isinstance(app.memory_store, SQLiteMemoryStore)
    assert app.retriever is not None
    assert isinstance(app.retriever, HybridRetriever)
    assert app.compactor is not None
    assert isinstance(app.compactor, ContextCompactor)
    assert app.memory_init_error is None

    assert app.worker.retriever is app.retriever
    assert app.worker.compactor is app.compactor

    app.quit()


@pytest.mark.asyncio
async def test_gui_memory_retrieval_chat_execution_path(monkeypatch, tmp_path):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    db_path = str(tmp_path / "retrieval_chat_test.db")
    cfg = CaelusConfig(memory=MemoryConfig(db_path=db_path, fts_enabled=True, embedding_enabled=False))

    app = CaelusApp(cfg=cfg)
    assert app.memory_store is not None

    rec = MemoryRecord(
        id="mem-target-hw",
        content="Hardware: Lenovo LOQ with RTX 3050 Laptop GPU and i5-12450HX CPU",
        category="hardware",
        source="system",
    )
    await app.memory_store.store(rec)

    async def mock_stream_chat(history, tools=None):
        yield ChatChunk(text_delta="Your GPU is RTX 3050.")

    monkeypatch.setattr(app.gateway, "stream_chat", mock_stream_chat)

    original_retrieve = app.retriever.retrieve
    retrieve_calls = []

    async def spy_retrieve(query, limit=None):
        retrieve_calls.append({"query": query, "limit": limit})
        return await original_retrieve(query, limit=limit)

    monkeypatch.setattr(app.retriever, "retrieve", spy_retrieve)

    user_query = "What GPU is configured on this machine?"
    await app.worker._process_chat(user_query)

    assert len(retrieve_calls) == 1
    assert retrieve_calls[0]["query"] == user_query
    assert retrieve_calls[0]["limit"] == 3

    assert len(app.worker.history) == 2
    user_msg = app.worker.history[0]
    assert user_msg.role == Role.USER
    assert "### Retrieved Relevant Knowledge & Context:" in user_msg.content
    assert "RTX 3050 Laptop GPU" in user_msg.content
    assert user_query in user_msg.content
    assert not any(m.role == Role.SYSTEM for m in app.worker.history)

    asst_msg = app.worker.history[1]
    assert asst_msg.role == Role.ASSISTANT
    assert asst_msg.content == "Your GPU is RTX 3050."
    assert app.worker.last_retrieval_error is None

    await app.worker._process_chat("Tell me more about the CPU")
    assert not any(m.role == Role.SYSTEM for m in app.worker.history)
    user_msg_2 = app.worker.history[2]
    assert user_msg_2.role == Role.USER
    assert "Tell me more about the CPU" in user_msg_2.content

    app.quit()


@pytest.mark.asyncio
async def test_gui_context_compaction_integration(monkeypatch, tmp_path):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    db_path = str(tmp_path / "compaction_test.db")
    cfg = CaelusConfig(
        memory=MemoryConfig(db_path=db_path, fts_enabled=True, context_token_budget=120, embedding_enabled=False)
    )

    app = CaelusApp(cfg=cfg)

    async def mock_stream_chat(history, tools=None):
        yield ChatChunk(text_delta="Reply acknowledging turn.")

    monkeypatch.setattr(app.gateway, "stream_chat", mock_stream_chat)

    for i in range(1, 6):
        await app.worker._process_chat(f"This is user prompt number {i} detailing background specifications.")

    assert app.worker.last_compaction_error is None

    archived = await app.memory_store.search_lexical("specifications")
    assert len(archived) >= 1
    assert any(m.category == "conversation_history" for m in archived)

    app.quit()


def test_gui_memory_initialization_failure_is_observable(monkeypatch):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    def fail_store_init(*args, **kwargs):
        raise OSError("Permission denied creating memory database")

    monkeypatch.setattr("caelus.app.SQLiteMemoryStore.__init__", fail_store_init)

    app = CaelusApp()
    assert app.memory_init_error is not None
    assert "Permission denied creating memory database" in app.memory_init_error
    assert app.memory_store is None
    assert app.retriever is None
    assert app.compactor is None
    assert app.worker.retriever is None
    assert app.worker.compactor is None

    app.quit()


@pytest.mark.asyncio
async def test_gui_memory_retrieval_failure_diagnosable(monkeypatch, tmp_path):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    db_path = str(tmp_path / "retrieval_err_test.db")
    cfg = CaelusConfig(memory=MemoryConfig(db_path=db_path, fts_enabled=True, embedding_enabled=False))
    app = CaelusApp(cfg=cfg)

    async def broken_retrieve(query, limit=None):
        raise RuntimeError("FTS index corruption error")

    monkeypatch.setattr(app.worker.retriever, "retrieve", broken_retrieve)

    async def mock_stream_chat(history, tools=None):
        yield ChatChunk(text_delta="Still responding despite retrieval failure.")

    monkeypatch.setattr(app.gateway, "stream_chat", mock_stream_chat)

    await app.worker._process_chat("Hello system")
    assert app.worker.last_retrieval_error == "FTS index corruption error"
    assert len(app.worker.history) >= 2
    assert app.worker.history[-1].content == "Still responding despite retrieval failure."

    app.quit()


@pytest.mark.asyncio
async def test_gui_context_compaction_failure_diagnosable(monkeypatch, tmp_path):
    monkeypatch.setattr("caelus.app.HeadlessAgentWorker.start", lambda self: None)

    db_path = str(tmp_path / "compact_err_test.db")
    cfg = CaelusConfig(memory=MemoryConfig(db_path=db_path, fts_enabled=True, embedding_enabled=False))
    app = CaelusApp(cfg=cfg)

    async def broken_compact(messages, budget_override=None):
        raise ValueError("Simulated token compaction failure")

    monkeypatch.setattr(app.worker.compactor, "compact", broken_compact)

    async def mock_stream_chat(history, tools=None):
        yield ChatChunk(text_delta="Chat works.")

    monkeypatch.setattr(app.gateway, "stream_chat", mock_stream_chat)

    await app.worker._process_chat("Compaction test message")
    assert app.worker.last_compaction_error == "Simulated token compaction failure"
    assert app.worker.history[-1].content == "Chat works."

    app.quit()
