import pytest
from caelus.cli import create_parser, parse_cli_policy
from caelus.gateway.router import RoutingPolicy


def test_cli_parser_defaults():
    parser = create_parser()
    args = parser.parse_args([])
    assert args.model is None
    assert args.offline is False
    assert args.cloud is False
    assert args.allow_cloud_fallback is False
    assert args.voice is False
    assert args.prompt is None


def test_cli_parser_custom_args():
    parser = create_parser()
    args = parser.parse_args(["--model", "llama3.2:3b", "--offline", "--voice", "--prompt", "Hello"])
    assert args.model == "llama3.2:3b"
    assert args.offline is True
    assert args.allow_cloud_fallback is False
    assert args.voice is True
    assert args.prompt == "Hello"


def test_parse_cli_policy():
    parser = create_parser()
    # 1. No routing flags -> LOCAL_ONLY (default)
    assert parse_cli_policy(parser.parse_args([])) == RoutingPolicy.LOCAL_ONLY
    # 2. --offline -> LOCAL_ONLY
    assert parse_cli_policy(parser.parse_args(["--offline"])) == RoutingPolicy.LOCAL_ONLY
    # 3. --cloud -> CLOUD_ONLY
    assert parse_cli_policy(parser.parse_args(["--cloud"])) == RoutingPolicy.CLOUD_ONLY
    # 4. --allow-cloud-fallback -> AUTO_FALLBACK
    assert parse_cli_policy(parser.parse_args(["--allow-cloud-fallback"])) == RoutingPolicy.AUTO_FALLBACK


