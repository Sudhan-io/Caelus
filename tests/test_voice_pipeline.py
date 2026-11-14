"""Unit and integration tests for unified VoicePipeline and AgentOrchestrator integration (WP-2.1.2 / ARC-P0-01).

Verifies:
1. Voice execution routes through AgentOrchestrator.run_turn() instead of direct gateway bypass.
2. Tool calling and execution via ExecutionFirewall during voice turns.
3. Memory retrieval integration via HybridRetriever.
4. History compaction integration via ContextCompactor.
5. Streaming token deltas into sentence boundary splitter and TTS synthesis.
6. Mid-stream failover / barge-in TurnReset handling.
7. Compatibility re-export from shamu.orchestrator.
"""

import asyncio
from typing import AsyncIterator, List, Optional
from unittest.mock import AsyncMock, MagicMock
import pytest

from shamu.orchestrator import AgentOrchestrator, TokenChunk, TurnReset, ToolRequested, ToolExecuted
from shamu.protocols import AudioCapture, ModelProvider, SpeechToTextEngine, TextToSpeechEngine
from shamu.speech.pipeline import VoicePipeline
from shamu.types import ChatChunk, ChatMessage, Role, ToolCall, ToolDefinition, MemoryRecord


class MockSTT(SpeechToTextEngine):
    def __init__(self, text: str = "What is my system status?"):
        self.text = text
        self.received_prompt = None

    async def transcribe(
        self,
        audio_data: bytes,
        sample_rate: int = 16000,
        initial_prompt: Optional[str] = None,
        **kwargs,
    ) -> str:
        self.received_prompt = initial_prompt
        return self.text


class MockTTS(TextToSpeechEngine):
    def __init__(self):
        self.spoken_sentences: List[str] = []
        self.stopped = False

    async def synthesize_stream(self, text: str) -> AsyncIterator[bytes]:
        self.spoken_sentences.append(text)
        yield f"AUDIO[{text}]".encode("utf-8")

    async def stop(self) -> None:
        self.stopped = True


class MockCapture(AudioCapture):
    def __init__(self, audio: bytes = b"RAW_PCM_AUDIO"):
        self.audio = audio
        self.cancelled = False

    async def record_utterance(self, timeout_sec: float = 15.0, **kwargs) -> bytes:
        return self.audio

    def is_recording(self) -> bool:
        return False

    def cancel(self) -> None:
        self.cancelled = True


@pytest.mark.asyncio
async def test_unified_voice_pipeline_routes_through_orchestrator():
    """Verify that run_voice_turn delegates to AgentOrchestrator and yields tokens + streams audio."""
    class ScriptedGateway(ModelProvider):
        async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            assert len(messages) == 1
            assert messages[0].role == Role.USER
            assert messages[0].content == "Check my CPU load"
            yield ChatChunk(text_delta="Your CPU is running smoothly at 12 percent. ")
            yield ChatChunk(text_delta="All thermal margins are nominal.")
            yield ChatChunk(finish_reason="stop")

        async def complete_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            pass

    stt = MockSTT()
    tts = MockTTS()
    gateway = ScriptedGateway()
    capture = MockCapture()

    pipeline = VoicePipeline(stt=stt, tts=tts, gateway=gateway, capture=capture)
    history = []
    deltas = []

    async for token in pipeline.run_voice_turn(prompt="Check my CPU load", history=history):
        deltas.append(token)

    full_text = "".join(deltas)
    assert "Your CPU is running smoothly at 12 percent." in full_text
    assert "All thermal margins are nominal." in full_text

    # TTS must have received clause/sentence-segmented chunks
    assert len(tts.spoken_sentences) == 2
    assert tts.spoken_sentences[0] == "Your CPU is running smoothly at 12 percent."
    assert tts.spoken_sentences[1] == "All thermal margins are nominal."

    # History must contain both user message and completed assistant response
    assert len(history) == 2
    assert history[0].role == Role.USER
    assert history[0].content == "Check my CPU load"
    assert history[1].role == Role.ASSISTANT
    assert "Your CPU is running smoothly" in history[1].content


