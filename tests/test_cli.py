import pytest
from shamu.cli import create_parser, parse_cli_policy
from shamu.gateway.router import RoutingPolicy


def test_cli_parser_defaults():
    parser = create_parser()
    args = parser.parse_args([])
    assert args.model is None
    assert args.offline is False
    assert args.cloud is False
    assert args.voice is False
    assert args.prompt is None


def test_cli_parser_custom_args():
    parser = create_parser()
    args = parser.parse_args(["--model", "llama3.2:3b", "--offline", "--voice", "--prompt", "Hello"])
    assert args.model == "llama3.2:3b"
    assert args.offline is True
    assert args.voice is True
    assert args.prompt == "Hello"


def test_parse_cli_policy():
    parser = create_parser()
    assert parse_cli_policy(parser.parse_args(["--offline"])) == RoutingPolicy.LOCAL_ONLY
    assert parse_cli_policy(parser.parse_args(["--cloud"])) == RoutingPolicy.CLOUD_ONLY
    assert parse_cli_policy(parser.parse_args([])) == RoutingPolicy.AUTO_FALLBACK


@pytest.mark.asyncio
async def test_cli_repl_executes_tool_via_firewall(monkeypatch):
    """CLI-01: Ensure ShamuREPL passes tools, executes via ExecutionFirewall, and updates history."""
    from rich.console import Console
    from shamu.cli import ShamuREPL
    from shamu.types import ChatChunk, ToolCall, Role
    from shamu.security.firewall import ExecutionFirewall
    from unittest.mock import AsyncMock, MagicMock

    mock_gateway = MagicMock()
    mock_firewall = MagicMock(spec=ExecutionFirewall)
    mock_firewall.approval_manager = MagicMock()
    mock_firewall.tool_registry = MagicMock()
    mock_firewall.tool_registry.get_tier.return_value = 0  # Tier 0 safe
    mock_firewall.get_tool_definitions.return_value = [{"name": "read_file"}]
    mock_firewall.execute_tool = AsyncMock(return_value="mock file content")

    # Turn 1: Assistant calls tool
    turn1_chunks = [
        ChatChunk(
            tool_call_delta=ToolCall(id="call_99", name="read_file", arguments='{"path": "data.txt"}')
        )
    ]
    # Turn 2: Assistant gives final answer
    turn2_chunks = [
        ChatChunk(text_delta="The file contains: mock file content", finish_reason="stop")
    ]

    call_count = 0

    async def mock_stream_chat(history, tools=None):
        nonlocal call_count
        call_count += 1
        assert tools is not None
        if call_count == 1:
            for ch in turn1_chunks:
                yield ch
        else:
            for ch in turn2_chunks:
                yield ch

    mock_gateway.stream_chat = mock_stream_chat
    console = Console(record=True)

    repl = ShamuREPL(gateway=mock_gateway, console=console, firewall=mock_firewall)
    await repl.execute_turn("Read data.txt")

    # Verify tool was executed via firewall
    mock_firewall.execute_tool.assert_called_once_with(tool_name="read_file", arguments={"path": "data.txt"})

    # Verify conversation history has: User, Assistant(tool_call), Tool(result), Assistant(final)
    assert len(repl.history) == 4
    assert repl.history[0].role == Role.USER
    assert repl.history[0].content == "Read data.txt"

    assert repl.history[1].role == Role.ASSISTANT
    assert repl.history[1].tool_calls is not None
    assert repl.history[1].tool_calls[0].name == "read_file"

    assert repl.history[2].role == Role.TOOL
    assert repl.history[2].content == "mock file content"
    assert repl.history[2].tool_call_id == "call_99"

    assert repl.history[3].role == Role.ASSISTANT
    assert repl.history[3].content == "The file contains: mock file content"