def test_parse_cli_policy_conflicts():
    """Verify that conflicting routing flags are rejected by parser and policy resolver."""
    import argparse
    parser = create_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["--offline", "--cloud"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--offline", "--allow-cloud-fallback"])
    with pytest.raises(SystemExit):
        parser.parse_args(["--cloud", "--allow-cloud-fallback"])

    # Direct namespace validation
    with pytest.raises(ValueError, match="Conflicting routing options"):
        parse_cli_policy(argparse.Namespace(offline=True, cloud=True, allow_cloud_fallback=False))
    with pytest.raises(ValueError, match="Conflicting routing options"):
        parse_cli_policy(argparse.Namespace(offline=False, cloud=True, allow_cloud_fallback=True))


@pytest.mark.asyncio
async def test_local_provider_unavailable_default_no_fallback():
    """Under default LOCAL_ONLY settings, local failure must NOT fall back to cloud."""
    from unittest.mock import AsyncMock, MagicMock
    from caelus.gateway.router import ModelGateway, RoutingPolicy
    from caelus.protocols import ProviderUnavailableError
    from caelus.types import ChatMessage, Role

    mock_ollama = MagicMock()
    mock_openrouter = MagicMock()

    async def ollama_failing_stream(*args, **kwargs):
        raise ProviderUnavailableError("Local Ollama connection refused")
        yield  # unreachable

    mock_ollama.stream_chat = ollama_failing_stream
    mock_openrouter.stream_chat = AsyncMock()

    gateway = ModelGateway(
        ollama_provider=mock_ollama,
        openrouter_provider=mock_openrouter,
        policy=RoutingPolicy.LOCAL_ONLY,
    )

    messages = [ChatMessage(role=Role.USER, content="Hello")]
    with pytest.raises(ProviderUnavailableError, match="Local Ollama connection refused"):
        async for _ in gateway.stream_chat(messages):
            pass

    assert not mock_openrouter.stream_chat.called


@pytest.mark.asyncio
async def test_explicit_cloud_fallback_when_authorized():
    """Explicit fallback authorized via AUTO_FALLBACK falls over to OpenRouter."""
    from unittest.mock import MagicMock
    from caelus.gateway.router import ModelGateway, RoutingPolicy
    from caelus.protocols import ProviderUnavailableError
    from caelus.types import ChatMessage, Role, ChatChunk

    mock_ollama = MagicMock()
    mock_openrouter = MagicMock()

    async def ollama_failing_stream(*args, **kwargs):
        raise ProviderUnavailableError("Local Ollama connection refused")
        yield

    async def openrouter_stream(*args, **kwargs):
        yield ChatChunk(text_delta="Cloud fallback response")

    mock_ollama.stream_chat = ollama_failing_stream
    mock_openrouter.stream_chat = openrouter_stream

    fallback_notices = []
    gateway = ModelGateway(
        ollama_provider=mock_ollama,
        openrouter_provider=mock_openrouter,
        policy=RoutingPolicy.AUTO_FALLBACK,
        on_fallback=lambda msg, exc: fallback_notices.append(msg),
    )

    messages = [ChatMessage(role=Role.USER, content="Hello")]
    chunks = []
    async for chunk in gateway.stream_chat(messages):
        chunks.append(chunk.text_delta)

    full_response = "".join(chunks)
    assert "Cloud fallback response" in full_response
    assert "Failing over to cloud provider" in full_response
    assert len(fallback_notices) == 1
    assert "Local Ollama failed" in fallback_notices[0]


@pytest.mark.asyncio
async def test_warning_displayed_when_fallback_enabled(monkeypatch, tmp_path):
    """Notice must be printed to console when --allow-cloud-fallback is enabled."""
    import argparse
    from unittest.mock import MagicMock, AsyncMock
    import caelus.cli
    from rich.panel import Panel

    printed_objects = []
    mock_console = MagicMock()
    def mock_print(*args, **kwargs):
        printed_objects.extend(args)
    mock_console.print = mock_print

    monkeypatch.setattr(caelus.cli, "Console", lambda: mock_console)
    mock_cfg = MagicMock()
    mock_cfg.memory = None
    mock_cfg.workspace_root = tmp_path
    mock_cfg.data_dir = tmp_path
    mock_cfg.local_model = "llama3.2:3b"
    mock_cfg.fallback_model = "google/gemini-2.5-flash"
    mock_cfg.ollama_url = "http://localhost:11434"
    mock_cfg.timeout_seconds = 30
    monkeypatch.setattr(caelus.cli, "get_config", lambda: mock_cfg)
    monkeypatch.setattr(caelus.cli, "OllamaProvider", MagicMock())
    monkeypatch.setattr(caelus.cli, "OpenRouterProvider", MagicMock())
    monkeypatch.setattr(caelus.cli, "ModelGateway", MagicMock())

    mock_repl = MagicMock()
    mock_repl.run = AsyncMock()
    monkeypatch.setattr(caelus.cli, "CaelusREPL", lambda *args, **kwargs: mock_repl)
    mock_client = MagicMock()
    monkeypatch.setattr(caelus.cli, "NamedPipeClient", lambda *args, **kwargs: mock_client)

    args = argparse.Namespace(
        model=None,
        fallback=None,
        offline=False,
        cloud=False,
        allow_cloud_fallback=True,
        voice=False,
        prompt=None,
    )
    await caelus.cli.async_main(args)

    panels = [p for p in printed_objects if isinstance(p, Panel)]
    assert len(panels) >= 1
    panel_title = str(panels[0].title)
    panel_renderable = str(panels[0].renderable)
    assert "Privacy Notice" in panel_title or "WARNING" in panel_renderable


@pytest.mark.asyncio
async def test_cli_local_unavailable_diagnostic():
    """Verify clear diagnostic is printed when local Ollama is down under LOCAL_ONLY."""
    from unittest.mock import MagicMock
    from caelus.cli import CaelusREPL
    from caelus.gateway.router import RoutingPolicy
    from caelus.protocols import ProviderUnavailableError

    printed = []
    mock_console = MagicMock()
    mock_console.print = lambda *args, **kwargs: printed.extend(str(a) for a in args)

    mock_gateway = MagicMock()
    mock_gateway.policy = RoutingPolicy.LOCAL_ONLY
    mock_orch = MagicMock()

    async def failing_run_turn(*args, **kwargs):
        raise ProviderUnavailableError("Ollama connection error: Connection refused")
        yield

    mock_orch.run_turn = failing_run_turn

    repl = CaelusREPL(
        gateway=mock_gateway,
        console=mock_console,
        orchestrator=mock_orch,
    )
    await repl.execute_turn("Test query")

    output = " ".join(printed)
    assert "Local Provider Unavailable" in output
    assert "LOCAL_ONLY" in output
    assert "--allow-cloud-fallback" in output


def test_gui_enforces_local_only_policy():
    """Ensure headless CaelusApp unconditionally enforces RoutingPolicy.LOCAL_ONLY."""
    from unittest.mock import MagicMock
    from caelus.app import CaelusApp
    from caelus.gateway.router import RoutingPolicy

    mock_gateway = MagicMock()
    app = CaelusApp(gateway=mock_gateway)
    assert app.gateway.policy == RoutingPolicy.LOCAL_ONLY


@pytest.mark.asyncio
async def test_cli_repl_executes_tool_via_firewall(monkeypatch):
    """CLI-01: Ensure CaelusREPL passes tools, executes via ExecutionFirewall, and updates history."""
    from rich.console import Console
    from caelus.cli import CaelusREPL
    from caelus.types import ChatChunk, ToolCall, Role
    from caelus.security.firewall import ExecutionFirewall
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

    repl = CaelusREPL(gateway=mock_gateway, console=console, firewall=mock_firewall)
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


@pytest.mark.asyncio
async def test_cli_repl_async_input_reading(monkeypatch):
    """Ensure CaelusREPL.run() uses loop.run_in_executor with sys.stdin.readline."""
    import asyncio
    import sys
    from rich.console import Console
    from caelus.cli import CaelusREPL
    from unittest.mock import MagicMock

    mock_gateway = MagicMock()
    mock_firewall = MagicMock()
    mock_firewall.approval_manager = MagicMock()
    console = Console(record=True)
    repl = CaelusREPL(gateway=mock_gateway, console=console, firewall=mock_firewall)

    loop = asyncio.get_running_loop()
    readline_calls = 0

    async def mock_run_in_executor(executor, func, *args):
        nonlocal readline_calls
        assert executor is None
        assert func == sys.stdin.readline
        readline_calls += 1
        return "/exit\n"

    monkeypatch.setattr(loop, "run_in_executor", mock_run_in_executor)

    await repl.run()
    assert readline_calls == 1


@pytest.mark.asyncio
async def test_cli_approval_handler_non_interactive_tty(monkeypatch):
    """Ensure cli_approval_handler rejects immediately when sys.stdin is not a TTY."""
    import sys
    from rich.console import Console
    from caelus.cli import CaelusREPL
    from caelus.security.approval_manager import ApprovalRequest, ApprovalManager
    from caelus.security.tool_registry import PermissionTier
    from unittest.mock import MagicMock

    mock_gateway = MagicMock()
    appr_mgr = ApprovalManager()
    mock_firewall = MagicMock()
    mock_firewall.approval_manager = appr_mgr

    console = Console(record=True)
    _ = CaelusREPL(gateway=mock_gateway, console=console, firewall=mock_firewall)

    # Force non-interactive stdin
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)

    req = ApprovalRequest(
        request_id="req-999",
        tool_name="delete_database",
        arguments={"path": "/data"},
        canonical_argument_hash="",
        tier=PermissionTier.TIER_3_HIGH_IMPACT,
        reason="Dangerous file deletion",
    )

    assert appr_mgr.handler is not None
    resp = await appr_mgr.handler(req)

    assert resp.approved is False
    assert resp.reason == "Non-interactive terminal: approval unavailable"
    assert resp.request_id == "req-999"