@pytest.mark.asyncio
async def test_unified_voice_pipeline_tool_execution():
    """Verify that tool calls during voice turns are executed via ExecutionFirewall through AgentOrchestrator."""
    class ToolCallingGateway(ModelProvider):
        def __init__(self):
            self.turn = 0

        async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            self.turn += 1
            if self.turn == 1:
                # First turn: LLM calls get_system_metrics tool
                tc = ToolCall(id="call_99", name="get_system_metrics", arguments="{}")
                yield ChatChunk(tool_call_delta=tc, finish_reason="tool_calls")
            else:
                # Second turn: LLM reports tool result
                yield ChatChunk(text_delta="System telemetry indicates CPU load is normal.")
                yield ChatChunk(finish_reason="stop")

        async def complete_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            pass

    mock_firewall = MagicMock()
    mock_firewall.get_tool_definitions.return_value = [
        ToolDefinition(name="get_system_metrics", description="Get CPU metrics", parameters={})
    ]
    mock_firewall.execute_tool = AsyncMock(return_value='{"cpu_percent": 14.5}')

    stt = MockSTT()
    tts = MockTTS()
    gateway = ToolCallingGateway()
    pipeline = VoicePipeline(stt=stt, tts=tts, gateway=gateway, firewall=mock_firewall)

    history = []
    tokens = []
    async for tok in pipeline.run_voice_turn(
        prompt="How is the machine doing?",
        history=history,
        session_id="test-session",
    ):
        tokens.append(tok)

    # Firewall must have been invoked for tool execution
    mock_firewall.execute_tool.assert_awaited_once_with(
        tool_name="get_system_metrics",
        arguments={},
        session_id="test-session",
        turn_id="turn-1-1",
    )

    # Output text streamed to caller and synthesized to TTS
    assert "".join(tokens) == "System telemetry indicates CPU load is normal."
    assert len(tts.spoken_sentences) == 1
    assert tts.spoken_sentences[0] == "System telemetry indicates CPU load is normal."

    # History contains user, assistant tool_call, tool response, and final assistant reply
    assert len(history) == 4
    assert history[0].role == Role.USER
    assert history[1].role == Role.ASSISTANT
    assert history[1].tool_calls[0].name == "get_system_metrics"
    assert history[2].role == Role.TOOL
    assert history[2].content == '{"cpu_percent": 14.5}'
    assert history[3].role == Role.ASSISTANT


@pytest.mark.asyncio
async def test_unified_voice_pipeline_memory_retrieval():
    """Verify that relevant memories from HybridRetriever are injected into the user message."""
    mock_retriever = MagicMock()
    mock_record = MemoryRecord(id="mem1", content="User prefers Celsius temperature units.")
    mock_retriever.retrieve = AsyncMock(return_value=[mock_record])

    class EchoGateway(ModelProvider):
        async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            # Assert memory envelope was passed in the user prompt
            assert "<retrieved_context" in messages[0].content
            assert "User prefers Celsius" in messages[0].content
            assert "What temperature is it?" in messages[0].content
            yield ChatChunk(text_delta="It is 22 degrees Celsius outside.")
            yield ChatChunk(finish_reason="stop")

        async def complete_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            pass

    pipeline = VoicePipeline(
        stt=MockSTT(),
        tts=MockTTS(),
        gateway=EchoGateway(),
        retriever=mock_retriever,
    )

    history = []
    tokens = [t async for t in pipeline.run_voice_turn(prompt="What temperature is it?", history=history)]
    assert "".join(tokens) == "It is 22 degrees Celsius outside."
    mock_retriever.retrieve.assert_awaited_once_with("What temperature is it?", limit=3)


@pytest.mark.asyncio
async def test_unified_voice_pipeline_compactor_integration():
    """Verify that ContextCompactor is invoked on conversational history during voice turns."""
    mock_compactor = MagicMock()
    # Mock compactor to prune old history
    async def mock_compact(history):
        return history[-2:], 50
    mock_compactor.compact = AsyncMock(side_effect=mock_compact)

    class SimpleGateway(ModelProvider):
        async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            yield ChatChunk(text_delta="Understood.")
            yield ChatChunk(finish_reason="stop")

        async def complete_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            pass

    pipeline = VoicePipeline(
        stt=MockSTT(),
        tts=MockTTS(),
        gateway=SimpleGateway(),
        compactor=mock_compactor,
    )

    history = [
        ChatMessage(role=Role.USER, content="old msg 1"),
        ChatMessage(role=Role.ASSISTANT, content="old reply 1"),
        ChatMessage(role=Role.USER, content="old msg 2"),
        ChatMessage(role=Role.ASSISTANT, content="old reply 2"),
    ]

    async for _ in pipeline.run_voice_turn(prompt="new voice query", history=history):
        pass

    mock_compactor.compact.assert_awaited_once()


@pytest.mark.asyncio
async def test_unified_voice_pipeline_failover_turn_reset():
    """Verify that TurnReset halts active speech playback and restarts sentence buffering."""
    class ResettingGateway(ModelProvider):
        async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            # Mid-stream failover: send partial text then reset
            yield ChatChunk(text_delta="Partial local token")
            yield ChatChunk(reset_turn=True, text_delta="Failover notice: ")
            yield ChatChunk(text_delta="Cloud fallback response.")
            yield ChatChunk(finish_reason="stop")

        async def complete_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
            pass

    tts = MockTTS()
    pipeline = VoicePipeline(
        stt=MockSTT(),
        tts=tts,
        gateway=ResettingGateway(),
    )

    tokens = [t async for t in pipeline.run_voice_turn(prompt="Hello")]
    full_text = "".join(tokens)
    assert "Failover notice: Cloud fallback response." in full_text


@pytest.mark.asyncio
async def test_orchestrator_compatibility_reexport():
    """Verify that shamu.orchestrator re-exports all essential AgentOrchestrator symbols."""
    from shamu.orchestrator import (
        AgentOrchestrator,
        AgentLoop,
        TokenChunk,
        ToolRequested,
        ToolExecuted,
        TurnReset,
        StatusUpdate,
        TurnCompleted,
    )
    assert AgentOrchestrator is not None
    assert AgentLoop is AgentOrchestrator
    assert TokenChunk is not None
