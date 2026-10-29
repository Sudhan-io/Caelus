"""SHAMU Interactive Terminal REPL & Command Line Interface."""

import argparse
import asyncio
import sys
from typing import List, Optional
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.markdown import Markdown

from shamu import __version__
from shamu.config import get_config, set_api_key, get_api_key
from shamu.types import ChatMessage, Role
from shamu.protocols import ShamuError
from shamu.gateway.ollama_provider import OllamaProvider
from shamu.gateway.openrouter_provider import OpenRouterProvider
from shamu.gateway.router import ModelGateway, RoutingPolicy
from shamu.speech.pipeline import VoicePipeline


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

    def __init__(self, gateway: ModelGateway, console: Console, voice_mode: bool = False):
        self.gateway = gateway
        self.console = console
        self.voice_mode = voice_mode
        self.voice_pipeline = VoicePipeline(gateway=self.gateway) if voice_mode else None
        self.history: List[ChatMessage] = []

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
        """Streams a single conversational turn."""
        self.console.print("\n[bold cyan]SHAMU:[/bold cyan] ", end="")

        try:
            if self.voice_mode and self.voice_pipeline:
                async for chunk_text in self.voice_pipeline.run_voice_turn(prompt=user_input, history=self.history):
                    self.console.print(chunk_text, end="", highlight=False)
            else:
                self.history.append(ChatMessage(role=Role.USER, content=user_input))
                response_chunks = []
                async for chunk in self.gateway.stream_chat(self.history):
                    if chunk.text_delta:
                        self.console.print(chunk.text_delta, end="", highlight=False)
                        response_chunks.append(chunk.text_delta)
                full_reply = "".join(response_chunks)
                if full_reply:
                    self.history.append(ChatMessage(role=Role.ASSISTANT, content=full_reply))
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
        self.print_welcome()
        while True:
            try:
                user_input = input("\nYou > ").strip()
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

    if args.prompt:
        # Non-interactive single prompt execution
        try:
            async for chunk in gateway.stream_chat([ChatMessage(role=Role.USER, content=args.prompt)]):
                if chunk.text_delta:
                    console.print(chunk.text_delta, end="", highlight=False)
            console.print()
        except ShamuError as e:
            console.print(f"[bold red]Error:[/bold red] {e}", file=sys.stderr)
            sys.exit(1)
        return

    # Interactive REPL mode
    repl = ShamuREPL(gateway, console, voice_mode=args.voice)
    await repl.run()


def main():
    """Synchronous entrypoint for console script."""
    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

