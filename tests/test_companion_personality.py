"""Tests for CAELUS companion personalities, voice assignments, and growth."""

import pytest

from caelus.companions import (
    COMPANIONS,
    DEFAULT_COMPANION_ID,
    extract_interaction_trait,
    get_companion,
)
from caelus.config import CaelusConfig, CompanionConfig, MemoryConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.protocols import ModelProvider
from caelus.speech.tts import KOKORO_VOICES
from caelus.types import ChatChunk, ChatMessage


class _FakeProvider(ModelProvider):
    def __init__(self, reply: str = "Understood.") -> None:
        self.reply = reply
        self.seen_messages = []

    async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None, **kwargs):
        self.seen_messages.append(list(messages))
        yield ChatChunk(text_delta=self.reply, is_final=True)

    async def is_available(self) -> bool:
        return True

    @property
    def provider_name(self) -> str:
        return "fake"


def test_default_companion_is_satura_and_all_voices_are_distinct():
    assert DEFAULT_COMPANION_ID == "satura"
    assert get_companion().id == "satura"
    assert CompanionConfig().default_companion == "satura"
    assert CompanionConfig().active_companion == "satura"

    voices = [c.voice_id for c in COMPANIONS.values()]
    assert len(voices) == len(set(voices)), "Each companion must have a distinct voice"
    for v in voices:
        assert v in KOKORO_VOICES, f"Voice {v} missing from KOKORO_VOICES catalog"


def test_each_companion_has_unique_personality_and_prompt():
    prompts = {c.id: c.build_system_prompt() for c in COMPANIONS.values()}
    assert len(set(prompts.values())) == len(COMPANIONS)
    assert "Satura" in prompts["satura"]
    assert "Thena" in prompts["thena"]
    assert "Luna" in prompts["luna"]
    assert "Orbita" in prompts["orbita"]


def test_extract_interaction_trait_signals():
    assert extract_interaction_trait("Please keep it short and concise") is not None
    assert extract_interaction_trait("Explain this step by step please") is not None
    # Topic keywords alone should not pollute learned companion traits
    assert extract_interaction_trait("Let's debug this Python architecture") is None
    assert extract_interaction_trait("ok") is None


@pytest.mark.asyncio
async def test_service_companion_switching_voice_and_personality_growth(tmp_path):
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path,
        memory=MemoryConfig(db_path=str(tmp_path / "mem.db"), embedding_enabled=False),
    )
    provider = _FakeProvider("Got it.")
    gateway = ModelGateway(ollama_provider=provider)
    store = SQLiteMemoryStore(cfg.memory)
    svc = CaelusCoreService(cfg=cfg, gateway=gateway, memory_store=store, enforce_mutex=False)
    await svc.start()
    try:
        assert svc.get_active_companion().id == "satura"
        assert svc.get_active_voice_id() == "af_heart"

        # Switch to Thena and send a turn that triggers personality growth
        events = []
        async for evt in svc.dispatch_turn(
            "Please keep it short, I prefer concise answers",
            session_id="s1",
            companion_id="thena",
        ):
            events.append(evt)

        assert svc.get_active_companion().id == "thena"
        assert svc.get_active_voice_id() == "af_sky"
        # System prompt injected at index 0
        assert provider.seen_messages[0][0].role.value == "system"
        assert "Thena" in provider.seen_messages[0][0].content

        # Learned trait was persisted and loaded into next turn
        assert any("concise" in t.lower() for t in svc.get_active_companion().learned_traits)
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_companion_trait_sqlite_reload_and_singleton_isolation(tmp_path):
    from caelus.companions import get_companion
    from caelus.companions.personality import SATURA
    from caelus.config import MemoryConfig
    from caelus.memory.sqlite_store import SQLiteMemoryStore

    store = SQLiteMemoryStore(MemoryConfig(db_path=str(tmp_path / "traits_reload.db"), fts_enabled=True, embedding_enabled=False))
    c1 = get_companion("satura")
    await c1.record_interaction_trait(store, "User prefers dark mode", source="test")

    # Fresh instance reloads arbitrary trait even without 'satura' in content
    c2 = get_companion("satura")
    await c2.load_learned_traits(store)
    assert "User prefers dark mode" in c2.learned_traits
    # Module-level singleton remained clean
    assert "User prefers dark mode" not in SATURA.learned_traits
    store.close()
