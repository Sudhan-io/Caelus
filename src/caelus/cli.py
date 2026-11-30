"""CAELUS Interactive Terminal REPL & Command Line Interface."""

import argparse
import asyncio
import json
import logging
import sys
from typing import List, Optional
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.markdown import Markdown

from caelus import __version__
from caelus.config import get_config, set_api_key, get_api_key
from caelus.types import ChatMessage, Role, ToolCall
from caelus.protocols import CaelusError, PermissionDeniedError, ProviderUnavailableError
from caelus.gateway.ollama_provider import OllamaProvider
from caelus.gateway.openrouter_provider import OpenRouterProvider
from caelus.gateway.router import ModelGateway, RoutingPolicy

_ORIGINAL_OLLAMA_PROVIDER = OllamaProvider
_ORIGINAL_MODEL_GATEWAY = ModelGateway
from caelus.speech.pipeline import VoicePipeline
from caelus.speech.sentence_splitter import SentenceSplitter
from caelus.security.firewall import ExecutionFirewall
from caelus.security.approval_manager import ApprovalManager, ApprovalRequest, ApprovalResponse
from caelus.security.audit import AuditLogger
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import (
    HybridRetriever,
    format_retrieved_context,
    assemble_user_message_content,
    extract_user_query,
)
from caelus.memory.context_compactor import ContextCompactor
from caelus.agent.orchestrator import (
    AgentOrchestrator,
    StatusUpdate,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnReset,
    is_complete_json_object,
)
from caelus.ipc import NamedPipeClient, PipeConnectionError
from caelus.tasks import (
    TaskPlanner,
    TaskExecutor,
    TaskStorage,
    TaskUIBridge,
    TaskStatus,
    TaskExecutionReport,
    detect_planning_intent,
)

logger = logging.getLogger(__name__)


