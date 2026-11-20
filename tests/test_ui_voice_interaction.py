"""Tests for Voice and Desktop Companion Interaction Integration (WP-2.3-D).

Validates:
1. PTT KeyDown / KeyUp lifecycle, audio capture start/stop, and companion state transitions (LISTENING -> THINKING).
2. Live transcription emission to speech bubble and message dispatch.
3. Streaming TTS playback start/end companion state transitions (THINKING -> SPEAKING -> IDLE).
4. Barge-In interruption (PTT press or TurnReset during playback) halting audio, clearing bubbles, and entering LISTENING or IDLE.
5. VoicePipeline direct UIBridge connectivity and state synchronization.
"""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from caelus.ui.bridge import UIBridge, CompanionState
from caelus.types import ChatMessage, Role
from caelus.speech.pipeline import VoicePipeline
from caelus.agent.orchestrator import TokenChunk, TurnReset, StatusUpdate
from caelus.app import AgentWorker


@pytest.fixture(scope="session")
def qapp():
    """Ensure QApplication instance exists for Qt signals and event processing."""
    app = QApplication.instance() or QApplication([])
    return app


@pytest.mark.asyncio
async def test_ptt_keydown_transitions_to_listening_and_starts_capture(qapp):
    """Verifies that PTT KeyDown triggers LISTENING state, clears partial bubble, and opens mic stream."""
    bridge = UIBridge()
    states_emitted = []
    clear_partial_emitted = False

    def on_state(state):
        states_emitted.append(state)

    def on_clear():
        nonlocal clear_partial_emitted
        clear_partial_emitted = True

    bridge.companion_state_changed.connect(on_state)
    bridge.clear_partial.connect(on_clear)

    mock_gateway = MagicMock()
    mock_pipeline = MagicMock(spec=VoicePipeline)
    mock_pipeline.capture = MagicMock()
    mock_pipeline.interrupt = AsyncMock()

    worker = AgentWorker(gateway=mock_gateway, bridge=bridge, voice_pipeline=mock_pipeline)
    worker._loop = asyncio.get_running_loop()

    await worker._async_start_ptt()

    assert mock_pipeline.interrupt.called
    assert clear_partial_emitted is True
    assert CompanionState.LISTENING.value in states_emitted
    assert mock_pipeline.capture.start_recording.called
    assert worker._ptt_recording is True


@pytest.mark.asyncio
async def test_ptt_keyup_stops_capture_transcribes_and_emits_bubble_and_message(qapp):
    """Verifies PTT KeyUp transitions to THINKING, transcribes, emits live_transcription and user message."""
    bridge = UIBridge()
    states_emitted = []
    transcriptions_emitted = []
    messages_emitted = []

    bridge.companion_state_changed.connect(states_emitted.append)
    bridge.live_transcription.connect(transcriptions_emitted.append)
    bridge.user_message_sent.connect(messages_emitted.append)

    mock_gateway = MagicMock()
    mock_pipeline = MagicMock(spec=VoicePipeline)
    mock_pipeline.capture = MagicMock()
    # Provide 1 second of mock PCM audio (16000 samples * 2 bytes = 32000 bytes)
    mock_pipeline.capture.stop_recording.return_value = b"\x00\x01" * 16000
    mock_pipeline.stt = MagicMock()
    mock_pipeline.stt.transcribe = AsyncMock(return_value="Check system diagnostics")
    mock_pipeline.lexicon = None

    worker = AgentWorker(gateway=mock_gateway, bridge=bridge, voice_pipeline=mock_pipeline)
    worker._loop = asyncio.get_running_loop()
    worker._ptt_recording = True

    await worker._async_stop_ptt()

    assert CompanionState.THINKING.value in states_emitted
    assert mock_pipeline.stt.transcribe.called
    assert "Check system diagnostics" in transcriptions_emitted
    assert "Check system diagnostics" in messages_emitted
    assert worker._ptt_recording is False


