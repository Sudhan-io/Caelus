import pytest
from shamu.types import (
    Role,
    ChatMessage,
    ToolDefinition,
    ToolCall,
    ChatChunk,
    ChatResponse,
)
from shamu.protocols import (
    ShamuError,
    ProviderUnavailableError,
    ProviderAuthError,
    ContextWindowExceededError,
)

def test_chat_message_creation():
    msg = ChatMessage(role=Role.USER, content="Hello SHAMU")
    assert msg.role == Role.USER
    assert msg.content == "Hello SHAMU"
    assert msg.tool_calls is None

    dumped = msg.to_dict()
    assert dumped == {"role": "user", "content": "Hello SHAMU"}

def test_chat_message_with_tool_calls():
    tool_call = ToolCall(
        id="call_123",
        type="function",
        name="get_weather",
        arguments='{"location": "Seattle"}',
    )
    msg = ChatMessage(role=Role.ASSISTANT, content=None, tool_calls=[tool_call])
    assert msg.tool_calls is not None
    assert len(msg.tool_calls) == 1
    assert msg.tool_calls[0].name == "get_weather"

    dumped = msg.to_dict()
    assert dumped["role"] == "assistant"
    assert len(dumped["tool_calls"]) == 1
    assert dumped["tool_calls"][0]["function"]["name"] == "get_weather"

def test_tool_definition_to_openai_schema():
    tool = ToolDefinition(
        name="read_file",
        description="Reads a file from the workspace",
        parameters={
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
        },
    )
    schema = tool.to_openai_dict()
    assert schema["type"] == "function"
    assert schema["function"]["name"] == "read_file"
    assert "parameters" in schema["function"]

def test_chat_chunk_properties():
    chunk = ChatChunk(text_delta="Hello", finish_reason=None)
    assert chunk.text_delta == "Hello"
    assert not chunk.is_tool_call
    assert not chunk.is_done

    finish_chunk = ChatChunk(text_delta="", finish_reason="stop")
    assert finish_chunk.is_done

def test_exception_hierarchy():
    err = ProviderUnavailableError("Ollama is offline", provider="ollama")
    assert isinstance(err, ShamuError)
    assert err.provider == "ollama"
    assert "Ollama is offline" in str(err)