@pytest.mark.asyncio
async def test_cli_approval_handler_timeout(monkeypatch):
    """Ensure cli_approval_handler rejects when user input times out."""
    import asyncio
    import sys
    from rich.console import Console
    from caelus.cli import CaelusREPL
    from caelus.security.approval_manager import ApprovalRequest, ApprovalManager
    from caelus.security.tool_registry import PermissionTier
    from unittest.mock import MagicMock

    mock_gateway = MagicMock()
    appr_mgr = ApprovalManager()
    mock_firewall = MagicMock()
    mock_firewall.approval_manager = appr_mgr

    console = Console(record=True)
    _ = CaelusREPL(gateway=mock_gateway, console=console, firewall=mock_firewall)

    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    async def hanging_wait_for(fut, timeout):
        raise asyncio.TimeoutError()

    monkeypatch.setattr(asyncio, "wait_for", hanging_wait_for)

    req = ApprovalRequest(
        request_id="req-timeout",
        tool_name="shell_command",
        arguments={"command": "rm -rf /"},
        canonical_argument_hash="",
        tier=PermissionTier.TIER_3_HIGH_IMPACT,
        reason="Shell execution",
    )

    resp = await appr_mgr.handler(req)
    assert resp.approved is False
    assert "Approval timed out" in resp.reason