@pytest.mark.asyncio
async def test_ptt_keyup_empty_audio_transitions_to_idle(qapp):
    """Verifies PTT KeyUp with silence or no audio transitions back to IDLE cleanly."""
    bridge = UIBridge()
    states_emitted = []
    messages_emitted = []

    bridge.companion_state_changed.connect(states_emitted.append)
    bridge.user_message_sent.connect(messages_emitted.append)

    mock_gateway = MagicMock()
    mock_pipeline = MagicMock(spec=VoicePipeline)
    mock_pipeline.capture = MagicMock()
    mock_pipeline.capture.stop_recording.return_value = b""  # Empty audio

    worker = AgentWorker(gateway=mock_gateway, bridge=bridge, voice_pipeline=mock_pipeline)
    worker._loop = asyncio.get_running_loop()
    worker._ptt_recording = True

    await worker._async_stop_ptt()

    assert CompanionState.THINKING.value in states_emitted
    assert CompanionState.IDLE.value in states_emitted
    assert len(messages_emitted) == 0


@pytest.mark.asyncio
async def test_chat_turn_tts_playback_speaking_and_idle_transitions(qapp):
    """Verifies that during chat processing, TTS playback triggers SPEAKING and finishes at IDLE."""
    bridge = UIBridge()
    states_emitted = []
    tokens_emitted = []
    stream_finished_called = False

    bridge.companion_state_changed.connect(states_emitted.append)
    bridge.token_chunk.connect(tokens_emitted.append)
    bridge.stream_finished.connect(lambda: nonlocal_stream_finished())

    def nonlocal_stream_finished():
        nonlocal stream_finished_called
        stream_finished_called = True

    mock_gateway = MagicMock()

    # Mock voice pipeline with TTS synthesizing streaming audio
    mock_pipeline = MagicMock(spec=VoicePipeline)
    mock_pipeline.tts = MagicMock()

    async def mock_synthesize(text):
        yield b"\x00\x02" * 512

    mock_pipeline.tts.synthesize_stream = mock_synthesize
    mock_pipeline.enqueue_audio = AsyncMock()
    mock_pipeline.wait_for_playback = AsyncMock()

    # Mock orchestrator emitting token chunks
    mock_orchestrator = MagicMock()

    async def mock_run_turn(history, session_id=None, tools=None, event_callback=None):
        yield TokenChunk(text="Hello world, ")
        yield TokenChunk(text="this is a streaming voice test.")

    mock_orchestrator.run_turn = mock_run_turn
    mock_orchestrator.last_compaction_error = None

    worker = AgentWorker(
        gateway=mock_gateway,
        bridge=bridge,
        voice_pipeline=mock_pipeline,
        orchestrator=mock_orchestrator,
    )
    worker._loop = asyncio.get_running_loop()

    await worker._process_chat("Hello")

    # Verify state transitions: THINKING -> SPEAKING -> IDLE
    assert CompanionState.THINKING.value in states_emitted
    assert CompanionState.SPEAKING.value in states_emitted
    assert states_emitted[-1] == CompanionState.IDLE.value
    assert mock_pipeline.enqueue_audio.called
    assert mock_pipeline.wait_for_playback.called
    assert stream_finished_called is True
    assert len(tokens_emitted) >= 2


@pytest.mark.asyncio
async def test_barge_in_interruption_during_speech(qapp):
    """Verifies that barge_in halts speech output, clears speech bubbles, and returns to IDLE."""
    bridge = UIBridge()
    states_emitted = []
    clear_partial_emitted = False

    bridge.companion_state_changed.connect(states_emitted.append)
    bridge.clear_partial.connect(lambda: nonlocal_clear())

    def nonlocal_clear():
        nonlocal clear_partial_emitted
        clear_partial_emitted = True

    mock_gateway = MagicMock()
    mock_pipeline = MagicMock(spec=VoicePipeline)
    mock_pipeline.interrupt = AsyncMock()

    worker = AgentWorker(gateway=mock_gateway, bridge=bridge, voice_pipeline=mock_pipeline)
    worker._loop = asyncio.get_running_loop()

    await worker._async_barge_in(CompanionState.IDLE)

    assert mock_pipeline.interrupt.called
    assert clear_partial_emitted is True
    assert CompanionState.IDLE.value in states_emitted


@pytest.mark.asyncio
async def test_barge_in_to_listening_on_ptt_press(qapp):
    """Verifies that pressing PTT while assistant is speaking interrupts TTS and sets LISTENING."""
    bridge = UIBridge()
    states_emitted = []
    clear_partial_emitted = False

    bridge.companion_state_changed.connect(states_emitted.append)
    bridge.clear_partial.connect(lambda: nonlocal_clear())

    def nonlocal_clear():
        nonlocal clear_partial_emitted
        clear_partial_emitted = True

    mock_gateway = MagicMock()
    mock_pipeline = MagicMock(spec=VoicePipeline)
    mock_pipeline.capture = MagicMock()
    mock_pipeline.interrupt = AsyncMock()

    worker = AgentWorker(gateway=mock_gateway, bridge=bridge, voice_pipeline=mock_pipeline)
    worker._loop = asyncio.get_running_loop()

    await worker._async_start_ptt()

    mock_pipeline.interrupt.assert_called_with(next_state=CompanionState.LISTENING.value)
    assert clear_partial_emitted is True
    assert states_emitted[-1] == CompanionState.LISTENING.value


