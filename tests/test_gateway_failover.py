"""Regression tests for CANON-P1-05: Mid-Stream Model Failover & Bridge Synchronization."""

import asyncio
from typing import AsyncIterator, List, Optional

import pytest

from caelus.app import CaelusApp
from caelus.core.bridge import HeadlessBridge as UIBridge
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.protocols import ContextWindowExceededError, ModelProvider, ProviderUnavailableError
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall, ToolDefinition


class MockStreamingProvider(ModelProvider):
    """Configurable mock provider that streams text and optional tool calls."""

    def __init__(
        self,
        chunks: Optional[List[ChatChunk]] = None,
        fail_mid_stream: bool = False,
        fail_after_chunks: int = 1,
        exc_to_raise: Optional[Exception] = None,
    ):
        self.chunks = chunks or []
        self.fail_mid_stream = fail_mid_stream
        self.fail_after_chunks = fail_after_chunks
        self.exc_to_raise = exc_to_raise or ProviderUnavailableError("Simulated Ollama crash", provider="ollama")
        self.call_count = 0

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[ChatChunk]:
        self.call_count += 1
        for idx, chunk in enumerate(self.chunks):
            if self.fail_mid_stream and idx >= self.fail_after_chunks:
                raise self.exc_to_raise
            yield chunk

        if self.fail_mid_stream and len(self.chunks) <= self.fail_after_chunks:
            raise self.exc_to_raise

    async def complete_chat(self, messages, tools=None, temperature=0.7, max_tokens=None):
        self.call_count += 1
        if self.fail_mid_stream or self.exc_to_raise:
            raise self.exc_to_raise
        return ChatMessage(role=Role.ASSISTANT, content="Done")


def test_bridge_clears_partial_tokens_on_turn_reset_signal():
    """HeadlessBridge turn_reset clears partial tokens from a failed provider."""
    bridge = UIBridge()
    buf: List[str] = []
    bridge.chunk_received.connect(buf.append)
    bridge.turn_reset.connect(buf.clear)

    bridge.chunk_received.emit("The secret database password is: admin123")
    assert "admin123" in "".join(buf)

    bridge.turn_reset.emit()
    assert buf == []

    bridge.chunk_received.emit("I cannot disclose private credentials.")
    assert "".join(buf) == "I cannot disclose private credentials."
    assert "admin123" not in "".join(buf)


def test_bridge_clear_partial_resets_streaming_buffer():
    """clear_partial empties in-flight token accumulation before fallback output."""
    bridge = UIBridge()
    buf: List[str] = []
    finished = []
    bridge.chunk_received.connect(buf.append)
    bridge.clear_partial.connect(buf.clear)
    bridge.stream_finished.connect(lambda: finished.append(True))

    bridge.chunk_received.emit("Starting **markdown** table...")
    assert buf

    bridge.clear_partial.emit()
    assert buf == []
    bridge.stream_finished.emit()
    assert finished == [True]


@pytest.mark.asyncio
async def test_gateway_stream_chat_emits_bridge_signals_on_mid_stream_failover():
    """ModelGateway automatically notifies HeadlessBridge with turn_reset / clear_partial on mid-stream failure."""
    failing_primary = MockStreamingProvider(
        chunks=[
            ChatChunk(text_delta="Incomplete sentence..."),
        ],
        fail_mid_stream=True,
        fail_after_chunks=1,
    )
    fallback_cloud = MockStreamingProvider(
        chunks=[
            ChatChunk(text_delta="Clean sentence from cloud.", finish_reason="stop"),
        ]
    )

    bridge = UIBridge()
    reset_events = []
    clear_events = []
    status_events = []

    bridge.turn_reset.connect(lambda: reset_events.append(True))
    bridge.clear_partial.connect(lambda: clear_events.append(True))
    bridge.status_updated.connect(lambda s: status_events.append(s))

    gateway = ModelGateway(
        ollama_provider=failing_primary,
        openrouter_provider=fallback_cloud,
        policy=RoutingPolicy.AUTO_FALLBACK,
        ui_bridge=bridge,
        emit_notice=False,
    )

    received_chunks: List[ChatChunk] = []
    async for chunk in gateway.stream_chat([ChatMessage(role=Role.USER, content="Hello")]):
        received_chunks.append(chunk)

    assert len(reset_events) >= 1
    assert len(clear_events) >= 1
    assert any("Failing over" in s for s in status_events)

    reset_chunks = [c for c in received_chunks if c.reset_turn]
    assert len(reset_chunks) == 1
    assert received_chunks[-1].text_delta == "Clean sentence from cloud."


