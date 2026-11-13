import pytest
from pathlib import Path
from shamu.config import MemoryConfig
from shamu.types import ChatMessage, Role, ToolCall
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.memory.context_compactor import (
    ContextCompactor,
    estimate_message_tokens,
    estimate_history_tokens,
)
from PySide6.QtWidgets import QApplication


@pytest.fixture
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    yield app



def test_token_estimator_basic():
    msg = ChatMessage(role=Role.USER, content="Hello, SHAMU! How are you doing today?")
    tokens = estimate_message_tokens(msg)
    # 41 chars / ~3.8 = ~11 + 4 framing = ~15 tokens
    assert 10 <= tokens <= 25

    system_msg = ChatMessage(role=Role.SYSTEM, content="You are a helpful assistant.")
    assert 8 <= estimate_message_tokens(system_msg) <= 20


def test_token_estimator_with_tool_calls():
    msg = ChatMessage(
        role=Role.ASSISTANT,
        content=None,
        tool_calls=[
            ToolCall(id="tc-1", name="read_file", arguments='{"path": "D:/workspace/main.py"}')
        ],
    )
    tokens = estimate_message_tokens(msg)
    assert tokens >= 10


@pytest.mark.asyncio
async def test_context_compaction_under_budget_leaves_messages_intact(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "compact_test.db"), context_token_budget=4000)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store, cfg)

    messages = [
        ChatMessage(role=Role.SYSTEM, content="System prompt"),
        ChatMessage(role=Role.USER, content="Turn 1 user"),
        ChatMessage(role=Role.ASSISTANT, content="Turn 1 assistant"),
        ChatMessage(role=Role.USER, content="Turn 2 user"),
    ]

    compacted, archived_count = await compactor.compact(messages)
    assert len(compacted) == 4
    assert archived_count == 0
    assert compacted == messages
    store.close()


@pytest.mark.asyncio
async def test_context_compactor_prunes_oldest_turns_when_over_budget(tmp_path: Path):
    # Set a tiny budget to trigger pruning
    cfg = MemoryConfig(db_path=str(tmp_path / "compact_prune.db"), context_token_budget=120)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store, cfg)

    # Build 10 turns of messages
    messages = [ChatMessage(role=Role.SYSTEM, content="You are SHAMU.")]
    for i in range(1, 10):
        messages.append(ChatMessage(role=Role.USER, content=f"Long turn {i} user message explaining details about task {i}."))
        messages.append(ChatMessage(role=Role.ASSISTANT, content=f"Long turn {i} assistant reply acknowledging details for task {i}."))
    messages.append(ChatMessage(role=Role.USER, content="Latest critical request from the user."))

    assert estimate_history_tokens(messages) > 120

    compacted, archived_count = await compactor.compact(messages)

    # Must be within budget (or minimal essential)
    assert archived_count > 0
    # System prompt MUST be first
    assert compacted[0].role == Role.SYSTEM
    assert compacted[0].content == "You are SHAMU."
    # Latest user message MUST be last
    assert compacted[-1].role == Role.USER
    assert compacted[-1].content == "Latest critical request from the user."
    store.close()


@pytest.mark.asyncio
async def test_archiving_pruned_messages_to_sqlite(tmp_path: Path):
    cfg = MemoryConfig(db_path=str(tmp_path / "compact_archive.db"), context_token_budget=35)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store, cfg)

    messages = [
        ChatMessage(role=Role.SYSTEM, content="System instructions"),
        ChatMessage(role=Role.USER, content="Old unique user turn talking about quantum gravity"),
        ChatMessage(role=Role.ASSISTANT, content="Old unique assistant reply discussing string theory"),
        ChatMessage(role=Role.USER, content="Current user turn"),
    ]

    compacted, archived_count = await compactor.compact(messages)
    assert archived_count >= 1

    # Pruned messages must be stored in SQLite and searchable via lexical search
    archived = await store.search_lexical("quantum gravity")
    assert len(archived) >= 1
    assert "quantum gravity" in archived[0].content
    assert archived[0].category == "conversation_history"
    store.close()


@pytest.mark.asyncio
async def test_agent_worker_history_compaction_integration(qapp, tmp_path: Path):
    """ARCH-04: AgentWorker must auto-compact history to list type and archive pruned turns to SQLite."""
    from shamu.app import AgentWorker, UIBridge
    from shamu.types import ChatChunk

    class MockStreamingGateway:
        def __init__(self, turns_chunks):
            self.turns_chunks = turns_chunks
            self.call_count = 0

        async def stream_chat(self, history, tools=None):
            chunks = self.turns_chunks[self.call_count % len(self.turns_chunks)]
            self.call_count += 1
            for c in chunks:
                yield c

    db_path = tmp_path / "agent_memory.db"
    cfg = MemoryConfig(db_path=str(db_path), context_token_budget=100)
    store = SQLiteMemoryStore(cfg)
    compactor = ContextCompactor(store, cfg)
    bridge = UIBridge()

    # Create dummy gateway returning short replies
    chunks = [ChatChunk(text_delta="Reply turn"), ChatChunk(finish_reason="stop")]
    gateway = MockStreamingGateway([chunks for _ in range(10)])

    worker = AgentWorker(
        gateway=gateway,
        bridge=bridge,
        compactor=compactor,
    )

    # Populate worker with long conversation turns
    worker.history.append(ChatMessage(role=Role.SYSTEM, content="System Prompt Instructions"))
    for i in range(1, 10):
        worker.history.append(ChatMessage(role=Role.USER, content=f"Historical User Turn {i} with extensive detail"))
        worker.history.append(ChatMessage(role=Role.ASSISTANT, content=f"Historical Assistant Turn {i} with extensive detail"))

    # Now trigger _process_chat
    await worker._process_chat("Final trigger message")

    # Verify history is still a valid Python list of ChatMessage, NOT a tuple
    assert isinstance(worker.history, list)
    for m in worker.history:
        assert isinstance(m, ChatMessage)

    # System prompt preserved at index 0
    assert worker.history[0].role == Role.SYSTEM

    # Pruned messages must be present in SQLite archive
    archived = await store.search_lexical("Historical User Turn 1")
    assert len(archived) >= 1
    assert "Historical User Turn 1" in archived[0].content

    store.close()

