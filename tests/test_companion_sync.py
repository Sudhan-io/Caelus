"""Regression tests verifying companion identity, voice, and persistence stay in sync."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from caelus.companions import get_companion
from caelus.config import CaelusConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.types import ChatChunk


def _make_cfg(tmp_path: Path) -> CaelusConfig:
    ws = tmp_path / "ws"
    dd = tmp_path / "data"
    ws.mkdir(exist_ok=True)
    dd.mkdir(exist_ok=True)
    return CaelusConfig(
        workspace_root=ws,
        data_dir=dd,
        local_model="qwen3.5:4b",
        gateway_policy="local_only",
        memory=MemoryConfig(db_path=str(dd / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
    )


def test_set_active_companion_persists_to_config_and_updates_voice_pipeline(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    assert cfg.companion.active_companion == "satura"
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)

    applied_voices: list[str] = []

    class _FakeVP:
        def set_companion_voice(self, companion_id: str) -> str:
            vid = get_companion(companion_id).voice_id
            applied_voices.append(vid)
            return vid

    svc._voice_pipeline = _FakeVP()
    svc.set_active_companion("thena")

    # 1. Existing voice pipeline must switch voice immediately
    assert applied_voices == [get_companion("thena").voice_id]

    # 2. Must persist active_companion to data_dir/config.json
    reloaded = CaelusConfig.load_from_file(tmp_path / "data" / "config.json")
    assert reloaded.companion.active_companion == "thena"

    # 3. Restarted service must boot with "thena", not "satura"
    svc2 = CaelusCoreService(cfg=reloaded, enforce_mutex=False)
    assert svc2.active_companion_id == "thena"
    assert svc2.get_active_voice_id() == get_companion("thena").voice_id


@pytest.mark.asyncio
async def test_voice_turn_without_companion_id_uses_active_companion_system_prompt(tmp_path: Path) -> None:
    cfg = _make_cfg(tmp_path)
    seen_system_prompts: list[str] = []

    class _FakeGateway:
        policy = RoutingPolicy.LOCAL_ONLY
        ollama = MagicMock(model="qwen3.5:4b")
        openrouter = MagicMock(model="gemini-2.5-flash")

        async def stream_chat(self, messages, **kwargs):
            for m in messages:
                if getattr(m.role, "value", str(m.role)) == "system":
                    seen_system_prompts.append(str(m.content))
            yield ChatChunk(content="I am Thena.")

    svc = CaelusCoreService(cfg=cfg, gateway=_FakeGateway(), enforce_mutex=False)
    await svc.start()
    try:
        svc.set_active_companion("thena")
        async for _ in svc.dispatch_turn(prompt="What is your name?", session_id="voice-ptt"):
            pass
    finally:
        await svc.stop()

    assert seen_system_prompts, "No system prompt sent to model"
    assert "thena" in seen_system_prompts[0].lower(), f"Expected Thena in system prompt, got: {seen_system_prompts[0][:200]}"
    assert "satura" not in seen_system_prompts[0].lower().split("\n")[0]


def test_sentence_splitter_sentences_only_keeps_whole_sentences() -> None:
    from caelus.speech.sentence_splitter import SentenceSplitter

    splitter = SentenceSplitter(min_clause_words=4, sentences_only=True)
    parts = splitter.feed("Hello there, I am glad to help you: first, second, third. Next sentence!")
    flushed = splitter.flush()
    assert parts + flushed == [
        "Hello there, I am glad to help you: first, second, third.",
        "Next sentence!",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cid,cname,expected_voice",
    [
        ("satura", "Satura", "af_heart"),
        ("thena", "Thena", "af_sky"),
        ("luna", "Luna", "af_bella"),
        ("orbita", "Orbita", "am_adam"),
    ],
)
async def test_all_four_companions_identity_reinforcement_and_voice(
    tmp_path: Path,
    cid: str,
    cname: str,
    expected_voice: str,
) -> None:
    cfg = _make_cfg(tmp_path)
    seen_system_prompts: list[str] = []

    class _FakeGateway:
        policy = RoutingPolicy.LOCAL_ONLY
        ollama = MagicMock(model="qwen3.5:4b")
        openrouter = MagicMock(model="gemini-2.5-flash")

        async def stream_chat(self, messages, **kwargs):
            for m in messages:
                if getattr(m.role, "value", str(m.role)) == "system":
                    seen_system_prompts.append(str(m.content))
            yield ChatChunk(content=f"I am {cname}.")

    svc = CaelusCoreService(cfg=cfg, gateway=_FakeGateway(), enforce_mutex=False)
    await svc.start()
    try:
        svc.set_active_companion(cid)
        assert svc.get_active_voice_id() == expected_voice
        async for _ in svc.dispatch_turn(prompt="What is your name?", session_id=f"voice-ptt:{cid}"):
            pass
    finally:
        await svc.stop()

    assert seen_system_prompts
    assert f"Active companion identity: {cname}." in seen_system_prompts[0]


@pytest.mark.asyncio
async def test_output_stream_never_closes_concurrently_with_write(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio
    import threading
    import time
    import numpy as np
    from types import SimpleNamespace
    from caelus.speech.pipeline import VoicePipeline

    in_write = threading.Event()
    overlap_detected = threading.Event()
    write_count = 0

    class _FakeOutputStream:
        def __init__(self, samplerate: int, channels: int, dtype: str) -> None:
            self.samplerate = samplerate

        def start(self) -> None:
            pass

        def write(self, data) -> None:
            nonlocal write_count
            write_count += 1
            in_write.set()
            time.sleep(0.05)
            in_write.clear()

        def stop(self) -> None:
            if in_write.is_set():
                overlap_detected.set()

        def close(self) -> None:
            if in_write.is_set():
                overlap_detected.set()

    fake_sd = SimpleNamespace(OutputStream=_FakeOutputStream, stop=lambda: None)
    monkeypatch.setitem(__import__("sys").modules, "sounddevice", fake_sd)

    vp = VoicePipeline(
        stt=MagicMock(),
        tts=MagicMock(sample_rate=24000),
        gateway=MagicMock(),
        firewall=MagicMock(),
    )
    pcm = (np.zeros(48000, dtype=np.int16)).tobytes()

    play_task = asyncio.create_task(vp._play_audio_chunk(pcm))
    await asyncio.to_thread(in_write.wait, 1.0)
    await vp.stop_playback()
    await play_task

    assert write_count >= 1
    assert not overlap_detected.is_set(), "PortAudio OutputStream stop/close raced with active write()"