@pytest.mark.asyncio
async def test_turn_reset_halts_tts_clears_bubble_and_sets_thinking(qapp):
    """Verifies that TurnReset event during generation halts TTS, clears bubbles, and preserves THINKING."""
    bridge = UIBridge()
    states_emitted = []
    clear_partial_emitted = False
    turn_reset_emitted = False

    bridge.companion_state_changed.connect(states_emitted.append)
    bridge.clear_partial.connect(lambda: nonlocal_clear())
    bridge.turn_reset.connect(lambda: nonlocal_reset())

    def nonlocal_clear():
        nonlocal clear_partial_emitted
        clear_partial_emitted = True

    def nonlocal_reset():
        nonlocal turn_reset_emitted
        turn_reset_emitted = True

    mock_gateway = MagicMock()
    mock_pipeline = MagicMock(spec=VoicePipeline)
    mock_pipeline.stop_playback = AsyncMock()
    mock_pipeline.tts = MagicMock()
    mock_pipeline.tts.stop = AsyncMock()
    mock_pipeline.wait_for_playback = AsyncMock()

    mock_orchestrator = MagicMock()

    async def mock_run_turn(history, session_id=None, tools=None, event_callback=None):
        yield TokenChunk(text="Thinking about this... ")
        yield TurnReset()
        yield TokenChunk(text="Corrected response.")

    mock_orchestrator.run_turn = mock_run_turn
    mock_orchestrator.last_compaction_error = None

    worker = AgentWorker(
        gateway=mock_gateway,
        bridge=bridge,
        voice_pipeline=mock_pipeline,
        orchestrator=mock_orchestrator,
    )
    worker._loop = asyncio.get_running_loop()

    await worker._process_chat("Reset test")

    assert turn_reset_emitted is True
    assert clear_partial_emitted is True
    assert mock_pipeline.stop_playback.called
    assert mock_pipeline.tts.stop.called
    assert states_emitted[-1] == CompanionState.IDLE.value


@pytest.mark.asyncio
async def test_voice_pipeline_direct_bridge_synchronization(qapp):
    """Verifies VoicePipeline directly driving UIBridge signals and state machine."""
    bridge = UIBridge()
    states_emitted = []
    live_transcriptions = []
    stream_finished_called = False

    bridge.companion_state_changed.connect(states_emitted.append)
    bridge.live_transcription.connect(live_transcriptions.append)
    bridge.stream_finished.connect(lambda: nonlocal_fin())

    def nonlocal_fin():
        nonlocal stream_finished_called
        stream_finished_called = True

    mock_stt = MagicMock()
    mock_stt.transcribe = AsyncMock(return_value="Direct pipeline voice")
    mock_tts = MagicMock()

    async def mock_synth(text):
        yield b"\x00\x01" * 256

    mock_tts.synthesize_stream = mock_synth

    mock_capture = MagicMock()
    mock_capture.record_utterance = AsyncMock(return_value=b"\x00\x01" * 16000)

    mock_orchestrator = MagicMock()

    async def mock_turn(history, session_id=None, tools=None, event_callback=None):
        yield TokenChunk(text="Response from voice pipeline.")

    mock_orchestrator.run_turn = mock_turn

    pipeline = VoicePipeline(
        stt=mock_stt,
        tts=mock_tts,
        capture=mock_capture,
        orchestrator=mock_orchestrator,
        bridge=bridge,
    )
    pipeline.on_audio_chunk = AsyncMock()

    chunks = []
    async for chunk in pipeline.run_voice_turn():
        chunks.append(chunk)

    assert "Response from voice pipeline." in "".join(chunks)
    assert "listening" in states_emitted
    assert "thinking" in states_emitted
    assert "speaking" in states_emitted
    assert states_emitted[-1] == "idle"
    assert "Direct pipeline voice" in live_transcriptions
    assert stream_finished_called is True