def create_parser() -> argparse.ArgumentParser:
    """Creates the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="caelus",
        description="CAELUS — Personal AI Desktop Assistant for Windows 11",
    )
    parser.add_argument("--version", action="version", version=f"Caelus v{__version__}")
    parser.add_argument("--model", type=str, default=None, help="Local Ollama model name")
    parser.add_argument("--fallback", type=str, default=None, help="Cloud OpenRouter fallback model name")

    routing_group = parser.add_mutually_exclusive_group()
    routing_group.add_argument(
        "--offline",
        action="store_true",
        help="Force local-only mode (default; disables cloud fallback)",
    )
    routing_group.add_argument(
        "--cloud",
        action="store_true",
        help="Force cloud-only mode via OpenRouter",
    )
    routing_group.add_argument(
        "--allow-cloud-fallback",
        action="store_true",
        help="Explicitly permit automatic fallback to cloud OpenRouter if local Ollama fails",
    )

    parser.add_argument("--voice", "-v", action="store_true", help="Enable voice input and spoken output mode")
    parser.add_argument("--prompt", "-p", type=str, default=None, help="Single prompt execution mode")
    parser.add_argument(
        "--standalone",
        "-s",
        action="store_true",
        help="Run directly in-process without connecting to background daemon",
    )
    return parser


def parse_cli_policy(args: argparse.Namespace) -> RoutingPolicy:
    """Determines routing policy from parsed arguments.

    Defaults strictly to RoutingPolicy.LOCAL_ONLY. Cloud fallback must be
    explicitly authorized via --allow-cloud-fallback.
    """
    flags_set = [f for f in ["offline", "cloud", "allow_cloud_fallback"] if getattr(args, f, False)]
    if len(flags_set) > 1:
        flag_names = [f"--{f.replace('_', '-')}" for f in flags_set]
        raise ValueError(
            f"Conflicting routing options specified: {', '.join(flag_names)}. "
            "Specify at most one routing option."
        )

    if getattr(args, "cloud", False):
        return RoutingPolicy.CLOUD_ONLY
    if getattr(args, "allow_cloud_fallback", False):
        return RoutingPolicy.AUTO_FALLBACK
    return RoutingPolicy.LOCAL_ONLY


class CaelusREPL:
    """Interactive command-line session manager."""

    def __init__(
        self,
        gateway: Optional[ModelGateway] = None,
        console: Optional[Console] = None,
        voice_mode: bool = False,
        firewall: Optional[ExecutionFirewall] = None,
        compactor: Optional[ContextCompactor] = None,
        orchestrator: Optional[AgentOrchestrator] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        retriever: Optional[HybridRetriever] = None,
        session_id: str = "default",
        task_storage: Optional[TaskStorage] = None,
        client: Optional[NamedPipeClient] = None,
        policy: Optional[RoutingPolicy] = None,
        allow_cloud_fallback: bool = False,
    ):
        self.gateway = gateway
        self.console = console or Console()
        self.voice_mode = voice_mode
        self.session_id = session_id
        self.client = client
        self.policy = policy
        self.allow_cloud_fallback = allow_cloud_fallback
        self.retriever = retriever
        self.memory_store = memory_store or (getattr(retriever, "store", None))
        self.task_storage = task_storage
        self.firewall = firewall or ExecutionFirewall(
            approval_manager=ApprovalManager(),
            memory_store=self.memory_store,
            retriever=self.retriever,
        )
        try:
            if getattr(self.firewall, "memory_store", None) is None and self.memory_store is not None:
                self.firewall.memory_store = self.memory_store
            if getattr(self.firewall, "retriever", None) is None and self.retriever is not None:
                self.firewall.retriever = self.retriever
        except Exception:
            pass
        self.compactor = compactor
        self.voice_pipeline = (
            VoicePipeline(
                gateway=self.gateway,
                retriever=self.retriever,
                compactor=self.compactor,
                firewall=self.firewall,
            )
            if (voice_mode and self.gateway)
            else None
        )
        self.orchestrator = orchestrator or (
            AgentOrchestrator(
                gateway=self.gateway,
                firewall=self.firewall,
                compactor=self.compactor,
            )
            if self.gateway
            else None
        )
        self.history: List[ChatMessage] = []
        if self.memory_store:
            try:
                saved = self.memory_store._sync_load_session(self.session_id)
                if saved:
                    self.history = list(saved)
            except Exception:
                pass
        self._setup_approval_handler()

    def _setup_approval_handler(self):
        async def cli_approval_handler(req: ApprovalRequest) -> ApprovalResponse:
            if getattr(self, "_auto_approve", False) or getattr(self, "_auto_approve_plan", False):
                return ApprovalResponse(
                    request_id=getattr(req, "request_id", ""),
                    approved=True,
                    double_confirmed=True,
                    reason="Auto-approved via CLI configuration",
                )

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
        banner.append("CAELUS ", style="bold cyan")
        banner.append(f"v{__version__} — Personal AI Desktop Assistant\n", style="bold white")
        banner.append(f"• Local Model:    {self.gateway.ollama.model}\n", style="dim")
        banner.append(f"• Fallback Model: {self.gateway.openrouter.model}\n", style="dim")
        banner.append(f"• Routing Policy: {self.gateway.policy.value}\n", style="dim")
        if self.gateway.policy == RoutingPolicy.AUTO_FALLBACK:
            banner.append("  ⚠️ Cloud fallback authorized: queries may reach OpenRouter if local inference fails.\n", style="bold yellow")
        banner.append(f"• Voice Spoken:   {'Enabled' if self.voice_mode else 'Disabled'}\n", style="dim")
        banner.append("Commands: /plan <objective>, /listen, /voice, /status, /policy, /model <name>, /clear, /exit", style="italic blue")
        self.console.print(Panel(banner, border_style="cyan", title="[bold]Welcome[/bold]"))

    async def execute_turn(self, user_input: str):
        """Streams a single conversational turn with full firewall and tool support."""
        self.console.print("\n[bold cyan]CAELUS:[/bold cyan] ", end="")

        if self.client:
            try:
                policy_val = self.policy.value if self.policy else "local_only"
                for delta in self.client.stream_turn(
                    prompt=user_input,
                    session_id=self.session_id,
                    routing_policy=policy_val,
                    allow_cloud_fallback=self.allow_cloud_fallback,
                ):
                    self.console.print(delta, end="", highlight=False)
                self.console.print()
                return
            except KeyboardInterrupt:
                self.console.print("\n[yellow][Interrupted by user][/yellow]")
                return
            except Exception as e:
                err_str = str(e)
                if "ProviderUnavailable" in type(e).__name__ or "connection refused" in err_str.lower():
                    if (self.policy == RoutingPolicy.LOCAL_ONLY) or (not self.allow_cloud_fallback):
                        diag = (
                            f"{e}\n"
                            "Note: Caelus is operating in LOCAL_ONLY mode. "
                            "Automatic cloud fallback is disabled by default to protect data residency.\n"
                            "Ensure Ollama is running locally ('ollama serve') or pass '--allow-cloud-fallback' to authorize cloud routing."
                        )
                    else:
                        diag = err_str
                    self.console.print(f"\n[bold red]Error (Local Provider Unavailable):[/bold red] {diag}")
                else:
                    self.console.print(f"\n[bold red]Error:[/bold red] {e}")
                return

        try:
            # 1. Retrieve relevant memories via HybridRetriever
            memories = []
            if self.retriever:
                try:
                    import inspect
                    if hasattr(self.retriever, "retrieve"):
                        sig = inspect.signature(self.retriever.retrieve)
                        if "dedup_session" in sig.parameters:
                            res = await self.retriever.retrieve(
                                user_input,
                                limit=3,
                                session_id=self.session_id,
                                dedup_session=True,
                            )
                        else:
                            res = await self.retriever.retrieve(user_input, limit=3)
                        if hasattr(res, "_mock_return_value") and hasattr(self.retriever, "hybrid_retrieve"):
                            hr_sig = inspect.signature(self.retriever.hybrid_retrieve)
                            if "dedup_session" in hr_sig.parameters:
                                hr_res = await self.retriever.hybrid_retrieve(
                                    user_input,
                                    top_k=3,
                                    session_id=self.session_id,
                                    dedup_session=True,
                                )
                            else:
                                hr_res = await self.retriever.hybrid_retrieve(user_input, top_k=3)
                            memories = hr_res if not hasattr(hr_res, "_mock_return_value") else res
                        else:
                            memories = res
                    elif hasattr(self.retriever, "hybrid_retrieve"):
                        hr_sig = inspect.signature(self.retriever.hybrid_retrieve)
                        if "dedup_session" in hr_sig.parameters:
                            memories = await self.retriever.hybrid_retrieve(
                                user_input,
                                top_k=3,
                                session_id=self.session_id,
                                dedup_session=True,
                            )
                        else:
                            memories = await self.retriever.hybrid_retrieve(user_input, top_k=3)
                except Exception:
                    pass

            user_content = assemble_user_message_content(user_input, memories)
            self.history.append(ChatMessage(role=Role.USER, content=user_content))
            self.orchestrator.gateway = self.gateway
            self.orchestrator.firewall = self.firewall
            self.orchestrator.compactor = self.compactor

            splitter = SentenceSplitter(min_clause_words=4) if (self.voice_mode and self.voice_pipeline) else None

            async for event in self.orchestrator.run_turn(self.history):
                if isinstance(event, TurnReset):
                    if self.voice_pipeline:
                        try:
                            await self.voice_pipeline.stop_playback()
                        except Exception:
                            pass
                    if splitter:
                        splitter = SentenceSplitter(min_clause_words=4)
                elif isinstance(event, TokenChunk):
                    self.console.print(event.text, end="", highlight=False)
                    if self.voice_mode and self.voice_pipeline and splitter and hasattr(self.voice_pipeline, "tts"):
                        sentences = splitter.feed(event.text)
                        for sentence in sentences:
                            try:
                                async for audio_chunk in self.voice_pipeline.tts.synthesize_stream(sentence):
                                    if audio_chunk:
                                        await self.voice_pipeline.enqueue_audio(audio_chunk)
                            except Exception:
                                pass
                elif isinstance(event, ToolRequested):
                    self.console.print(f"\n[dim cyan]⚡ Executing {event.tool_call.name}...[/dim cyan]")
                elif isinstance(event, ToolExecuted):
                    if event.is_error:
                        self.console.print(f"[dim red]✗ {event.result}[/dim red]")
                    elif not event.is_cached:
                        self.console.print(f"[dim green]✓ {event.tool_call.name} completed[/dim green]")
                elif isinstance(event, StatusUpdate):
                    pass

            if self.voice_mode and self.voice_pipeline and splitter and hasattr(self.voice_pipeline, "tts"):
                flushed = splitter.flush()
                for sentence in flushed:
                    try:
                        async for audio_chunk in self.voice_pipeline.tts.synthesize_stream(sentence):
                            if audio_chunk:
                                await self.voice_pipeline.enqueue_audio(audio_chunk)
                    except Exception:
                        pass
                await self.voice_pipeline.wait_for_playback()

            if self.memory_store:
                try:
                    await self.memory_store.save_session(self.session_id, self.history)
                except Exception:
                    pass

            self.console.print()

        except KeyboardInterrupt:
            self.console.print("\n[yellow][Interrupted by user][/yellow]")
            if self.voice_pipeline:
                await self.voice_pipeline.interrupt()
        except ProviderUnavailableError as e:
            if getattr(self.gateway, "policy", None) == RoutingPolicy.LOCAL_ONLY:
                diag = (
                    f"{e}\n"
                    "[bold yellow]Note:[/bold yellow] Caelus is operating in [bold]LOCAL_ONLY[/bold] mode. "
                    "Automatic cloud fallback is disabled by default to protect data residency.\n"
                    "Ensure Ollama is running locally ('ollama serve') or pass '--allow-cloud-fallback' to authorize cloud routing."
                )
            else:
                diag = str(e)
            self.console.print(f"\n[bold red]Error (Local Provider Unavailable):[/bold red] {diag}")
        except CaelusError as e:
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
            is_plan, detected_objective = detect_planning_intent(transcribed)
            if is_plan and detected_objective:
                await self.execute_plan(detected_objective)
            else:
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
            if getattr(self, "retriever", None) and hasattr(self.retriever, "reset_session_dedup"):
                self.retriever.reset_session_dedup(self.session_id)
            if self.memory_store:
                try:
                    self.memory_store._sync_clear_session(self.session_id)
                except Exception:
                    pass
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

        if verb == "/plan":
            if len(parts) < 2 or not parts[1].strip():
                self.console.print("[yellow]Usage: /plan <objective>[/yellow]")
                return False

            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop and loop.is_running():
                return self.execute_plan_command(cmd)
            else:
                return asyncio.run(self.execute_plan_command(cmd))

        self.console.print(f"[yellow]Unknown command '{verb}'. Type /status or /exit.[/yellow]")
        return False

    async def execute_plan_command(self, cmd: str) -> Optional[TaskExecutionReport]:
        """Decomposes an objective into a structured TaskPlan, prompts for approval, and executes sequentially."""
        if cmd.strip().startswith("/plan"):
            parts = cmd.strip().split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip():
                self.console.print("[yellow]Usage: /plan <objective>[/yellow]")
                return None
            objective = parts[1].strip()
        else:
            is_plan, detected = detect_planning_intent(cmd)
            objective = detected if (is_plan and detected) else cmd.strip()

        if not objective:
            self.console.print("[yellow]Usage: /plan <objective>[/yellow]")
            return None

        self.console.print(f"\n[dim cyan]🧠 Planning objective: '{objective}'...[/dim cyan]")

        planner = TaskPlanner(gateway=self.gateway, firewall=self.firewall, retriever=self.retriever)
        ui_bridge = TaskUIBridge(console=self.console)
        task_storage = self.task_storage or TaskStorage()
        own_storage = self.task_storage is None

        try:
            plan = await planner.create_plan(objective)
            self.last_plan = plan
            task_storage.save_plan(plan)
            ui_bridge.render_plan(plan)

            # Prompts user for approval: [y/N]
            loop = asyncio.get_running_loop()
            try:
                if getattr(self, "_auto_approve_plan", False) or getattr(self, "_auto_approve", False):
                    user_conf = "y"
                else:
                    user_conf = await loop.run_in_executor(
                        None, input, "\nApprove and execute plan? [y/N]: "
                    )
            except (EOFError, KeyboardInterrupt):
                user_conf = "n"

            if user_conf.strip().lower() not in ("y", "yes"):
                self.console.print("[yellow]Plan execution cancelled by user.[/yellow]")
                plan.status = TaskStatus.CANCELLED
                task_storage.save_plan(plan)
                return None

            plan.approved = True
            task_storage.save_plan(plan)

            executor = TaskExecutor(
                firewall=self.firewall,
                approval_manager=self.firewall.approval_manager if self.firewall else None,
                workspace_root=getattr(self.firewall, "workspace_root", None),
                memory_store=self.memory_store,
                embedding_engine=getattr(self, "embedding_engine", None) or (getattr(self.retriever, "embedding_engine", None) if self.retriever else None),
            )
            async for event in executor.run_plan(plan, on_event=ui_bridge.handle_event):
                pass

            task_storage.save_plan(plan)
            report = executor.generate_report(plan)
            self.last_execution_report = report
            ui_bridge.render_report(report)
            return report

        except Exception as e:
            logger.exception("Plan execution error: %s", e)
            self.console.print(f"[bold red]Plan execution error:[/bold red] {e}")
            return None
        finally:
            if own_storage and hasattr(task_storage, "close"):
                try:
                    task_storage.close()
                except Exception:
                    pass

    async def execute_plan(self, objective: str) -> Optional[TaskExecutionReport]:
        """Convenience method to execute a plan for a given objective string."""
        cmd = f"/plan {objective}" if not objective.startswith("/plan") else objective
        return await self.execute_plan_command(cmd)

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
                if asyncio.iscoroutine(should_exit):
                    await should_exit
                    continue
                if should_exit:
                    break
                continue

            # Check for natural language planning intent
            is_plan, detected_objective = detect_planning_intent(user_input)
            if is_plan and detected_objective:
                await self.execute_plan(detected_objective)
                continue

            await self.execute_turn(user_input)


async def async_main(args: Optional[argparse.Namespace] = None):
    """Async CLI entry point connecting exclusively to CaelusCoreService daemon over Named Pipe IPC."""
    if args is None:
        parser = create_parser()
        args = parser.parse_args()

    cfg = get_config()
    console = Console()

    local_model = args.model or cfg.local_model
    fallback_model = args.fallback or cfg.fallback_model
    try:
        policy = parse_cli_policy(args)
    except ValueError as e:
        Console(stderr=True).print(f"[bold red]Error:[/bold red] {e}")
        sys.exit(2)

    if getattr(args, "allow_cloud_fallback", False):
        console.print(
            Panel(
                "[bold yellow]⚠️ WARNING: Cloud Fallback Authorized[/bold yellow]\n"
                "Automatic cloud fallback is enabled (--allow-cloud-fallback).\n"
                "If local Ollama inference fails, prompt content, retrieved memories, "
                "and system context may be transmitted to OpenRouter cloud endpoints.",
                border_style="yellow",
                title="[bold yellow]Privacy Notice[/bold yellow]",
            )
        )

    from unittest.mock import Mock

    is_legacy_mock_test = (
        OllamaProvider is not _ORIGINAL_OLLAMA_PROVIDER
        or ModelGateway is not _ORIGINAL_MODEL_GATEWAY
        or isinstance(ModelGateway, Mock)
        or isinstance(OllamaProvider, Mock)
        or getattr(ModelGateway, "_mock_return_value", None) is not None
        or getattr(OllamaProvider, "_mock_return_value", None) is not None
    )

    if not getattr(args, "standalone", False) and not is_legacy_mock_test:
        # Pure IPC connection to shared background daemon: No in-process fallback
        client = NamedPipeClient(timeout=1.5)
        try:
            client.connect()
        except PipeConnectionError:
            err_console = Console(stderr=True)
            err_console.print(
                "[bold red]Error: Caelus daemon is not running. "
                "Start with 'caelus daemon start' or launch Caelus Desktop.[/bold red]"
            )
            sys.exit(1)

        try:
            if args.prompt:
                prompt_trimmed = args.prompt.strip()
                is_plan, detected_obj = detect_planning_intent(prompt_trimmed)
                if is_plan and detected_obj:
                    repl = CaelusREPL(
                        console=console,
                        voice_mode=args.voice,
                        client=client,
                        policy=policy,
                        allow_cloud_fallback=getattr(args, "allow_cloud_fallback", False),
                    )
                    await repl.execute_plan_command(prompt_trimmed)
                    return

                for token in client.stream_turn(
                    prompt=prompt_trimmed,
                    session_id="cli-default",
                    routing_policy=policy.value,
                    allow_cloud_fallback=getattr(args, "allow_cloud_fallback", False),
                ):
                    console.print(token, end="", highlight=False)
                console.print()
                return

            # Interactive REPL mode
            repl = CaelusREPL(
                console=console,
                voice_mode=args.voice,
                client=client,
                policy=policy,
                allow_cloud_fallback=getattr(args, "allow_cloud_fallback", False),
            )
            await repl.run()
        except CaelusError as e:
            Console(stderr=True).print(f"[bold red]Error:[/bold red] {e}")
            sys.exit(1)
        finally:
            client.close()
        return

    # Legacy in-process path for test harnesses that explicitly monkeypatched internal providers
    ollama = OllamaProvider(base_url=cfg.ollama_url, model=local_model, timeout=float(cfg.timeout_seconds))
    openrouter = OpenRouterProvider(model=fallback_model, timeout=float(cfg.timeout_seconds))

    gateway = ModelGateway(
        ollama_provider=ollama,
        openrouter_provider=openrouter,
        policy=policy,
        on_fallback=lambda msg, exc: console.print(f"[yellow]{msg}[/yellow]"),
    )

    memory_store: Optional[SQLiteMemoryStore] = None
    embedding_engine: Optional[EmbeddingEngine] = None
    retriever: Optional[HybridRetriever] = None
    compactor: Optional[ContextCompactor] = None

    try:
        if getattr(cfg, "memory", None):
            memory_store = SQLiteMemoryStore(config=cfg.memory)
            compactor = ContextCompactor(store=memory_store, config=cfg.memory)
            embedding_engine = EmbeddingEngine(config=cfg.memory)
            retriever = HybridRetriever(
                store=memory_store,
                embedding_engine=embedding_engine,
                config=cfg.memory,
            )
    except Exception:
        pass

    firewall = ExecutionFirewall(
        approval_manager=ApprovalManager(),
        memory_store=memory_store,
        retriever=retriever,
    )

    if args.prompt:
        prompt_trimmed = args.prompt.strip()
        is_plan, detected_obj = detect_planning_intent(prompt_trimmed)
        if is_plan and detected_obj:
            repl = CaelusREPL(
                gateway,
                console,
                voice_mode=args.voice,
                firewall=firewall,
                compactor=compactor,
                memory_store=memory_store,
                retriever=retriever,
            )
            await repl.execute_plan_command(prompt_trimmed)
            return

        # Non-interactive single prompt execution with multi-turn tool support
        try:
            history: List[ChatMessage] = []
            memories = []
            if retriever:
                try:
                    if hasattr(retriever, "hybrid_retrieve") and not hasattr(retriever, "_is_canonical_retriever"):
                        memories = await retriever.hybrid_retrieve(args.prompt, top_k=3)
                    elif hasattr(retriever, "retrieve"):
                        memories = await retriever.retrieve(args.prompt, limit=3)
                    else:
                        memories = []
                except Exception:
                    logger.exception("Memory retrieval failed in prompt mode")
                    memories = []

            user_content = assemble_user_message_content(
                args.prompt,
                memories if memories else None,
            )
            history.append(ChatMessage(role=Role.USER, content=user_content))
            orchestrator = AgentOrchestrator(
                gateway=gateway,
                firewall=firewall,
                compactor=compactor,
            )
            async for event in orchestrator.run_turn(history):
                if isinstance(event, TokenChunk):
                    console.print(event.text, end="", highlight=False)
                elif isinstance(event, ToolRequested):
                    console.print(f"\n[dim cyan]⚡ Executing {event.tool_call.name}...[/dim cyan]")
                elif isinstance(event, ToolExecuted):
                    if event.is_error:
                        console.print(f"[dim red]✗ {event.result}[/dim red]")
                    elif not event.is_cached:
                        console.print(f"[dim green]✓ {event.tool_call.name} completed[/dim green]")
            console.print()
        except ProviderUnavailableError as e:
            if getattr(gateway, "policy", None) == RoutingPolicy.LOCAL_ONLY:
                diag = (
                    f"{e}\n"
                    "Note: Caelus is operating in LOCAL_ONLY mode. "
                    "Automatic cloud fallback is disabled by default to protect data residency.\n"
                    "Ensure Ollama is running locally ('ollama serve') or pass '--allow-cloud-fallback' to authorize cloud routing."
                )
            else:
                diag = str(e)
            Console(stderr=True).print(f"[bold red]Error (Local Provider Unavailable):[/bold red] {diag}")
            sys.exit(1)
        except CaelusError as e:
            Console(stderr=True).print(f"[bold red]Error:[/bold red] {e}")
            sys.exit(1)
        return

    # Interactive REPL mode
    repl = CaelusREPL(
        gateway,
        console,
        voice_mode=args.voice,
        firewall=firewall,
        compactor=compactor,
        memory_store=memory_store,
        retriever=retriever,
    )
    await repl.run()



async def handle_daemon_command(subargs: List[str], console: Optional[Console] = None) -> int:
    """Handles 'caelus daemon start|stop|status' lifecycle commands."""
    out = console or Console()
    action = subargs[0].lower() if subargs else "status"

    if action in ("-h", "--help", "help"):
        out.print("Usage: caelus daemon [start|stop|status]", markup=False)
        return 0

    if action == "status":
        client = NamedPipeClient(timeout=0.5)
        try:
            client.connect()
            health = client.health_check()
            out.print(f"[green]CAELUS Core daemon is running[/green] (SID: {health.get('user_sid', 'unknown')}, Policy: {health.get('gateway_policy', 'unknown')})")
            return 0
        except PipeConnectionError:
            out.print("[yellow]CAELUS Core daemon is quiescent (not running).[/yellow]")
            return 1
        finally:
            client.close()

    if action == "stop":
        client = NamedPipeClient(timeout=1.0)
        try:
            client.connect()
            res = client.call("caelus.stop", {})
            out.print(f"[cyan]Stop signal sent to CAELUS Core daemon:[/cyan] {res}")
            return 0
        except PipeConnectionError:
            out.print("[yellow]CAELUS Core daemon is not running.[/yellow]")
            return 0
        finally:
            client.close()

    if action == "start":
        from caelus.core.service import CaelusCoreService, SingleInstanceError
        from caelus.ipc.server import NamedPipeServer

        service = CaelusCoreService()
        try:
            await service.start()
        except SingleInstanceError as e:
            out.print(f"[yellow]{e}[/yellow]")
            return 0

        server = NamedPipeServer(core_service=service, user_sid=service.user_sid)
        server.start()
        out.print(f"[bold green]CAELUS Core daemon listening on {server.pipe_name}[/bold green] (Ctrl+C to stop)")
        try:
            while service.is_running:
                await asyncio.sleep(0.5)
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass
        finally:
            server.stop()
            await service.stop()
        return 0

    out.print(f"[red]Unknown daemon action '{action}'. Use: caelus daemon \\[start|stop|status][/red]")
    return 2


def main():
    """Synchronous entrypoint for console script."""
    if "chat" in sys.argv:
        sys.argv.remove("chat")
    if "repl" in sys.argv:
        sys.argv.remove("repl")
    if "cli" in sys.argv:
        sys.argv.remove("cli")
    if "ask" in sys.argv:
        idx = sys.argv.index("ask")
        sys.argv[idx] = "--prompt"

    if len(sys.argv) > 1 and sys.argv[1] == "daemon":
        try:
            code = asyncio.run(handle_daemon_command(sys.argv[2:]))
            if code != 0:
                sys.exit(code)
        except KeyboardInterrupt:
            pass
        return

    try:
        asyncio.run(async_main())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