@pytest.mark.asyncio
async def test_single_prompt_tool_execution_loop(monkeypatch):
    """Ensure multi-turn tool execution loop runs via firewall."""
    from unittest.mock import MagicMock, AsyncMock
    import caelus.cli
    from caelus.types import ChatChunk, ToolCall

    mock_gateway = MagicMock()
    mock_firewall = MagicMock()
    mock_firewall.get_tool_definitions.return_value = [{"name": "read_file"}]
    mock_firewall.execute_tool = AsyncMock(return_value="secret prompt content")

    call_count = 0
    async def mock_stream_chat(history, tools=None):
        nonlocal call_count
        call_count += 1
        assert tools == [{"name": "read_file"}]
        if call_count == 1:
            yield ChatChunk(tool_call_delta=ToolCall(id="c1", name="read_file", arguments='{"path": "file.txt"}'))
        else:
            yield ChatChunk(text_delta="Read output: secret prompt content", finish_reason="stop")

    mock_gateway.stream_chat = mock_stream_chat
    repl = caelus.cli.CaelusREPL(gateway=mock_gateway, firewall=mock_firewall)
    await repl.execute_turn("Read file.txt")

    mock_firewall.execute_tool.assert_called_once_with(
        tool_name="read_file",
        arguments={"path": "file.txt"},
    )


@pytest.mark.asyncio
async def test_cli_repl_with_compactor_wired():
    """Ensure CaelusREPL invokes compactor during conversation turns."""
    from rich.console import Console
    from caelus.cli import CaelusREPL
    from caelus.types import ChatChunk
    from unittest.mock import MagicMock, AsyncMock

    mock_gateway = MagicMock()
    mock_firewall = MagicMock()
    mock_firewall.approval_manager = MagicMock()
    mock_firewall.get_tool_definitions.return_value = []

    async def mock_stream_chat(history, tools=None):
        yield ChatChunk(text_delta="Response from model")

    mock_gateway.stream_chat = mock_stream_chat
    console = Console(record=True)

    mock_compactor = MagicMock()
    mock_compactor.compact = AsyncMock(side_effect=lambda hist: (hist, 0))

    repl = CaelusREPL(
        gateway=mock_gateway,
        console=console,
        firewall=mock_firewall,
        compactor=mock_compactor,
    )

    await repl.execute_turn("Test input message")

    mock_compactor.compact.assert_called_once()
    compacted_arg = mock_compactor.compact.call_args[0][0]
    assert len(compacted_arg) == 1
    assert compacted_arg[0].content == "Test input message"


