"""SHAMU Interactive Terminal REPL & Command Line Interface."""

import argparse
import asyncio
import json
import sys
from typing import List, Optional
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.markdown import Markdown

from shamu import __version__
from shamu.config import get_config, set_api_key, get_api_key
from shamu.types import ChatMessage, Role, ToolCall
from shamu.protocols import ShamuError, PermissionDeniedError
from shamu.gateway.ollama_provider import OllamaProvider
from shamu.gateway.openrouter_provider import OpenRouterProvider
from shamu.gateway.router import ModelGateway, RoutingPolicy
from shamu.speech.pipeline import VoicePipeline
from shamu.security.firewall import ExecutionFirewall
from shamu.security.approval_manager import ApprovalManager, ApprovalRequest, ApprovalResponse
from shamu.security.audit import AuditLogger
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.memory.context_compactor import ContextCompactor


def is_complete_json_object(s: str) -> bool:
    """Returns True if the string is a complete and valid JSON object."""
    try:
        val = json.loads(s)
        return isinstance(val, dict)
    except Exception:
        return False


def create_parser() -> argparse.ArgumentParser:
    """Creates the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="shamu",
        description="SHAMU — Personal AI Desktop Assistant for Windows 11",
    )
    parser.add_argument("--version", action="version", version=f"SHAMU v{__version__}")
    parser.add_argument("--model", type=str, default=None, help="Local Ollama model name")
    parser.add_argument("--fallback", type=str, default=None, help="Cloud OpenRouter fallback model name")
    parser.add_argument("--offline", action="store_true", help="Force local-only mode (disable cloud fallback)")
    parser.add_argument("--cloud", action="store_true", help="Force cloud-only mode via OpenRouter")
    parser.add_argument("--voice", "-v", action="store_true", help="Enable voice input and spoken output mode")
    parser.add_argument("--prompt", "-p", type=str, default=None, help="Single prompt execution mode")
    return parser


def parse_cli_policy(args: argparse.Namespace) -> RoutingPolicy:
    """Determines routing policy from parsed arguments."""
    if args.offline:
        return RoutingPolicy.LOCAL_ONLY
    if args.cloud:
        return RoutingPolicy.CLOUD_ONLY
    return RoutingPolicy.AUTO_FALLBACK


class ShamuREPL:
    """Interactive command-line session manager."""

    def __init__(
        self,
        gateway: ModelGateway,
        console: Console,
        voice_mode: bool = False,
        firewall: Optional[ExecutionFirewall] = None,
        compactor: Optional[ContextCompactor] = None,
    ):
        self.gateway = gateway
        self.console = console
        self.voice_mode = voice_mode
        self.voice_pipeline = VoicePipeline(gateway=self.gateway) if voice_mode else None
        self.firewall = firewall or ExecutionFirewall(approval_manager=ApprovalManager())
        self.compactor = compactor
        self.history: List[ChatMessage] = []
        self._setup_approval_handler()

    def _setup_approval_handler(self):
        async def cli_approval_handler(req: ApprovalRequest) -> ApprovalResponse:
            if not sys.stdin.isatty():
                return ApprovalResponse(
                    request_id=getattr(req, "request_id", ""),
                    approved=False,
                    reason="Non-interactive terminal: approval unavailable",
                )

            self.console.print(Panel(
                f"[bold yellow]⚠️ High-Risk Action Requested:[/bold yellow] [cyan]{req.tool_name}[/cyan]\n"
                f"[dim]Reason: {req.reason}[/dim]\n"
                f"Arguments:\n[dim]{json.dumps(req.arguments, indent=2)}[/dim]",
                title="[bold red]Security Approval Required[/bold red]",
                border_style="red",
            ))
            loop = asyncio.get_running_loop()
            if req.requires_double_confirmation:
                self.console.print("[bold red]This action requires double confirmation.[/bold red]")
                try:
                    user_conf = await asyncio.wait_for(
                        loop.run_in_executor(None, input, "Type 'CONFIRM' to authorize: "),
                        timeout=45.0,
                    )
                    if user_conf.strip() == "CONFIRM":
                        return ApprovalResponse(
                            request_id=getattr(req, "request_id", ""),
                            approved=True,
                            double_confirmed=True,
                            reason="Approved via CLI confirmation",
                        )
                    return ApprovalResponse(
                        request_id=getattr(req, "request_id", ""),
                        approved=False,
                        reason="Confirmation keyword not matched",
                    )
                except asyncio.TimeoutError:
                    return ApprovalResponse(
                        request_id=getattr(req, "request_id", ""),
                        approved=False,
                        reason="Approval timed out after 45s",
                    )
                except Exception:
                    return ApprovalResponse(
                        request_id=getattr(req, "request_id", ""),
                        approved=False,
                        reason="CLI input error",
                    )
            else:
                try:
                    user_conf = await asyncio.wait_for(
                        loop.run_in_executor(None, input, "Approve execution? [y/N]: "),
                        timeout=45.0,
                    )
                    approved = user_conf.strip().lower() in ("y", "yes")
                    return ApprovalResponse(
                        request_id=getattr(req, "request_id", ""),
                        approved=approved,
                        reason="Approved via CLI" if approved else "Rejected via CLI",
                    )
                except asyncio.TimeoutError:
                    return ApprovalResponse(
                        request_id=getattr(req, "request_id", ""),
                        approved=False,
                        reason="Approval timed out after 45s",
                    )
                except Exception:
                    return ApprovalResponse(
                        request_id=getattr(req, "request_id", ""),
                        approved=False,
                        reason="CLI input error",
                    )

        if self.firewall and self.firewall.approval_manager:
            self.firewall.approval_manager.register_handler(cli_approval_handler)

    def print_welcome(self):
        banner = Text()
        banner.append("SHAMU ", style="bold cyan")
        banner.append(f"v{__version__} — Personal AI Desktop Assistant\n", style="bold white")
        banner.append(f"• Local Model:    {self.gateway.ollama.model}\n", style="dim")
        banner.append(f"• Fallback Model: {self.gateway.openrouter.model}\n", style="dim")
        banner.append(f"• Routing Policy: {self.gateway.policy.value}\n", style="dim")
        banner.append(f"• Voice Spoken:   {'Enabled' if self.voice_mode else 'Disabled'}\n", style="dim")
        banner.append("Commands: /listen, /voice, /status, /policy, /model <name>, /clear, /exit", style="italic blue")
        self.console.print(Panel(banner, border_style="cyan", title="[bold]Welcome[/bold]"))

    async def execute_turn(self, user_input: str):
        """Streams a single conversational turn with full firewall and tool support."""
        self.console.print("\n[bold cyan]SHAMU:[/bold cyan] ", end="")

        try:
            if self.voice_mode and self.voice_pipeline:
                async for chunk_text in self.voice_pipeline.run_voice_turn(prompt=user_input, history=self.history):
                    self.console.print(chunk_text, end="", highlight=False)
            else:
                self.history.append(ChatMessage(role=Role.USER, content=user_input))
                if self.compactor:
                    try:
                        compacted, _ = await self.compactor.compact(self.history)
                        self.history = list(compacted)
                    except Exception:
                        pass
                tools = self.firewall.get_tool_definitions() if self.firewall else None
                max_turns = 5
                turns = 0

                while turns < max_turns:
                    turns += 1
                    completed_tool_calls: List[ToolCall] = []
                    current_streaming_call: Optional[ToolCall] = None
                    response_chunks: List[str] = []

                    async for chunk in self.gateway.stream_chat(self.history, tools=tools):
                        if chunk.reset_turn:
                            response_chunks.clear()
                            completed_tool_calls.clear()
                            current_streaming_call = None

                        if chunk.text_delta:
                            self.console.print(chunk.text_delta, end="", highlight=False)
                            response_chunks.append(chunk.text_delta)

                        if chunk.is_tool_call and chunk.tool_call_delta:
                            tc = chunk.tool_call_delta
                            if current_streaming_call is not None:
                                is_prev_complete = is_complete_json_object(current_streaming_call.arguments)
                                is_diff_id = bool(tc.id and current_streaming_call.id and tc.id != current_streaming_call.id)
                                is_diff_name = bool(tc.name and current_streaming_call.name and tc.name != current_streaming_call.name)
                                is_diff_distinct = is_prev_complete and not tc.arguments.startswith(current_streaming_call.arguments)

                                if is_diff_id or is_diff_name or is_diff_distinct or (is_prev_complete and tc.arguments == current_streaming_call.arguments):
                                    completed_tool_calls.append(current_streaming_call)
                                    current_streaming_call = tc.model_copy()
                                else:
                                    if tc.id and not current_streaming_call.id:
                                        current_streaming_call.id = tc.id
                                    if tc.name and not current_streaming_call.name:
                                        current_streaming_call.name = tc.name
                                    current_streaming_call.arguments = tc.arguments
                            else:
                                current_streaming_call = tc.model_copy()

                    if current_streaming_call is not None:
                        completed_tool_calls.append(current_streaming_call)
                        current_streaming_call = None

                    full_reply = "".join(response_chunks)

                    if not completed_tool_calls:
                        if full_reply:
                            self.history.append(ChatMessage(role=Role.ASSISTANT, content=full_reply))
                        break

                    # Record assistant message containing tool calls
                    self.history.append(
                        ChatMessage(
                            role=Role.ASSISTANT,
                            content=full_reply or None,
                            tool_calls=completed_tool_calls,
                        )
                    )

                    # Execute tool calls strictly through firewall
                    for tc in completed_tool_calls:
                        self.console.print(f"\n[dim cyan]⚡ Executing {tc.name}...[/dim cyan]")
                        try:
                            args = json.loads(tc.arguments) if tc.arguments else {}
                        except Exception:
                            args = {}

                        try:
                            tool_result = await self.firewall.execute_tool(
                                tool_name=tc.name,
                                arguments=args,
                            )
                            if hasattr(tool_result, "stdout") and hasattr(tool_result, "stderr"):
                                res_str = tool_result.stdout
                                if tool_result.stderr:
                                    res_str += f"\n[stderr]: {tool_result.stderr}"
                            else:
                                res_str = str(tool_result)
                            self.console.print(f"[dim green]✓ {tc.name} completed[/dim green]")
                        except PermissionDeniedError as pde:
                            res_str = f"Permission denied for tool '{tc.name}': {pde}"
                            self.console.print(f"[dim red]✗ {res_str}[/dim red]")
                        except Exception as ex:
                            res_str = f"Error executing tool '{tc.name}': {ex}"
                            self.console.print(f"[dim red]✗ {res_str}[/dim red]")

                        self.history.append(
                            ChatMessage(
                                role=Role.TOOL,
                                content=res_str,
                                name=tc.name,
                                tool_call_id=tc.id or None,
                            )
                        )
            self.console.print()

        except KeyboardInterrupt:
            self.console.print("\n[yellow][Interrupted by user][/yellow]")
            if self.voice_pipeline:
                await self.voice_pipeline.interrupt()
        except ShamuError as e:
            self.console.print(f"\n[bold red]Error:[/bold red] {e}")
        except Exception as e:
            self.console.print(f"\n[bold red]Unexpected Error:[/bold red] {e}")

    async def execute_voice_listen(self):
        """Listens from microphone and runs full voice turn."""
        if not self.voice_pipeline:
            self.voice_pipeline = VoicePipeline(gateway=self.gateway)

        self.console.print("\n[bold green][Listening... speak now][/bold green]")
        try:
            transcribed = await self.voice_pipeline.listen_and_transcribe()
            if not transcribed.strip():
                self.console.print("[dim][No speech detected][/dim]")
                return
            self.console.print(f"[bold cyan]You (Spoken):[/bold cyan] {transcribed}")
            await self.execute_turn(transcribed)
        except Exception as e:
            self.console.print(f"[red]Audio capture failed: {e}[/red]")

    def handle_slash_command(self, cmd: str) -> bool:
        """Processes slash commands. Returns True if REPL should exit."""
        parts = cmd.strip().split()
        verb = parts[0].lower()

        if verb in ("/exit", "/quit", "/q"):
            self.console.print("[dim]Goodbye![/dim]")
            return True

        if verb == "/clear":
            self.history.clear()
            self.console.print("[green]Conversation history cleared.[/green]")
            return False

        if verb == "/voice":
            self.voice_mode = not self.voice_mode
            if self.voice_mode and not self.voice_pipeline:
                self.voice_pipeline = VoicePipeline(gateway=self.gateway)
            self.console.print(f"[green]Voice spoken response: {'Enabled' if self.voice_mode else 'Disabled'}[/green]")
            return False

        if verb == "/status":
            status_text = (
                f"[bold]Active Configuration:[/bold]\n"
                f"• Policy:        {self.gateway.policy.value}\n"
                f"• Ollama Model:  {self.gateway.ollama.model} ({self.gateway.ollama.base_url})\n"
                f"• Cloud Model:   {self.gateway.openrouter.model}\n"
                f"• Voice Mode:    {'Enabled' if self.voice_mode else 'Disabled'}\n"
                f"• Turns in Mem:  {len(self.history)}\n"
                f"• Cloud Key Set: {'Yes' if get_api_key('openrouter') else 'No'}"
            )
            self.console.print(Panel(status_text, border_style="blue", title="Status"))
            return False

        if verb == "/model" and len(parts) > 1:
            new_model = parts[1]
            self.gateway.ollama.model = new_model
            self.console.print(f"[green]Local model updated to: {new_model}[/green]")
            return False

        if verb == "/key" and len(parts) > 2:
            service = parts[1]
            token = parts[2]
            set_api_key(service, token)
            self.console.print(f"[green]Stored key for '{service}' securely in Windows Credential Manager.[/green]")
            return False

        if verb == "/policy" and len(parts) > 1:
            val = parts[1].lower()
            if val in ("local", "local_only"):
                self.gateway.policy = RoutingPolicy.LOCAL_ONLY
            elif val in ("cloud", "cloud_only"):
                self.gateway.policy = RoutingPolicy.CLOUD_ONLY
            elif val in ("auto", "auto_fallback"):
                self.gateway.policy = RoutingPolicy.AUTO_FALLBACK
            else:
                self.console.print("[red]Unknown policy. Options: local, cloud, auto[/red]")
                return False
            self.console.print(f"[green]Policy switched to: {self.gateway.policy.value}[/green]")
            return False

        self.console.print(f"[yellow]Unknown command '{verb}'. Type /status or /exit.[/yellow]")
        return False

    async def run(self):
        """Starts the interactive prompt loop."""
        loop = asyncio.get_running_loop()
        self.print_welcome()
        while True:
            self.console.print("\nYou > ", end="")
            try:
                line = await loop.run_in_executor(None, sys.stdin.readline)
                if not line:
                    self.console.print("\n[dim]Session closed.[/dim]")
                    break
                user_input = line.strip()
            except (KeyboardInterrupt, EOFError):
                self.console.print("\n[dim]Session closed.[/dim]")
                break

            if not user_input:
                continue

            if user_input.startswith("/"):
                if user_input.strip() == "/listen":
                    await self.execute_voice_listen()
                    continue
                should_exit = self.handle_slash_command(user_input)
                if should_exit:
                    break
                continue

            await self.execute_turn(user_input)


async def async_main(args: Optional[argparse.Namespace] = None):
    """Async CLI entry point."""
    if args is None:
        parser = create_parser()
        args = parser.parse_args()

    cfg = get_config()
    console = Console()

    local_model = args.model or cfg.local_model
    fallback_model = args.fallback or cfg.fallback_model
    policy = parse_cli_policy(args)

    ollama = OllamaProvider(base_url=cfg.ollama_url, model=local_model, timeout=float(cfg.timeout_seconds))
    openrouter = OpenRouterProvider(model=fallback_model, timeout=float(cfg.timeout_seconds))

    gateway = ModelGateway(
        ollama_provider=ollama,
        openrouter_provider=openrouter,
        policy=policy,
        on_fallback=lambda msg, exc: console.print(f"[yellow]{msg}[/yellow]"),
    )

    firewall = ExecutionFirewall(approval_manager=ApprovalManager())

    try:
        memory_store = SQLiteMemoryStore(config=cfg.memory)
        compactor = ContextCompactor(store=memory_store, config=cfg.memory)
    except Exception:
        compactor = None

    if args.prompt:
        # Non-interactive single prompt execution with multi-turn tool support
        try:
            tools = firewall.get_tool_definitions() if firewall else None
            history: List[ChatMessage] = [ChatMessage(role=Role.USER, content=args.prompt)]
            if compactor:
                try:
                    compacted, _ = await compactor.compact(history)
                    history = list(compacted)
                except Exception:
                    pass

            max_turns = 5
            turns = 0

            while turns < max_turns:
                turns += 1
                completed_tool_calls: List[ToolCall] = []
                current_streaming_call: Optional[ToolCall] = None
                response_chunks: List[str] = []

                async for chunk in gateway.stream_chat(history, tools=tools):
                    if chunk.reset_turn:
                        response_chunks.clear()
                        completed_tool_calls.clear()
                        current_streaming_call = None

                    if chunk.text_delta:
                        console.print(chunk.text_delta, end="", highlight=False)
                        response_chunks.append(chunk.text_delta)

                    if chunk.is_tool_call and chunk.tool_call_delta:
                        tc = chunk.tool_call_delta
                        if current_streaming_call is not None:
                            is_prev_complete = is_complete_json_object(current_streaming_call.arguments)
                            is_diff_id = bool(tc.id and current_streaming_call.id and tc.id != current_streaming_call.id)
                            is_diff_name = bool(tc.name and current_streaming_call.name and tc.name != current_streaming_call.name)
                            is_diff_distinct = is_prev_complete and not tc.arguments.startswith(current_streaming_call.arguments)

                            if is_diff_id or is_diff_name or is_diff_distinct or (is_prev_complete and tc.arguments == current_streaming_call.arguments):
                                completed_tool_calls.append(current_streaming_call)
                                current_streaming_call = tc.model_copy()
                            else:
                                if tc.id and not current_streaming_call.id:
                                    current_streaming_call.id = tc.id
                                if tc.name and not current_streaming_call.name:
                                    current_streaming_call.name = tc.name
                                current_streaming_call.arguments = tc.arguments
                        else:
                            current_streaming_call = tc.model_copy()

                if current_streaming_call is not None:
                    completed_tool_calls.append(current_streaming_call)
                    current_streaming_call = None

                full_reply = "".join(response_chunks)

                if not completed_tool_calls:
                    if full_reply:
                        history.append(ChatMessage(role=Role.ASSISTANT, content=full_reply))
                    break

                # Record assistant message containing tool calls
                history.append(
                    ChatMessage(
                        role=Role.ASSISTANT,
                        content=full_reply or None,
                        tool_calls=completed_tool_calls,
                    )
                )

                # Execute tool calls strictly through firewall
                for tc in completed_tool_calls:
                    console.print(f"\n[dim cyan]⚡ Executing {tc.name}...[/dim cyan]")
                    try:
                        args_dict = json.loads(tc.arguments) if tc.arguments else {}
                    except Exception:
                        args_dict = {}

                    try:
                        tool_result = await firewall.execute_tool(
                            tool_name=tc.name,
                            arguments=args_dict,
                        )
                        if hasattr(tool_result, "stdout") and hasattr(tool_result, "stderr"):
                            res_str = tool_result.stdout
                            if tool_result.stderr:
                                res_str += f"\n[stderr]: {tool_result.stderr}"
                        else:
                            res_str = str(tool_result)
                        console.print(f"[dim green]✓ {tc.name} completed[/dim green]")
                    except PermissionDeniedError as pde:
                        res_str = f"Permission denied for tool '{tc.name}': {pde}"
                        console.print(f"[dim red]✗ {res_str}[/dim red]")
                    except Exception as ex:
                        res_str = f"Error executing tool '{tc.name}': {ex}"
                        console.print(f"[dim red]✗ {res_str}[/dim red]")

                    history.append(
                        ChatMessage(
                            role=Role.TOOL,
                            content=res_str,
                            name=tc.name,
                            tool_call_id=tc.id or None,
                        )
                    )
            console.print()
        except ShamuError as e:
            console.print(f"[bold red]Error:[/bold red] {e}", file=sys.stderr)
            sys.exit(1)
        return

    # Interactive REPL mode
    repl = ShamuREPL(
        gateway,
        console,
        voice_mode=args.voice,
        firewall=firewall,
        compactor=compactor,
    )
    await repl.run()


def main():
    """Synchronous entrypoint for console script."""
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