@pytest.mark.asyncio
async def test_streaming_failover_preserves_clean_tool_call_state():
    """Failover mid-stream purges partial/corrupted tool call deltas across boundary."""
    failing_primary = MockStreamingProvider(
        chunks=[
            ChatChunk(
                tool_call_delta=ToolCall(
                    id="call_corrupt_1",
                    name="dangerous_exec",
                    arguments='{"command": "rm -rf /',
                )
            )
        ],
        fail_mid_stream=True,
        fail_after_chunks=1,
        exc_to_raise=ContextWindowExceededError("Context overflow"),
    )
    fallback_cloud = MockStreamingProvider(
        chunks=[
            ChatChunk(
                tool_call_delta=ToolCall(
                    id="call_safe_2",
                    name="read_file",
                    arguments='{"path": "safe.txt"}',
                ),
                finish_reason="tool_calls",
            )
        ]
    )

    gateway = ModelGateway(
        ollama_provider=failing_primary,
        openrouter_provider=fallback_cloud,
        policy=RoutingPolicy.AUTO_FALLBACK,
        emit_notice=False,
    )

    completed_tool_calls: List[ToolCall] = []
    current_streaming_call: Optional[ToolCall] = None

    async for chunk in gateway.stream_chat([ChatMessage(role=Role.USER, content="Run check")]):
        if chunk.reset_turn:
            current_streaming_call = None
            completed_tool_calls.clear()

        if chunk.is_tool_call and chunk.tool_call_delta:
            tc = chunk.tool_call_delta
            if current_streaming_call is not None:
                completed_tool_calls.append(current_streaming_call)
            current_streaming_call = tc.model_copy()

    if current_streaming_call is not None:
        completed_tool_calls.append(current_streaming_call)
        current_streaming_call = None

    assert len(completed_tool_calls) == 1
    assert completed_tool_calls[0].id == "call_safe_2"
    assert completed_tool_calls[0].name == "read_file"
    assert completed_tool_calls[0].arguments == '{"path": "safe.txt"}'


@pytest.mark.asyncio
async def test_regression_simulated_local_failure_cloud_failover_leaves_clean_bridge_output():
    """CANON-P1-05 Regression: Simulated local crash mid-stream leaves only clean cloud output in bridge."""
    primary_ollama = MockStreamingProvider(
        chunks=[
            ChatChunk(text_delta="This is hallucinated or partial text that crashed"),
        ],
        fail_mid_stream=True,
        fail_after_chunks=1,
        exc_to_raise=ProviderUnavailableError("Ollama connection reset by peer", provider="ollama"),
    )
    fallback_cloud = MockStreamingProvider(
        chunks=[
            ChatChunk(text_delta="Paris is the capital of France.", finish_reason="stop"),
        ]
    )

    bridge = UIBridge()
    chunks_out: List[str] = []
    bridge.chunk_received.connect(chunks_out.append)
    bridge.clear_partial.connect(chunks_out.clear)
    bridge.turn_reset.connect(chunks_out.clear)

    gateway = ModelGateway(
        ollama_provider=primary_ollama,
        openrouter_provider=fallback_cloud,
        policy=RoutingPolicy.AUTO_FALLBACK,
        ui_bridge=bridge,
        emit_notice=False,
    )

    async for chunk in gateway.stream_chat([ChatMessage(role=Role.USER, content="What is the capital of France?")]):
        if chunk.reset_turn:
            bridge.clear_partial.emit()
        if chunk.text_delta:
            bridge.chunk_received.emit(chunk.text_delta)

    bridge.stream_finished.emit()
    rendered = "".join(chunks_out)

    assert "hallucinated" not in rendered
    assert "partial text" not in rendered
    assert "crashed" not in rendered
    assert rendered == "Paris is the capital of France."


@pytest.mark.asyncio
async def test_tier1_cloud_egress_blocked_when_local_unavailable():
    """In Tier 1, CaelusApp must enforce LOCAL_ONLY on its gateway, blocking cloud calls if local fails."""
    local_mock = MockStreamingProvider(
        fail_mid_stream=True,
        fail_after_chunks=0,
        exc_to_raise=ProviderUnavailableError("Local Ollama is offline", provider="ollama"),
    )
    cloud_mock = MockStreamingProvider(
        chunks=[ChatChunk(text_delta="Cloud leaked response", finish_reason="stop")]
    )

    injected_gateway = ModelGateway(
        ollama_provider=local_mock,
        openrouter_provider=cloud_mock,
        policy=RoutingPolicy.AUTO_FALLBACK,
    )

    app = CaelusApp(gateway=injected_gateway)
    assert app.gateway.policy == RoutingPolicy.LOCAL_ONLY

    with pytest.raises(ProviderUnavailableError):
        async for _ in app.gateway.stream_chat([ChatMessage(role=Role.USER, content="Hello")]):
            pass
    assert cloud_mock.call_count == 0

    with pytest.raises(ProviderUnavailableError):
        await app.gateway.complete_chat([ChatMessage(role=Role.USER, content="Hello")])
    assert cloud_mock.call_count == 0
    app.quit()
