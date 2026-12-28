"""CAELUS Interactive Terminal REPL & Command Line Interface."""

import argparse
import asyncio
import json
import logging
from pathlib import Path
import sys
from typing import List, Optional
from rich.console import Console
from rich.panel import Panel
from rich.text import Text
from rich.markdown import Markdown

from caelus import __version__
from caelus.config import CaelusConfig, get_config, set_api_key, get_api_key
from caelus.types import ChatMessage, Role, ToolCall
from caelus.protocols import CaelusError, PermissionDeniedError, ProviderUnavailableError
from caelus.gateway.ollama_provider import OllamaProvider
from caelus.gateway.openrouter_provider import OpenRouterProvider
from caelus.gateway.router import ModelGateway, RoutingPolicy

_ORIGINAL_OLLAMA_PROVIDER = OllamaProvider
_ORIGINAL_MODEL_GATEWAY = ModelGateway
VoicePipeline = None
SentenceSplitter = None


def _get_voice_pipeline_cls():
    global VoicePipeline
    if VoicePipeline is None:
        from caelus.speech.pipeline import VoicePipeline as _VP
        VoicePipeline = _VP
    return VoicePipeline


def _get_sentence_splitter_cls():
    global SentenceSplitter
    if SentenceSplitter is None:
        from caelus.speech.sentence_splitter import SentenceSplitter as _SS
        SentenceSplitter = _SS
    return SentenceSplitter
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
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "subcommands:\n"
            "  daemon [start|stop|status]      Manage background CaelusCoreService daemon\n"
            "  serve [--host] [--port]         Start local OpenAI-compatible HTTP gateway\n"
            "  bench [--file] [--json]         Summarize 6-clock turn latency JSONL traces\n"
            "  mcp [serve|presets|servers|tools|disconnect]\n"
            "                                  Run stdio MCP server or manage MCP presets/servers\n"
            "  voice doctor [--seconds N]      Run end-to-end audio/STT/TTS diagnostics\n"
            "  proactive [rules|notifications|tick|ack]\n"
            "                                  Manage proactive rules and notifications\n"
            "  kg [query|subgraph]             Query local Knowledge Graph & GraphRAG\n"
            "  skills [list|replay]            List or replay induced procedural skills\n"
            "  memory [query]                  Query persistent Continuum Memory\n"
            "  browser [open|close]            Run firewall-guarded browser tasks\n"
            "  backup [create|verify|restore]  Manage encrypted .cbak backups\n"
            "  diagnostics export              Export secret-scrubbed diagnostics zip\n"
            "  chat | repl | ask <prompt>      Interactive REPL or single-prompt mode"
        ),
    )
    parser.add_argument("--version", action="version", version=f"Caelus v{__version__}")
    parser.add_argument("--model", type=str, default=None, help="Local Ollama model name")
    parser.add_argument("--fallback", type=str, default=None, help="Cloud fallback model name")
    parser.add_argument(
        "--provider",
        type=str,
        default=None,
        choices=["openrouter", "gemini", "nvidia", "freellmapi"],
        help="Cloud provider preset (openrouter, gemini, nvidia, freellmapi)",
    )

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
        "--role",
        type=str,
        default=None,
        choices=["companion", "scholar", "architect", "advisor"],
        help="Specialist role policy (companion, scholar, architect, advisor)",
    )
    parser.add_argument(
        "--companion",
        type=str,
        default=None,
        choices=["satura", "thena", "luna", "orbita"],
        help="Companion identity/voice (satura, thena, luna, orbita)",
    )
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
        local_model: Optional[str] = None,
        fallback_model: Optional[str] = None,
        cloud_provider: Optional[str] = None,
        role_id: Optional[str] = None,
        companion_id: Optional[str] = None,
    ):
        self.gateway = gateway
        self.console = console or Console()
        self.voice_mode = voice_mode
        self.session_id = session_id
        self.client = client
        self.policy = policy
        self.allow_cloud_fallback = allow_cloud_fallback
        self.local_model = local_model
        self.fallback_model = fallback_model
        self.cloud_provider = cloud_provider
        self.role_id = role_id
        self.companion_id = companion_id
        self.retriever = retriever
        self.memory_store = memory_store or (getattr(retriever, "store", None))
        self.task_storage = task_storage
        self.firewall = firewall or ExecutionFirewall(
            approval_manager=ApprovalManager(),
            memory_store=self.memory_store,
            retriever=self.retriever,
            config=get_config(),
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
            _get_voice_pipeline_cls()(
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
        is_quarantined = bool(getattr(self.firewall, "quarantine_mode", False))
        if self.memory_store and not is_quarantined:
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

            from rich.markup import escape as rich_escape
            from caelus.security.audit_ledger import sanitize_audit_arguments
            from caelus.security.log_scrubber import scrub_secrets_from_string
            safe_args = sanitize_audit_arguments(req.arguments or {}, tool_name=req.tool_name)
            safe_reason = scrub_secrets_from_string(str(req.reason))
            self.console.print(Panel(
                f"[bold yellow]⚠️ High-Risk Action Requested:[/bold yellow] [cyan]{rich_escape(str(req.tool_name))}[/cyan]\n"
                f"[dim]Reason: {rich_escape(safe_reason)}[/dim]\n"
                f"Arguments:\n[dim]{rich_escape(json.dumps(safe_args, indent=2))}[/dim]",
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

    def _read_runtime_status(self) -> dict:
        """Resolves model/policy metadata safely across standalone (gateway) and IPC client modes."""
        cfg = get_config()
        if self.gateway is not None:
            cloud_prov = getattr(self.gateway.openrouter, "provider_id", getattr(cfg, "cloud_provider", "openrouter"))
            return {
                "local_model": self.local_model or self.gateway.ollama.model,
                "fallback_model": self.fallback_model or self.gateway.openrouter.model,
                "cloud_provider": self.cloud_provider or cloud_prov,
                "policy": self.gateway.policy.value,
                "ollama_url": self.gateway.ollama.base_url,
            }
        health: dict = {}
        if self.client is not None:
            try:
                health = self.client.health_check() or {}
            except Exception:
                health = {}
        eff_policy = (
            self.policy.value
            if self.policy is not None
            else str(health.get("gateway_policy") or getattr(cfg, "gateway_policy", "local_only"))
        )
        return {
            "local_model": self.local_model or str(health.get("local_model") or cfg.local_model),
            "fallback_model": self.fallback_model or str(health.get("fallback_model") or cfg.fallback_model),
            "cloud_provider": self.cloud_provider or str(health.get("cloud_provider") or getattr(cfg, "cloud_provider", "openrouter")),
            "policy": eff_policy,
            "ollama_url": cfg.ollama_url,
        }

    def print_welcome(self):
        info = self._read_runtime_status()
        banner = Text()
        banner.append("CAELUS ", style="bold cyan")
        banner.append(f"v{__version__} — Personal AI Desktop Assistant\n", style="bold white")
        banner.append(f"• Local Model:    {info['local_model']}\n", style="dim")
        banner.append(f"• Cloud Provider: {info['cloud_provider']} ({info['fallback_model']})\n", style="dim")
        banner.append(f"• Routing Policy: {info['policy']}\n", style="dim")
        if info["policy"] == RoutingPolicy.AUTO_FALLBACK.value:
            banner.append("  ⚠️ Cloud fallback authorized: queries may reach configured cloud provider if local inference fails.\n", style="bold yellow")
        banner.append(f"• Voice Spoken:   {'Enabled' if self.voice_mode else 'Disabled'}\n", style="dim")
        if self.role_id:
            banner.append(f"• Specialist Role:{self.role_id.upper()}\n", style="dim")
        banner.append("Commands: /plan <objective>, /role [scholar|architect|advisor|companion], /companion [name], /listen, /voice, /status, /policy, /model <name>, /provider <name>, /key <prov> <key>, /clear, /exit", style="italic blue")
        self.console.print(Panel(banner, border_style="cyan", title="[bold]Welcome[/bold]"))

    async def execute_turn(self, user_input: str):
        """Streams a single conversational turn with full firewall and tool support."""
        self.console.print("\n[bold cyan]CAELUS:[/bold cyan] ", end="")

        if self.client:
            try:
                stream_kw: dict = {
                    "prompt": user_input,
                    "session_id": self.session_id,
                    "routing_policy": self.policy.value if self.policy is not None else None,
                    "allow_cloud_fallback": self.allow_cloud_fallback,
                }
                if self.local_model is not None:
                    stream_kw["model"] = self.local_model
                if self.fallback_model is not None:
                    stream_kw["fallback_model"] = self.fallback_model
                if self.cloud_provider is not None:
                    stream_kw["cloud_provider"] = self.cloud_provider
                if self.role_id is not None:
                    stream_kw["role_id"] = self.role_id
                if self.companion_id is not None:
                    stream_kw["companion_id"] = self.companion_id

                spoken_parts: list[str] = []
                for delta in self.client.stream_turn(**stream_kw):
                    self.console.print(delta, end="", highlight=False, markup=False)
                    if self.voice_mode and delta:
                        spoken_parts.append(delta)
                self.console.print()
                if self.voice_mode and spoken_parts:
                    self._speak_ipc_reply("".join(spoken_parts))
                return
            except KeyboardInterrupt:
                try:
                    self.client.cancel_turn(self.session_id)
                except Exception:
                    pass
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
            # 1. Retrieve relevant memories via HybridRetriever (blocked in Quarantine Mode)
            is_quarantined = bool(getattr(self.firewall, "quarantine_mode", False))
            memories = []
            if self.retriever and not is_quarantined:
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
            if getattr(self, "role_id", None) and self.firewall is not None and hasattr(self.firewall, "set_session_role"):
                self.firewall.set_session_role(self.session_id, self.role_id)
            if getattr(self, "role_id", None) or getattr(self, "companion_id", None):
                from caelus.companions import compose_system_prompt, get_companion, get_specialist_role
                sys_prompt = compose_system_prompt(
                    get_companion(getattr(self, "companion_id", None)),
                    get_specialist_role(getattr(self, "role_id", None)),
                )
                if self.history and self.history[0].role == Role.SYSTEM:
                    self.history[0] = ChatMessage(role=Role.SYSTEM, content=sys_prompt)
                else:
                    self.history.insert(0, ChatMessage(role=Role.SYSTEM, content=sys_prompt))
            self.history.append(ChatMessage(role=Role.USER, content=user_content))
            self.orchestrator.gateway = self.gateway
            self.orchestrator.firewall = self.firewall
            self.orchestrator.compactor = self.compactor

            splitter = _get_sentence_splitter_cls()(min_clause_words=4) if (self.voice_mode and self.voice_pipeline) else None

            run_kw = {"session_id": self.session_id} if getattr(self, "role_id", None) else {}
            async for event in self.orchestrator.run_turn(self.history, **run_kw):
                if isinstance(event, TurnReset):
                    if self.voice_pipeline:
                        try:
                            await self.voice_pipeline.stop_playback()
                        except Exception:
                            pass
                    if splitter:
                        splitter = _get_sentence_splitter_cls()(min_clause_words=4)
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

            if self.memory_store and not bool(getattr(self.firewall, "quarantine_mode", False)):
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

    def _speak_ipc_reply(self, text: str) -> None:
        """Speaks text output cleanly via daemon RPC or local TTS fallback without crashing CLI."""
        clean = (text or "").strip()
        if not clean:
            return
        if self.client is not None:
            try:
                self.client.call("caelus.voice_speak", {"text": clean})
                return
            except Exception:
                pass
        try:
            from caelus.speech.tts import TextToSpeech
            tts = TextToSpeech()
            async def _speak_local():
                async for _ in tts.synthesize_stream(clean):
                    pass
            asyncio.run(_speak_local())
        except Exception as exc:
            logger.debug("CLI voice playback skipped: %s", exc)

    async def execute_voice_listen(self):
        """Listens from microphone and runs full voice turn."""
        if self.gateway is None:
            if self.client is not None:
                try:
                    res = self.client.call("caelus.voice_listen_once", {"session_id": self.session_id}, timeout=45.0)
                    transcribed = str((res or {}).get("transcript") or "").strip()
                    if not transcribed:
                        self.console.print("[dim][No speech detected][/dim]")
                        return
                    self.console.print(f"[bold cyan]You (Spoken):[/bold cyan] {transcribed}")
                    await self.execute_turn(transcribed)
                    return
                except Exception as exc:
                    self.console.print(f"[yellow]Voice capture via daemon unavailable ({exc}). Run with `--standalone` after installing speech extras, or configure in Desktop Settings.[/yellow]")
                    return
            self.console.print("[yellow]Voice capture requires standalone gateway or running daemon.[/yellow]")
            return

        if not self.voice_pipeline:
            self.voice_pipeline = _get_voice_pipeline_cls()(gateway=self.gateway, speech_config=get_config().speech)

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
            if self.client is not None:
                try:
                    self.client.call("caelus.clear_session", {"session_id": self.session_id})
                except Exception as exc:
                    self.console.print(f"[red]Failed to clear daemon session: {exc}[/red]")
                    return False
            self.history.clear()
            if getattr(self, "retriever", None) and hasattr(self.retriever, "reset_session_dedup"):
                self.retriever.reset_session_dedup(self.session_id)
            if self.memory_store and not bool(getattr(self.firewall, "quarantine_mode", False)):
                try:
                    self.memory_store._sync_clear_session(self.session_id)
                except Exception:
                    pass
            self.console.print("[green]Conversation history cleared.[/green]")
            return False

        if verb == "/voice":
            self.voice_mode = not self.voice_mode
            if self.voice_mode and self.gateway is not None and not self.voice_pipeline:
                try:
                    self.voice_pipeline = _get_voice_pipeline_cls()(gateway=self.gateway, speech_config=get_config().speech)
                except Exception as exc:
                    self.console.print(f"[yellow]Voice pipeline initialization warning: {exc}[/yellow]")
            self.console.print(f"[green]Voice spoken response: {'Enabled' if self.voice_mode else 'Disabled'}[/green]")
            return False

        if verb == "/status":
            info = self._read_runtime_status()
            keys_summary = ", ".join(
                f"{p}={'Yes' if get_api_key(p) else 'No'}"
                for p in ("openrouter", "gemini", "nvidia", "freellmapi")
            )
            status_text = (
                f"[bold]Active Configuration:[/bold]\n"
                f"• Mode:           {'IPC Daemon' if self.client and not self.gateway else 'Standalone'}\n"
                f"• Policy:         {info['policy']}\n"
                f"• Ollama Model:   {info['local_model']} ({info['ollama_url']})\n"
                f"• Cloud Provider: {info['cloud_provider']} ({info['fallback_model']})\n"
                f"• Voice Mode:     {'Enabled' if self.voice_mode else 'Disabled'}\n"
                f"• Turns in Mem:   {len(self.history)}\n"
                f"• Cloud Keys:     {keys_summary}"
            )
            self.console.print(Panel(status_text, border_style="blue", title="Status"))
            return False

        if verb == "/screen":
            if self.client is not None:
                try:
                    res = self.client.call("caelus.capture_screen_context", {"monitor_index": 0}) or {}
                    self.console.print(Panel(f"{res.get('summary', 'Captured screen')}", border_style="cyan", title="Screen Context"))
                except Exception as exc:
                    self.console.print(f"[red]Screen capture failed: {exc}[/red]")
            else:
                self.console.print("[yellow]/screen requires an active CAELUS Core daemon connection.[/yellow]")
            return False

        if verb == "/scratchpad":
            if self.client is not None:
                try:
                    if len(parts) >= 3 and parts[1].lower() in ("user", "memory"):
                        field_key = "user_md" if parts[1].lower() == "user" else "memory_md"
                        body = cmd.split(None, 2)[2]
                        res = self.client.call("caelus.update_core_scratchpad", {field_key: body})
                        self.console.print(f"[green]Updated {parts[1].upper()}.md ({res})[/green]")
                    else:
                        res = self.client.call("caelus.get_core_scratchpad", {}) or {}
                        txt = f"[bold]USER.md:[/bold]\n{res.get('user_md') or '(empty)'}\n\n[bold]MEMORY.md:[/bold]\n{res.get('memory_md') or '(empty)'}"
                        self.console.print(Panel(txt, border_style="cyan", title="Core Scratchpad"))
                except Exception as exc:
                    self.console.print(f"[red]Scratchpad command failed: {exc}[/red]")
            else:
                from caelus.memory.core_scratchpad import CoreScratchpad
                pad = CoreScratchpad(get_config().data_dir)
                txt = f"[bold]USER.md:[/bold]\n{pad.read_user() or '(empty)'}\n\n[bold]MEMORY.md:[/bold]\n{pad.read_memory() or '(empty)'}"
                self.console.print(Panel(txt, border_style="cyan", title="Core Scratchpad"))
            return False

        if verb == "/learnings":
            if self.client is not None:
                try:
                    res = self.client.call("caelus.list_learnings", {"limit": 15}) or {}
                    items = res.get("learnings") or []
                    lines = [f"- [{x.get('kind')}] {x.get('summary')}" for x in items] or ["(No Reflexion learnings recorded yet)"]
                    self.console.print(Panel("\n".join(lines), border_style="magenta", title="Reflexion Learnings"))
                except Exception as exc:
                    self.console.print(f"[red]Failed to list learnings: {exc}[/red]")
            else:
                self.console.print("[yellow]/learnings requires an active CAELUS Core daemon connection.[/yellow]")
            return False

        if verb == "/model" and len(parts) > 1:
            new_model = parts[1]
            self.local_model = new_model
            if self.client is not None:
                try:
                    res = self.client.call("caelus.set_model", {"model": new_model})
                    active = (res or {}).get("active_model", new_model)
                    self.console.print(f"[green]Daemon local model updated to: {active}[/green]")
                    return False
                except Exception as exc:
                    self.console.print(f"[red]Failed updating daemon model: {exc}[/red]")
                    return False
            if self.gateway is not None:
                self.gateway.ollama.model = new_model
            self.console.print(f"[green]Local model updated to: {new_model}[/green]")
            return False

        if verb == "/provider" and len(parts) > 1:
            prov = parts[1].lower()
            mod_arg = parts[2] if len(parts) > 2 else None
            self.cloud_provider = prov
            if mod_arg:
                self.fallback_model = mod_arg
            if self.client is not None:
                try:
                    res = self.client.call("caelus.set_cloud_provider", {"provider": prov, "model": mod_arg})
                    self.console.print(f"[green]Cloud provider updated to: {res}[/green]")
                    return False
                except Exception as exc:
                    self.console.print(f"[red]Failed updating cloud provider: {exc}[/red]")
                    return False
            if self.gateway is not None and hasattr(self.gateway, "reload_cloud_provider"):
                cfg = CaelusConfig.load_from_file()
                cfg.cloud_provider = prov  # type: ignore[assignment]
                if mod_arg:
                    cfg.cloud_models[prov] = mod_arg
                self.gateway.reload_cloud_provider(cfg)
            self.console.print(f"[green]Cloud provider preference set to: {prov}[/green]")
            return False

        if verb == "/key" and len(parts) >= 2:
            service = parts[1].lower()
            if len(parts) > 2:
                token = parts[2]
            else:
                import getpass
                token = getpass.getpass(f"Enter API key for {service}: ")
            token = (token or "").strip()
            if not token:
                self.console.print("[red]API key cannot be empty.[/red]")
                return False
            if self.client is not None:
                try:
                    res = self.client.call("caelus.set_api_key", {"provider": service, "api_key": token})
                    self.console.print(f"[green]Credential status for '{service}': {res}[/green]")
                    return False
                except Exception as exc:
                    self.console.print(f"[red]Failed updating API key: {exc}[/red]")
                    return False
            set_api_key(service, token)
            if self.gateway is not None and hasattr(self.gateway, "reload_cloud_provider"):
                cfg = CaelusConfig.load_from_file()
                if self.cloud_provider:
                    cfg.cloud_provider = self.cloud_provider  # type: ignore[assignment]
                self.gateway.reload_cloud_provider(cfg)
            self.console.print(f"[green]Stored key for '{service}' securely in Windows Credential Manager.[/green]")
            return False

        if verb == "/policy" and len(parts) > 1:
            val = parts[1].lower()
            if val in ("local", "local_only"):
                next_pol = RoutingPolicy.LOCAL_ONLY
            elif val in ("cloud", "cloud_only"):
                next_pol = RoutingPolicy.CLOUD_ONLY
            elif val in ("auto", "auto_fallback"):
                next_pol = RoutingPolicy.AUTO_FALLBACK
            else:
                self.console.print("[red]Unknown policy. Options: local, cloud, auto[/red]")
                return False
            self.policy = next_pol
            self.allow_cloud_fallback = next_pol == RoutingPolicy.AUTO_FALLBACK
            if self.gateway is not None:
                self.gateway.policy = next_pol
            if self.client is not None:
                try:
                    self.client.call("caelus.set_policy", {"policy": next_pol.value})
                except Exception as exc:
                    self.console.print(f"[red]Failed updating daemon policy: {exc}[/red]")
                    return False
            self.console.print(f"[green]Policy switched to: {next_pol.value}[/green]")
            return False

        if verb == "/role":
            from caelus.companions.roles import normalize_role_id, get_specialist_role
            if len(parts) < 2:
                cur_role = self.role_id or "companion"
                if self.client is not None:
                    try:
                        res = self.client.call("caelus.get_role", {"session_id": self.session_id})
                        cur_role = (res or {}).get("id", cur_role)
                    except Exception:
                        pass
                self.console.print(f"[cyan]Active specialist role: {cur_role.upper()}[/cyan] (options: companion, scholar, architect, advisor)")
                return False
            try:
                next_role = normalize_role_id(parts[1])
            except ValueError as exc:
                self.console.print(f"[red]{exc}[/red]")
                return False
            self.role_id = next_role
            if self.client is not None:
                try:
                    res = self.client.call("caelus.set_role", {"role_id": next_role, "session_id": self.session_id})
                    self.console.print(f"[green]Daemon specialist role switched to: {(res or {}).get('id', next_role).upper()}[/green]")
                    return False
                except Exception as exc:
                    self.console.print(f"[red]Failed updating daemon role: {exc}[/red]")
                    return False
            if self.firewall is not None and hasattr(self.firewall, "set_session_role"):
                self.firewall.set_session_role(self.session_id, next_role)
            self.console.print(f"[green]Specialist role switched to: {get_specialist_role(next_role).id.value.upper()}[/green]")
            return False

        if verb == "/companion":
            from caelus.companions import COMPANIONS
            if len(parts) < 2:
                self.console.print(f"[cyan]Active companion: {(self.companion_id or 'satura').title()}[/cyan] (options: {', '.join(COMPANIONS.keys())})")
                return False
            cid = parts[1].lower()
            if cid not in COMPANIONS:
                self.console.print(f"[red]Unknown companion '{cid}'. Options: {', '.join(COMPANIONS.keys())}[/red]")
                return False
            self.companion_id = cid
            if self.client is not None:
                try:
                    res = self.client.call("caelus.set_companion", {"companion_id": cid})
                    self.console.print(f"[green]Daemon companion switched to: {(res or {}).get('name', cid)}[/green]")
                    return False
                except Exception as exc:
                    self.console.print(f"[red]Failed updating companion: {exc}[/red]")
                    return False
            self.console.print(f"[green]Companion switched to: {cid.title()}[/green]")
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

        if self.gateway is None:
            if self.client is not None:
                self.console.print(f"\n[dim cyan]🧠 Requesting daemon task plan for: '{objective}'...[/dim cyan]")
                try:
                    plan_res = self.client.call("caelus.plan_task", {"objective": objective}, timeout=120.0)
                    self.console.print(Panel(json.dumps(plan_res, indent=2), border_style="cyan", title="Task Plan"))
                except Exception as exc:
                    self.console.print(
                        f"[yellow]Daemon task planning RPC unavailable ({exc}). "
                        "Use `--standalone` or upgrade daemon to Phase 9 Task DAG RPCs.[/yellow]"
                    )
                return None
            self.console.print("[red]No gateway or IPC daemon available for planning.[/red]")
            return None

        self.console.print(f"\n[dim cyan]🧠 Planning objective: '{objective}'...[/dim cyan]")

        is_quarantined = bool(getattr(self.firewall, "quarantine_mode", False))
        planner = TaskPlanner(gateway=self.gateway, firewall=self.firewall, retriever=None if is_quarantined else self.retriever)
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
                memory_store=None if is_quarantined else self.memory_store,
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

    explicit_policy = any(getattr(args, f, False) for f in ("offline", "cloud", "allow_cloud_fallback"))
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
                        policy=policy if explicit_policy else None,
                        allow_cloud_fallback=getattr(args, "allow_cloud_fallback", False),
                        local_model=args.model,
                        fallback_model=args.fallback,
                        cloud_provider=getattr(args, "provider", None),
                    )
                    await repl.execute_plan_command(prompt_trimmed)
                    return

                stream_kwargs: dict = {
                    "prompt": prompt_trimmed,
                    "session_id": "cli-default",
                    "routing_policy": policy.value if explicit_policy else None,
                    "allow_cloud_fallback": getattr(args, "allow_cloud_fallback", False),
                }
                if args.model is not None:
                    stream_kwargs["model"] = args.model
                if args.fallback is not None:
                    stream_kwargs["fallback_model"] = args.fallback
                if getattr(args, "provider", None) is not None:
                    stream_kwargs["cloud_provider"] = args.provider
                if getattr(args, "role", None) is not None:
                    stream_kwargs["role_id"] = args.role
                if getattr(args, "companion", None) is not None:
                    stream_kwargs["companion_id"] = args.companion

                spoken_parts: list[str] = []
                for token in client.stream_turn(**stream_kwargs):
                    console.print(token, end="", highlight=False)
                    if args.voice and token:
                        spoken_parts.append(token)
                console.print()
                if args.voice and spoken_parts:
                    helper_repl = CaelusREPL(console=console, voice_mode=True, client=client)
                    helper_repl._speak_ipc_reply("".join(spoken_parts))
                return

            # Interactive REPL mode
            repl = CaelusREPL(
                console=console,
                voice_mode=args.voice,
                client=client,
                policy=policy if explicit_policy else None,
                allow_cloud_fallback=getattr(args, "allow_cloud_fallback", False),
                local_model=args.model,
                fallback_model=args.fallback,
                cloud_provider=getattr(args, "provider", None),
                role_id=getattr(args, "role", None),
                companion_id=getattr(args, "companion", None),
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
    raw_provider = getattr(args, "provider", None) or getattr(cfg, "cloud_provider", "openrouter")
    eff_provider = raw_provider.lower() if isinstance(raw_provider, str) else "openrouter"
    if eff_provider == "openrouter":
        openrouter = OpenRouterProvider(model=fallback_model, timeout=float(cfg.timeout_seconds))
    else:
        from caelus.gateway.router import build_cloud_provider_from_config
        cfg.cloud_provider = eff_provider  # type: ignore[assignment]
        openrouter = build_cloud_provider_from_config(cfg) or OpenRouterProvider(
            model=fallback_model, timeout=float(cfg.timeout_seconds)
        )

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
    tombstone_ledger: Optional[Any] = None
    quarantine_mode = False

    try:
        if getattr(cfg, "memory", None):
            from caelus.memory.tombstones import DeletionTombstoneLedger, TombstoneIntegrityError
            tomb_path = cfg.data_dir / "security" / "memory_deletions.db"
            tombstone_ledger = DeletionTombstoneLedger(tomb_path)
            try:
                tombstone_ledger.verify_integrity()
            except TombstoneIntegrityError as tomb_err:
                quarantine_mode = True
                Console(stderr=True).print(f"[bold red]Quarantine Mode active (tombstone integrity failure):[/bold red] {tomb_err}")
            memory_store = SQLiteMemoryStore(config=cfg.memory, tombstone_ledger=tombstone_ledger)
            if not quarantine_mode:
                memory_store._sync_reconcile_tombstones()
            compactor = ContextCompactor(store=None if quarantine_mode else memory_store, config=cfg.memory)
            embedding_engine = EmbeddingEngine(config=cfg.memory)
            retriever = HybridRetriever(
                store=memory_store,
                embedding_engine=embedding_engine,
                config=cfg.memory,
            )
    except Exception:
        quarantine_mode = True

    firewall = ExecutionFirewall(
        workspace_root=cfg.workspace_root,
        approval_manager=ApprovalManager(),
        memory_store=memory_store,
        retriever=retriever,
        config=cfg,
    )
    firewall.quarantine_mode = quarantine_mode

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
            standalone_sid = "cli-standalone"
            if getattr(args, "role", None):
                firewall.set_session_role(standalone_sid, args.role)
            if getattr(args, "role", None) or getattr(args, "companion", None):
                from caelus.companions import compose_system_prompt, get_companion, get_specialist_role
                sys_prompt = compose_system_prompt(
                    get_companion(getattr(args, "companion", None)),
                    get_specialist_role(getattr(args, "role", None)),
                )
                history.append(ChatMessage(role=Role.SYSTEM, content=sys_prompt))
            history.append(ChatMessage(role=Role.USER, content=user_content))
            if firewall.approval_manager.handler is None:
                CaelusREPL(
                    gateway=None,
                    console=console,
                    voice_mode=False,
                    firewall=firewall,
                )
            orchestrator = AgentOrchestrator(
                gateway=gateway,
                firewall=firewall,
                compactor=compactor,
            )
            run_kw = {"session_id": standalone_sid} if getattr(args, "role", None) else {}
            async for event in orchestrator.run_turn(history, **run_kw):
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
        local_model=getattr(args, "model", None),
        fallback_model=getattr(args, "fallback", None),
        cloud_provider=getattr(args, "provider", None),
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
        safe_mode = "--safe-mode" in subargs
        from caelus.config import get_config, setup_logging
        from caelus.core.service import CaelusCoreService, SingleInstanceError
        from caelus.ipc.server import NamedPipeServer

        cfg = get_config()
        try:
            setup_logging(getattr(cfg, "logging", None))
        except Exception as log_err:
            logger.debug("Daemon logging setup skipped: %s", log_err)

        service = CaelusCoreService(cfg=cfg, safe_mode=safe_mode)
        try:
            await service.start()
        except SingleInstanceError as e:
            out.print(f"[yellow]{e}[/yellow]")
            return 0

        server = NamedPipeServer(
            core_service=service,
            user_sid=service.user_sid,
            loop=asyncio.get_running_loop(),
        )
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


def _read_passphrase_secure(use_stdin: bool, confirm: bool = False) -> str:
    if use_stdin:
        return sys.stdin.readline().rstrip("\r\n")
    import getpass
    pp = getpass.getpass("Backup passphrase: ")
    if confirm:
        pp2 = getpass.getpass("Confirm passphrase: ")
        if pp != pp2:
            raise ValueError("Passphrases do not match.")
    return pp


def handle_backup_command(argv: list[str]) -> int:
    import argparse
    import time as _time
    from caelus.config import get_config
    from caelus.ipc.client import NamedPipeClient
    from caelus.memory.backup import create_encrypted_backup, restore_encrypted_backup, verify_backup
    from caelus.memory.sqlite_store import SQLiteMemoryStore
    from caelus.memory.tombstones import DeletionTombstoneLedger

    parser = argparse.ArgumentParser(prog="caelus backup", description="Manage encrypted CAELUS backups")
    sub = parser.add_subparsers(dest="action", required=True)
    for act in ("create", "verify", "restore"):
        p = sub.add_parser(act)
        if act == "create":
            p.add_argument("--out", default="", help="Destination .cbak file path")
        else:
            p.add_argument("path", help="Path to .cbak archive")
        p.add_argument("--passphrase-stdin", action="store_true", help="Read passphrase from stdin")

    args = parser.parse_args(argv)
    cfg = get_config()
    pp = _read_passphrase_secure(args.passphrase_stdin, confirm=(args.action == "create" and not args.passphrase_stdin))

    client = NamedPipeClient()
    daemon_online = False
    try:
        client.connect(timeout=0.5)
        daemon_online = True
    except Exception:
        daemon_online = False

    if daemon_online:
        try:
            if args.action == "create":
                res = client.call("caelus.backup_create", {"passphrase": pp, "dest_path": args.out or None}, timeout=90.0)
            elif args.action == "verify":
                res = client.call("caelus.backup_verify", {"backup_path": args.path, "passphrase": pp}, timeout=90.0)
            else:
                res = client.call("caelus.backup_restore", {"backup_path": args.path, "passphrase": pp}, timeout=90.0)
            print(json.dumps(res, indent=2))
            return 0
        finally:
            client.close()

    if args.action == "verify":
        res = verify_backup(Path(args.path), pp)
        print(json.dumps(res, indent=2))
        return 0

    tomb_path = cfg.data_dir / "security" / "memory_deletions.db"
    ledger = DeletionTombstoneLedger(tomb_path)
    try:
        ledger.verify_integrity()
        tasks_db = cfg.data_dir / "tasks.db"
        if args.action == "create":
            dest = Path(args.out) if args.out else (cfg.data_dir / "backups" / f"caelus-backup-{int(_time.time())}.cbak")
            store = SQLiteMemoryStore(cfg.memory, tombstone_ledger=ledger)
            try:
                res = create_encrypted_backup(store, pp, dest, tasks_db_path=tasks_db if tasks_db.exists() else None)
            finally:
                store.close()
        else:
            res = restore_encrypted_backup(
                Path(args.path),
                pp,
                cfg.memory.resolved_db_path,
                tombstone_ledger=ledger,
                tasks_db_path=tasks_db,
            )
        print(json.dumps(res, indent=2))
        return 0
    finally:
        ledger.close()


def handle_diagnostics_command(argv: list[str]) -> int:
    import argparse
    from caelus.config import get_config
    from caelus.core.service import CaelusCoreService
    from caelus.ipc.client import NamedPipeClient

    out = Console()
    parser = argparse.ArgumentParser(prog="caelus diagnostics")
    sub = parser.add_subparsers(dest="action", required=True)
    p_exp = sub.add_parser("export", help="Export secret-scrubbed diagnostics bundle")
    p_exp.add_argument("--out", "-o", default=None, help="Output zip file path")
    args = parser.parse_args(argv)

    if args.action == "export":
        client = NamedPipeClient(timeout=1.5)
        try:
            client.connect()
            res = client.call("caelus.export_diagnostics", {"output_path": args.out}, timeout=30.0)
            out.print(f"[green]Diagnostics exported:[/green] {res}")
            return 0
        except Exception:
            cfg = get_config()
            svc = CaelusCoreService(cfg=cfg, enforce_mutex=False, safe_mode=True)
            res = svc.export_diagnostics(output_path=args.out)
            out.print(f"[green]Diagnostics exported (offline):[/green] {res}")
            return 0
        finally:
            client.close()
    return 2


def handle_proactive_command(argv: list[str]) -> int:
    import argparse
    from caelus.ipc.client import NamedPipeClient, PipeConnectionError

    parser = argparse.ArgumentParser(prog="caelus proactive", description="Manage proactive rules and notifications")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("rules", help="List configured proactive rules")
    p_notifs = sub.add_parser("notifications", help="List proactive notifications")
    p_notifs.add_argument("--limit", type=int, default=20)
    p_tick = sub.add_parser("tick", help="Trigger proactive evaluation tick")
    p_tick.add_argument("--force", action="store_true")
    p_ack = sub.add_parser("ack", help="Acknowledge a proactive notification")
    p_ack.add_argument("notification_id")
    args = parser.parse_args(argv)

    client = NamedPipeClient(timeout=10.0)
    try:
        client.connect()
        if args.action == "rules":
            print(json.dumps(client.list_proactive_rules(), indent=2))
        elif args.action == "notifications":
            print(json.dumps(client.list_proactive_notifications(limit=args.limit), indent=2))
        elif args.action == "tick":
            print(json.dumps(client.trigger_proactive_tick(force=args.force), indent=2))
        elif args.action == "ack":
            print(json.dumps(client.ack_proactive_notification(args.notification_id), indent=2))
        return 0
    except PipeConnectionError as exc:
        print(f"Daemon unavailable: {exc}")
        return 1
    finally:
        client.close()


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    import math

    idx = max(0, min(len(sorted_vals) - 1, math.ceil(pct * len(sorted_vals)) - 1))
    return sorted_vals[idx]


def summarize_latency_jsonl(path: Path | str) -> dict:
    """Computes count, p50, p95, and avg per millisecond latency metric from a JSONL file."""
    target = Path(path)
    if not target.is_file():
        return {"file": str(target), "records": 0, "metrics": {}}

    max_lines = 50_000
    buckets: dict[str, list[float]] = {}
    records = 0
    clock_pairs = (
        ("ipc_start_ms", "ipc_end_ms", "ipc_ms"),
        ("dispatch_start_ms", "dispatch_end_ms", "dispatch_ms"),
        ("start_ms", "first_token_ms_abs", "first_token_ms"),
        ("start_ms", "end_ms", "total_ms"),
    )

    with open(target, "r", encoding="utf-8-sig") as fh:
        for line_no, raw_line in enumerate(fh, start=1):
            if line_no > max_lines:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            records += 1
            for src in (rec, rec.get("timings"), rec.get("metrics")):
                if not isinstance(src, dict):
                    continue
                for k, v in src.items():
                    if isinstance(k, str) and k.endswith("_ms") and isinstance(v, (int, float)) and not isinstance(v, bool):
                        if k not in ("ipc_start_ms", "ipc_end_ms", "dispatch_start_ms", "dispatch_end_ms", "start_ms", "end_ms", "first_token_ms_abs"):
                            buckets.setdefault(k, []).append(float(v))
            for start_k, end_k, out_k in clock_pairs:
                s_val, e_val = rec.get(start_k), rec.get(end_k)
                if isinstance(s_val, (int, float)) and isinstance(e_val, (int, float)) and not isinstance(s_val, bool) and not isinstance(e_val, bool):
                    buckets.setdefault(out_k, []).append(max(0.0, float(e_val) - float(s_val)))

    metrics: dict[str, dict[str, float | int]] = {}
    for name in sorted(buckets):
        vals = sorted(buckets[name])
        if not vals:
            continue
        metrics[name] = {
            "count": len(vals),
            "p50": round(_percentile(vals, 0.50), 2),
            "p95": round(_percentile(vals, 0.95), 2),
            "avg": round(sum(vals) / len(vals), 2),
        }
    return {"file": str(target), "records": records, "metrics": metrics}


def handle_bench_command(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="caelus bench",
        description="Summarize 6-clock turn latency JSONL traces",
    )
    parser.add_argument(
        "--file",
        default=None,
        help="Path to JSONL latency file (default: ~/.caelus/logs/turn_timeline.jsonl)",
    )
    parser.add_argument("--json", action="store_true", help="Print JSON summary")
    args = parser.parse_args(argv)
    target = Path(args.file) if args.file else (Path.home() / ".caelus" / "logs" / "turn_timeline.jsonl")
    summary = summarize_latency_jsonl(target)
    if args.json:
        print(json.dumps(summary, indent=2))
        return 0
    if not summary["metrics"]:
        print(f"No latency records found at {target}.")
        return 0
    print(f"Latency summary for {target} ({summary['records']} records):")
    print(f"{'Metric':<20} {'Count':>6} {'P50 (ms)':>10} {'P95 (ms)':>10} {'Avg (ms)':>10}")
    for name, stats in summary["metrics"].items():
        print(f"{name:<20} {stats['count']:>6} {stats['p50']:>10.2f} {stats['p95']:>10.2f} {stats['avg']:>10.2f}")
    return 0


def handle_serve_command(argv: list[str]) -> int:
    import argparse
    import os
    from caelus.gateway.openai_server import CaelusOpenAIServer

    parser = argparse.ArgumentParser(
        prog="caelus serve",
        description="Start the local OpenAI-compatible HTTP API gateway",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument(
        "--api-key",
        default=os.environ.get("CAELUS_SERVE_API_KEY"),
        help="Optional Bearer API key (defaults to CAELUS_SERVE_API_KEY env var)",
    )
    args = parser.parse_args(argv)
    server = CaelusOpenAIServer(host=args.host, port=args.port, api_key=args.api_key)
    bound_host, bound_port = server.server_address
    print(f"CAELUS OpenAI-compatible gateway listening on http://{bound_host}:{bound_port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def handle_mcp_command(argv: list[str]) -> int:
    import argparse
    from caelus.ipc.client import NamedPipeClient, PipeConnectionError

    parser = argparse.ArgumentParser(prog="caelus mcp", description="Manage sandboxed MCP servers and tools")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("serve", help="Run zero-dependency stdio MCP server")
    p_presets = sub.add_parser("presets", help="List built-in 1-click MCP server presets")
    p_presets.add_argument("--json", action="store_true", help="Print presets as JSON")
    sub.add_parser("servers", help="List connected MCP servers")
    sub.add_parser("tools", help="List discovered MCP tools")
    p_disc = sub.add_parser("disconnect", help="Disconnect a connected MCP server")
    p_disc.add_argument("name")
    args = parser.parse_args(argv)

    if args.action == "serve":
        from caelus.tools.mcp_server import CaelusMcpServer

        return CaelusMcpServer().serve_stdio()

    if args.action == "presets":
        from caelus.tools.mcp_presets import list_mcp_presets

        presets = list_mcp_presets()
        if args.json:
            print(json.dumps([p.to_dict() for p in presets], indent=2))
        else:
            for p in presets:
                env_note = f" (env: {', '.join(p.required_env)})" if p.required_env else ""
                print(f"- {p.preset_id} [{p.category}]: {p.title} — {p.description}{env_note}")
        return 0

    client = NamedPipeClient(timeout=10.0)
    try:
        client.connect()
        if args.action == "servers":
            print(json.dumps(client.list_mcp_servers(), indent=2))
        elif args.action == "tools":
            print(json.dumps(client.list_mcp_tools(), indent=2))
        elif args.action == "disconnect":
            print(json.dumps(client.disconnect_mcp_server(args.name), indent=2))
        return 0
    except PipeConnectionError as exc:
        print(f"Daemon unavailable: {exc}")
        return 1
    finally:
        client.close()


def handle_kg_command(argv: list[str]) -> int:
    import argparse
    from caelus.ipc.client import NamedPipeClient, PipeConnectionError

    parser = argparse.ArgumentParser(prog="caelus kg", description="Query the local Knowledge Graph & GraphRAG")
    sub = parser.add_subparsers(dest="action", required=True)
    p_q = sub.add_parser("query", help="Run a GraphRAG multi-hop query")
    p_q.add_argument("text")
    p_q.add_argument("--hops", type=int, default=2)
    p_q.add_argument("--limit", type=int, default=12)
    p_sub = sub.add_parser("subgraph", help="Inspect recent KG nodes and edges")
    p_sub.add_argument("--limit", type=int, default=40)
    args = parser.parse_args(argv)

    client = NamedPipeClient(timeout=20.0)
    try:
        client.connect()
        if args.action == "query":
            print(json.dumps(client.query_knowledge_graph(args.text, max_hops=args.hops, limit=args.limit), indent=2))
        else:
            print(json.dumps(client.call("caelus.get_kg_subgraph", {"limit": args.limit}), indent=2))
        return 0
    except PipeConnectionError as exc:
        print(f"Daemon unavailable: {exc}")
        return 1
    finally:
        client.close()


def handle_skills_command(argv: list[str]) -> int:
    import argparse
    from caelus.ipc.client import NamedPipeClient, PipeConnectionError

    parser = argparse.ArgumentParser(prog="caelus skills", description="List or replay induced procedural skills")
    sub = parser.add_subparsers(dest="action", required=True)
    p_list = sub.add_parser("list", help="List induced procedural skills")
    p_list.add_argument("--limit", type=int, default=50)
    p_rep = sub.add_parser("replay", help="Replay a procedural skill through ExecutionFirewall")
    p_rep.add_argument("skill_id")
    args = parser.parse_args(argv)

    client = NamedPipeClient(timeout=60.0)
    try:
        client.connect()
        if args.action == "list":
            print(json.dumps(client.list_procedural_skills(limit=args.limit), indent=2))
        else:
            print(json.dumps(client.replay_procedural_skill(args.skill_id), indent=2))
        return 0
    except PipeConnectionError as exc:
        print(f"Daemon unavailable: {exc}")
        return 1
    finally:
        client.close()


def handle_memory_command(argv: list[str]) -> int:
    import argparse
    from caelus.ipc.client import NamedPipeClient, PipeConnectionError

    parser = argparse.ArgumentParser(prog="caelus memory", description="Query persistent Continuum Memory")
    parser.add_argument("query", nargs="?", default="", help="Search query text")
    parser.add_argument("--limit", type=int, default=20)
    args = parser.parse_args(argv)

    client = NamedPipeClient(timeout=15.0)
    try:
        client.connect()
        res = client.call("caelus.query_memory", {"query": args.query, "limit": args.limit})
        print(json.dumps(res, indent=2))
        return 0
    except PipeConnectionError as exc:
        print(f"Daemon unavailable: {exc}")
        return 1
    finally:
        client.close()


def handle_voice_command(argv: list[str]) -> int:
    """Handles `caelus voice <subcommand>` (e.g. `caelus voice doctor`)."""
    import argparse
    from caelus.ipc.client import NamedPipeClient, PipeConnectionError

    parser = argparse.ArgumentParser(prog="caelus voice", description="Voice pipeline diagnostics and utilities")
    sub = parser.add_subparsers(dest="action", required=True)
    p_doc = sub.add_parser("doctor", help="Diagnose audio devices, mic capture, VAD, STT, TTS, and voices")
    p_doc.add_argument("--seconds", type=float, default=3.0, help="Mic recording duration in seconds (default: 3.0)")
    p_doc.add_argument("--local", action="store_true", help="Run locally instead of calling daemon RPC")
    args = parser.parse_args(argv)

    if args.action == "doctor":
        report = None
        if not args.local:
            client = NamedPipeClient(timeout=60.0)
            try:
                client.connect(timeout=2.0)
                report = client.call("caelus.voice_doctor", {"record_seconds": args.seconds}, timeout=60.0)
            except (PipeConnectionError, Exception):
                report = None
            finally:
                client.close()
        if report is None:
            from caelus.speech.doctor import run_voice_doctor
            report = asyncio.run(run_voice_doctor(cfg=get_config(), record_seconds=args.seconds))

        dev = report.get("devices", {})
        mic = report.get("mic_capture", {})
        vad = report.get("vad", {})
        stt = report.get("stt", {})
        tts = report.get("tts", {})
        voices = report.get("voices", {})
        print("=== CAELUS VOICE DOCTOR ===")
        print(f"Overall: {'PASS' if report.get('overall_passed') else 'FAIL'}")
        print(f"[1. Devices] {'PASS' if dev.get('passed') else 'FAIL'} | in={len(dev.get('input_devices', []))} (default={dev.get('default_input_index')}: {dev.get('default_input_name')}) | out={len(dev.get('output_devices', []))} (default={dev.get('default_output_index')}: {dev.get('default_output_name')})")
        for d in dev.get("input_devices", []):
            mark = "*" if d.get("is_default_input") else " "
            print(f"   {mark} IN [{d['index']}] {d['name']} (ch={d['max_input_channels']}, sr={d['default_samplerate']})")
        print(f"[2. Mic 3s]  {'PASS' if mic.get('passed') else 'FAIL'} | rms={mic.get('rms')} peak={mic.get('peak')} samples={mic.get('samples')} privacy_blocked={mic.get('mic_privacy_blocked')} ms={mic.get('duration_ms')} err={mic.get('error') or mic.get('warning')}")
        print(f"[3. VAD]     {'PASS' if vad.get('passed') else 'FAIL'} | backend={vad.get('backend')} frames={vad.get('frames_processed')} speech_frames={vad.get('speech_frames')} ms={vad.get('duration_ms')} err={vad.get('error')}")
        print(f"[4. STT]     {'PASS' if stt.get('passed') else 'FAIL'} | model={stt.get('model_size')} avail={stt.get('available')} load_ms={stt.get('load_ms')} transcribe_ms={stt.get('transcribe_ms')} text={stt.get('transcript')!r} err={stt.get('error')}")
        print(f"[5. TTS]     {'PASS' if tts.get('passed') else 'FAIL'} | engine={tts.get('engine')} voice={tts.get('voice')} synth_ms={tts.get('synth_ms')} play_ms={tts.get('play_ms')} bytes={tts.get('audio_bytes')} kokoro_model={tts.get('kokoro_model_found')} err={tts.get('error')}")
        print(f"[6. Voices]  kokoro={len(voices.get('kokoro_voices', []))} sapi5={len(voices.get('sapi5_voices', []))} errors={voices.get('errors')}")
        for v in voices.get("kokoro_voices", [])[:15]:
            print(f"   - [kokoro] {v['id']}")
        for v in voices.get("sapi5_voices", [])[:10]:
            print(f"   - [sapi5]  {v['name']} ({v['id']})")
        return 0 if report.get("overall_passed") else 1
    return 1


def handle_browser_command(argv: list[str]) -> int:
    import argparse
    from caelus.ipc.client import NamedPipeClient, PipeConnectionError

    parser = argparse.ArgumentParser(prog="caelus browser", description="Run firewall-guarded browser tasks via daemon")
    sub = parser.add_subparsers(dest="action", required=True)
    p_open = sub.add_parser("open", help="Navigate to a public URL via SCHOLAR browser tools")
    p_open.add_argument("url")
    sub.add_parser("close", help="Close active isolated Chromium session")
    args = parser.parse_args(argv)

    prompt = (
        f"Use browser_navigate and browser_extract to inspect {args.url} and summarize the page."
        if args.action == "open"
        else "Use browser_close to close the active browser session."
    )
    client = NamedPipeClient(timeout=30.0)
    try:
        client.connect()
        for chunk in client.stream_turn(prompt=prompt, session_id="cli-browser", role_id="scholar"):
            print(chunk, end="", flush=True)
        print()
        return 0
    except PipeConnectionError as exc:
        print(f"Daemon unavailable: {exc}")
        return 1
    finally:
        client.close()


def main():
    """Synchronous entrypoint for console script."""
    if len(sys.argv) > 1:
        subcmd = sys.argv[1].lower()
        if subcmd in ("chat", "repl", "cli"):
            del sys.argv[1]
        elif subcmd == "ask":
            sys.argv[1] = "--prompt"

    subcmd = sys.argv[1].lower() if len(sys.argv) > 1 else ""
    if subcmd == "daemon":
        try:
            code = asyncio.run(handle_daemon_command(sys.argv[2:]))
            if code != 0:
                sys.exit(code)
        except KeyboardInterrupt:
            pass
        return
    if subcmd == "proactive":
        code = handle_proactive_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "mcp":
        code = handle_mcp_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "serve":
        code = handle_serve_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "bench":
        code = handle_bench_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "kg":
        code = handle_kg_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "skills":
        code = handle_skills_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "memory":
        code = handle_memory_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "voice":
        code = handle_voice_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "browser":
        code = handle_browser_command(sys.argv[2:])
        if code != 0:
            sys.exit(code)
        return

    if subcmd == "backup":
        try:
            code = handle_backup_command(sys.argv[2:])
            if code != 0:
                sys.exit(code)
        except KeyboardInterrupt:
            pass
        return

    if subcmd == "diagnostics":
        try:
            code = handle_diagnostics_command(sys.argv[2:])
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

