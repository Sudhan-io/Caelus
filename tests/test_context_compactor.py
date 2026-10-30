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