@pytest.mark.asyncio
async def test_async_main_wires_ipc_client(monkeypatch):
    """Ensure async_main initializes NamedPipeClient and wires to CaelusREPL."""
    import caelus.cli
    from unittest.mock import MagicMock, AsyncMock

    mock_repl = MagicMock()
    mock_repl.run = AsyncMock()
    mock_repl_cls = MagicMock(return_value=mock_repl)

    monkeypatch.setattr(caelus.cli, "CaelusREPL", mock_repl_cls)
    mock_client = MagicMock()
    monkeypatch.setattr(caelus.cli, "NamedPipeClient", lambda *args, **kwargs: mock_client)

    parser = caelus.cli.create_parser()
    args = parser.parse_args([])

    await caelus.cli.async_main(args)

    assert mock_repl_cls.called
    kwargs = mock_repl_cls.call_args[1]
    assert "client" in kwargs
    assert kwargs["client"] is mock_client


def test_cli_repl_welcome_banner_includes_plan_command():
    """Ensure welcome banner lists /plan <objective> command."""
    from rich.console import Console
    from caelus.cli import CaelusREPL
    from unittest.mock import MagicMock

    console = Console(record=True)
    gateway = MagicMock()
    gateway.ollama.model = "test-ollama"
    gateway.openrouter.model = "test-openrouter"
    gateway.policy.value = "auto_fallback"

    repl = CaelusREPL(gateway=gateway, console=console)
    repl.print_welcome()

    output = console.export_text()
    assert "/plan <objective>" in output


@pytest.mark.asyncio
async def test_cli_async_main_prompt_with_plan_command(monkeypatch, tmp_path):
    """Ensure async_main with --prompt '/plan ...' executes plan workflow directly."""
    import caelus.cli
    from unittest.mock import MagicMock, AsyncMock

    mock_repl = MagicMock()
    mock_repl.execute_plan_command = AsyncMock()
    mock_repl_cls = MagicMock(return_value=mock_repl)

    monkeypatch.setattr(caelus.cli, "CaelusREPL", mock_repl_cls)
    mock_client = MagicMock()
    monkeypatch.setattr(caelus.cli, "NamedPipeClient", lambda *args, **kwargs: mock_client)

    parser = caelus.cli.create_parser()
    args = parser.parse_args(["--prompt", "/plan Build test pipeline"])

    await caelus.cli.async_main(args)

    mock_repl.execute_plan_command.assert_called_once_with("/plan Build test pipeline")


# ==============================================================================
# WP-M1-05: Pure IPC Client Unit Tests
# ==============================================================================


@pytest.mark.asyncio
async def test_cli_daemon_unreachable_exits_code_1_with_actionable_message(monkeypatch):
    """When daemon is unreachable, CLI exits with code 1 and actionable diagnostic without traceback."""
    import caelus.cli
    from caelus.ipc.client import PipeConnectionError
    from unittest.mock import MagicMock

    mock_client = MagicMock()
    mock_client.connect.side_effect = PipeConnectionError(
        "Error: Caelus daemon is not running. Start with 'caelus daemon start' or launch Caelus Desktop."
    )
    monkeypatch.setattr(caelus.cli, "NamedPipeClient", lambda *args, **kwargs: mock_client)

    parser = caelus.cli.create_parser()
    args = parser.parse_args(["--prompt", "Hello"])

    with pytest.raises(SystemExit) as exc_info:
        await caelus.cli.async_main(args)

    assert exc_info.value.code == 1


@pytest.mark.asyncio
async def test_cli_streams_prompt_over_ipc(monkeypatch):
    """Running CLI with a prompt streams token deltas from IPC client to console."""
    import caelus.cli
    from unittest.mock import MagicMock

    mock_client = MagicMock()
    mock_client.stream_turn.return_value = ["Hello", " world", " from", " IPC!"]
    monkeypatch.setattr(caelus.cli, "NamedPipeClient", lambda *args, **kwargs: mock_client)

    printed_tokens = []
    mock_console = MagicMock()
    mock_console.print = lambda *a, **kw: printed_tokens.extend(a)
    monkeypatch.setattr(caelus.cli, "Console", lambda: mock_console)

    parser = caelus.cli.create_parser()
    args = parser.parse_args(["--prompt", "Hello"])

    await caelus.cli.async_main(args)

    assert "".join(str(t) for t in printed_tokens) == "Hello world from IPC!"
    mock_client.stream_turn.assert_called_once_with(
        prompt="Hello",
        session_id="cli-default",
        routing_policy=None,
        allow_cloud_fallback=False,
    )


@pytest.mark.asyncio
async def test_cli_routing_flags_forwarded_to_ipc(monkeypatch):
    """CLI routing options (--cloud, --allow-cloud-fallback) are forwarded to IPC daemon."""
    import caelus.cli
    from unittest.mock import MagicMock

    mock_client = MagicMock()
    mock_client.stream_turn.return_value = ["response"]
    monkeypatch.setattr(caelus.cli, "NamedPipeClient", lambda *args, **kwargs: mock_client)

    # 1. Cloud mode
    parser = caelus.cli.create_parser()
    args_cloud = parser.parse_args(["--cloud", "--prompt", "Cloud query"])
    await caelus.cli.async_main(args_cloud)
    mock_client.stream_turn.assert_called_with(
        prompt="Cloud query",
        session_id="cli-default",
        routing_policy="cloud_only",
        allow_cloud_fallback=False,
    )

    # 2. Allow cloud fallback mode
    args_fallback = parser.parse_args(["--allow-cloud-fallback", "--prompt", "Fallback query"])
    await caelus.cli.async_main(args_fallback)
    mock_client.stream_turn.assert_called_with(
        prompt="Fallback query",
        session_id="cli-default",
        routing_policy="auto_fallback",
        allow_cloud_fallback=True,
    )



@pytest.mark.asyncio
async def test_cli_repl_plan_approval_handler_auto_approve():
    """Ensure cli_approval_handler auto-approves when _auto_approve is set."""
    from rich.console import Console
    from caelus.cli import CaelusREPL
    from caelus.security.approval_manager import ApprovalManager, ApprovalRequest
    from caelus.security.tool_registry import PermissionTier
    from unittest.mock import MagicMock

    gateway = MagicMock()
    appr_mgr = ApprovalManager()
    firewall = MagicMock()
    firewall.approval_manager = appr_mgr
    console = Console(record=True)

    repl = CaelusREPL(gateway=gateway, console=console, firewall=firewall)
    repl._auto_approve = True

    req = ApprovalRequest(
        request_id="req-auto",
        tool_name="write_file",
        arguments={"path": "test.txt"},
        canonical_argument_hash="",
        tier=PermissionTier.TIER_2_MUTATION,
        reason="Writing file in automated mode",
    )

    resp = await appr_mgr.handler(req)
    assert resp.approved is True
    assert "Auto-approved" in resp.reason


@pytest.mark.asyncio
async def test_cli_daemon_stop_calls_named_pipe_client_call(monkeypatch):
    """Ensure `caelus daemon stop` calls NamedPipeClient.call('caelus.stop', {})."""
    import caelus.cli
    from io import StringIO
    from rich.console import Console
    from unittest.mock import MagicMock

    mock_client = MagicMock()
    mock_client.call.return_value = {"status": "stopping"}
    monkeypatch.setattr(caelus.cli, "NamedPipeClient", lambda *args, **kwargs: mock_client)

    buf = StringIO()
    code = await caelus.cli.handle_daemon_command(["stop"], console=Console(file=buf))
    assert code == 0
    mock_client.connect.assert_called_once()
    mock_client.call.assert_called_once_with("caelus.stop", {})
    mock_client.close.assert_called_once()


@pytest.mark.asyncio
async def test_cli_daemon_help():
    """Ensure `caelus daemon --help` exits 0 with usage instructions."""
    import caelus.cli
    from io import StringIO
    from rich.console import Console

    buf = StringIO()
    code = await caelus.cli.handle_daemon_command(["--help"], console=Console(file=buf))
    assert code == 0
    assert "Usage: caelus daemon" in buf.getvalue()



