"""Headless Caelus Core Service Daemon.

Decouples core intelligence capabilities (config, model gateway, memory store,
task planner, audit ledger) from any GUI event loop.
Enforces single-instance semantics via a global named mutex tied to the Windows user SID.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple, Union

import ctypes
from ctypes import wintypes

from caelus.agent.orchestrator import (
    AgentOrchestrator,
    TokenChunk,
    ToolExecuted,
    ToolRequested,
    TurnCompleted,
    TurnError,
    TurnEvent,
    TurnReset,
)
from caelus.config import CaelusConfig, get_config
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.memory.consolidator import AutoDreamConsolidator
from caelus.memory.context_compactor import ContextCompactor
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import (
    HybridRetriever,
    assemble_user_message_content,
    extract_user_query,
    format_retrieved_context,
)
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.protocols import CaelusError
from caelus.security.audit_ledger import AuditIntegrityError, AuditLedger
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatMessage, Role

logger = logging.getLogger(__name__)


class SingleInstanceError(CaelusError):
    """Raised when an attempt is made to start a duplicate daemon instance for the same user."""
    pass


def get_user_sid() -> str:
    """Retrieves current Windows user SID via Win32 Token API, falling back to whoami or username."""
    if sys.platform == "win32":
        try:
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.GetCurrentProcess.restype = ctypes.c_void_p

            class SID_AND_ATTRIBUTES(ctypes.Structure):
                _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

            class TOKEN_USER(ctypes.Structure):
                _fields_ = [("User", SID_AND_ATTRIBUTES)]

            advapi32.OpenProcessToken.argtypes = [
                ctypes.c_void_p,
                wintypes.DWORD,
                ctypes.POINTER(wintypes.HANDLE),
            ]
            advapi32.OpenProcessToken.restype = wintypes.BOOL

            h_proc = kernel32.GetCurrentProcess()
            h_token = wintypes.HANDLE()
            if advapi32.OpenProcessToken(h_proc, 0x0008, ctypes.byref(h_token)):  # TOKEN_QUERY = 0x0008
                try:
                    buf_size = wintypes.DWORD(0)
                    advapi32.GetTokenInformation(h_token, 1, None, 0, ctypes.byref(buf_size))  # TokenUser = 1
                    buf = ctypes.create_string_buffer(buf_size.value)
                    if advapi32.GetTokenInformation(h_token, 1, buf, buf_size.value, ctypes.byref(buf_size)):
                        token_user = ctypes.cast(buf, ctypes.POINTER(TOKEN_USER)).contents
                        p_str = wintypes.LPWSTR()
                        advapi32.ConvertSidToStringSidW.argtypes = [
                            ctypes.c_void_p,
                            ctypes.POINTER(wintypes.LPWSTR),
                        ]
                        advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
                        if advapi32.ConvertSidToStringSidW(token_user.User.Sid, ctypes.byref(p_str)):
                            sid_val = p_str.value
                            kernel32.LocalFree(p_str)
                            if sid_val:
                                return str(sid_val)
                finally:
                    kernel32.CloseHandle(h_token)
        except Exception as e:
            logger.debug("Win32 token SID retrieval failed: %s", e)

    # Subprocess fallback
    try:
        out = subprocess.check_output(["whoami", "/user"], text=True, stderr=subprocess.DEVNULL)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[-1].startswith("S-1-5-"):
                return parts[-1]
    except Exception:
        pass

    user = os.environ.get("USERNAME") or "default_user"
    return f"S-1-5-21-caelus-{user}"


def acquire_instance_mutex(user_sid: str) -> Tuple[Any, bool]:
    """Acquires Global\\CaelusCoreInstanceMutex-{user_sid}.

    Returns:
        (mutex_handle, is_primary_instance)
        If another instance holds the mutex, (None, False) is returned.
    """
    if sys.platform != "win32":
        return (None, True)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE

    mutex_name = f"Global\\CaelusCoreInstanceMutex-{user_sid}"
    hMutex = kernel32.CreateMutexW(None, True, mutex_name)
    err = ctypes.get_last_error()
    if err == 183:  # ERROR_ALREADY_EXISTS
        if hMutex and hMutex != -1:
            kernel32.CloseHandle(hMutex)
        return (None, False)

    if not hMutex or hMutex == -1:
        # Fallback to Local\\ namespace if Global\\ requires elevation in this session
        local_name = f"Local\\CaelusCoreInstanceMutex-{user_sid}"
        hMutex = kernel32.CreateMutexW(None, True, local_name)
        err = ctypes.get_last_error()
        if err == 183:
            if hMutex and hMutex != -1:
                kernel32.CloseHandle(hMutex)
            return (None, False)
        if not hMutex or hMutex == -1:
            return (None, False)

    return (hMutex, True)


def release_instance_mutex(hMutex: Any) -> None:
    """Releases and closes the Win32 instance mutex handle."""
    if sys.platform == "win32" and hMutex and hMutex != -1:
        try:
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.ReleaseMutex(hMutex)
            kernel32.CloseHandle(hMutex)
        except Exception:
            pass


class CaelusCoreService:
    """Headless daemon managing intelligence subsystems, memory, gateway, and cognitive execution."""

    def __init__(
        self,
        cfg: Optional[CaelusConfig] = None,
        gateway: Optional[ModelGateway] = None,
        firewall: Optional[ExecutionFirewall] = None,
        audit_ledger: Optional[AuditLedger] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        user_sid: Optional[str] = None,
        enforce_mutex: bool = True,
    ) -> None:
        self.cfg = cfg or get_config()
        self.user_sid = user_sid or get_user_sid()
        self.enforce_mutex = enforce_mutex
        self._mutex_handle: Any = None
        self._running: bool = False

        # Subsystems
        self.gateway = gateway or ModelGateway(policy=RoutingPolicy.LOCAL_ONLY)
        self.audit_ledger = audit_ledger or (getattr(firewall, "audit_ledger", None) if firewall is not None else None) or AuditLedger()
        self.firewall = firewall or ExecutionFirewall(
            workspace_root=self.cfg.workspace_root,
            audit_ledger=self.audit_ledger,
        )

        self.memory_store = memory_store
        self.embedding_engine: Optional[EmbeddingEngine] = None
        self.retriever: Optional[HybridRetriever] = None
        self.compactor: Optional[ContextCompactor] = None
        self.obsidian_vault: Optional[Any] = None

        self.orchestrator: Optional[AgentOrchestrator] = None
        self.consolidator: Optional[AutoDreamConsolidator] = None
        self._session_histories: Dict[str, List[ChatMessage]] = {}
        self._active_turns: int = 0
        self.quarantine_mode: bool = False
        comp_cfg = getattr(self.cfg, "companion", None)
        self.active_companion_id: str = (
            getattr(comp_cfg, "active_companion", None)
            or getattr(comp_cfg, "default_companion", None)
            or "satura"
        )

    def get_active_companion(self, companion_id: Optional[str] = None):
        """Returns the active CompanionPersonality (defaulting to Satura)."""
        from caelus.companions import get_companion
        return get_companion(companion_id or self.active_companion_id)

    def set_active_companion(self, companion_id: str):
        """Switches the active companion and returns its CompanionPersonality."""
        from caelus.companions import get_companion
        companion = get_companion(companion_id)
        self.active_companion_id = companion.id
        return companion

    def get_active_voice_id(self, companion_id: Optional[str] = None) -> str:
        """Returns the Kokoro voice ID for the active (or specified) companion."""
        return self.get_active_companion(companion_id).voice_id

    def list_local_models(self) -> Dict[str, Any]:
        """Returns installed Ollama models and the currently active local model."""
        from caelus.gateway.ollama_provider import get_installed_ollama_models
        models = get_installed_ollama_models(self.cfg.ollama_url)
        active = getattr(getattr(self.gateway, "ollama", None), "model", None) or self.cfg.local_model
        return {"active_model": active, "models": models}

    def set_local_model(self, model_name: str) -> str:
        """Switches the active local Ollama model and persists it to config.json."""
        if self._active_turns > 0:
            raise ValueError("Cannot switch local model while a turn is active")
        clean = (model_name or "").strip()
        if not clean:
            raise ValueError("Model name cannot be empty")
        self.cfg.local_model = clean
        if getattr(self.gateway, "ollama", None) is not None and hasattr(self.gateway.ollama, "model"):
            self.gateway.ollama.model = clean
        try:
            cfg_path = (self.cfg.data_dir / "config.json") if getattr(self.cfg, "data_dir", None) else (Path.home() / ".caelus" / "config.json")
            self.cfg.save_to_file(cfg_path)
        except Exception as exc:
            logger.debug("Could not persist local_model to config: %s", exc)
        return clean

    def set_quarantine_mode(self, enabled: bool) -> None:
        """Enable or disable Core Quarantine Mode (blocks memory retrieval and pauses autoDream)."""
        self.quarantine_mode = bool(enabled)
        if self.firewall is not None:
            try:
                self.firewall.quarantine_mode = self.quarantine_mode
            except Exception:
                pass

    @property
    def is_running(self) -> bool:
        """Returns True if the daemon service is currently running."""
        return self._running

    async def start(self) -> None:
        """Starts the core service daemon, acquiring mutex and validating audit integrity."""
        if self._running:
            return

        # 0. Ensure Per-Monitor V2 DPI awareness for headless UIA / Windows coordinate fidelity
        if sys.platform == "win32":
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4 (void*)
                if hasattr(user32, "SetProcessDpiAwarenessContext"):
                    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
                else:
                    shcore = ctypes.WinDLL("shcore", use_last_error=True)
                    shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass

        # 1. Enforce single-instance mutex
        if self.enforce_mutex:
            hMutex, is_primary = acquire_instance_mutex(self.user_sid)
            if not is_primary:
                msg = f"Another CaelusCoreService instance is already running for user {self.user_sid}."
                logger.error(msg)
                raise SingleInstanceError(msg)
            self._mutex_handle = hMutex

        # 2. DPAPI Audit Ledger fail-closed verification
        try:
            verif = self.audit_ledger.verify_integrity()
            if not verif.is_valid:
                raise AuditIntegrityError(
                    f"Audit ledger corrupted on startup (tail tampering or sequence gap): {verif.violation_reason}"
                )
        except Exception as e:
            logger.error("Audit ledger failed verification on service startup: %s", e)
            if self._mutex_handle:
                release_instance_mutex(self._mutex_handle)
                self._mutex_handle = None
            raise

        # 3. Initialize Memory Subsystems
        try:
            if getattr(self.cfg, "memory", None) and self.memory_store is None:
                self.memory_store = SQLiteMemoryStore(self.cfg.memory)
            if getattr(self.cfg, "memory", None):
                self.embedding_engine = EmbeddingEngine(self.cfg.memory)
                if self.memory_store:
                    self.retriever = HybridRetriever(
                        store=self.memory_store,
                        embedding_engine=self.embedding_engine,
                        config=self.cfg.memory,
                    )
                    self.compactor = ContextCompactor(
                        store=self.memory_store,
                        config=self.cfg.memory,
                    )
        except Exception as mem_err:
            logger.warning("Memory subsystem initialization failed: %s", mem_err)

        # 3b. Initialize Obsidian Vault & Knowledge Graph connector if enabled
        try:
            obs_cfg = getattr(self.cfg, "obsidian", None)
            if obs_cfg is not None and obs_cfg.enabled and obs_cfg.resolved_vault_path is not None:
                from caelus.memory.obsidian import ObsidianVault
                vault = ObsidianVault(obs_cfg.resolved_vault_path, config=obs_cfg)
                if vault.is_available():
                    self.obsidian_vault = vault
                    if self.memory_store is not None and not self.quarantine_mode:
                        await vault.sync_vault_to_store(self.memory_store)
        except Exception as obs_err:
            logger.warning("Obsidian vault initialization failed: %s", obs_err)

        # 4. Wire Firewall with memory & Obsidian references
        try:
            if self.firewall:
                if getattr(self.firewall, "memory_store", None) is None and self.memory_store:
                    self.firewall.memory_store = self.memory_store
                if getattr(self.firewall, "retriever", None) is None and self.retriever:
                    self.firewall.retriever = self.retriever
                if getattr(self.firewall, "audit_ledger", None) is None and self.audit_ledger:
                    self.firewall.audit_ledger = self.audit_ledger
                if getattr(self.firewall, "obsidian_vault", None) is None and self.obsidian_vault:
                    self.firewall.obsidian_vault = self.obsidian_vault
        except Exception:
            pass

        # 5. Initialize cognitive orchestrator
        self.orchestrator = AgentOrchestrator(
            gateway=self.gateway,
            firewall=self.firewall,
            compactor=self.compactor,
        )

        if self.firewall:
            try:
                self.firewall.quarantine_check = lambda: self.quarantine_mode
                self.firewall.quarantine_mode = self.quarantine_mode
            except Exception:
                pass

        # 6. Start in-daemon autoDream consolidator on the persistent asyncio loop
        if self.memory_store is not None:
            self.consolidator = AutoDreamConsolidator(
                store=self.memory_store,
                audit_ledger=self.audit_ledger,
                embedding_engine=self.embedding_engine,
                gateway=self.gateway,
                is_busy_fn=lambda: self._active_turns > 0,
                is_quarantined_fn=lambda: self.quarantine_mode,
                obsidian_vault=self.obsidian_vault,
            )
            self.consolidator.start()

        self._running = True
        logger.info("CaelusCoreService started successfully (User SID: %s)", self.user_sid)

    async def stop(self) -> None:
        """Gracefully shuts down memory stores, audit ledgers, and releases mutex."""
        if not self._running:
            return

        self._running = False

        if self.consolidator is not None:
            try:
                await self.consolidator.stop()
            except Exception as exc:
                logger.debug("autoDream stop error: %s", exc)

        if self.memory_store:
            try:
                await asyncio.to_thread(self.memory_store.close)
            except Exception as e:
                logger.debug("Memory store close error: %s", e)

        if self.audit_ledger:
            try:
                self.audit_ledger.close()
            except Exception as e:
                logger.debug("Audit ledger close error: %s", e)

        if self._mutex_handle:
            release_instance_mutex(self._mutex_handle)
            self._mutex_handle = None

        logger.info("CaelusCoreService stopped cleanly.")

    async def clear_session(self, session_id: str = "default") -> None:
        """Clear in-memory history, SQLite session state, and per-session retrieval dedup."""
        self._session_histories.pop(session_id, None)
        if self.retriever is not None and hasattr(self.retriever, "reset_session_dedup"):
            self.retriever.reset_session_dedup(session_id)
        if self.memory_store is not None:
            await self.memory_store.clear_session(session_id)

    async def dispatch_turn(
        self,
        prompt: str,
        session_id: str = "default",
        routing_policy: Optional[RoutingPolicy] = None,
        allow_cloud_fallback: bool = False,
        companion_id: Optional[str] = None,
    ) -> AsyncIterator[TurnEvent]:
        """Dispatches a user turn through the cognitive orchestrator, streaming TurnEvents."""
        if not self._running:
            raise RuntimeError("CaelusCoreService is not running. Call start() before dispatching turns.")

        if companion_id:
            self.set_active_companion(companion_id)
        companion = self.get_active_companion()
        if not self.quarantine_mode and self.memory_store is not None:
            await companion.load_learned_traits(self.memory_store)

        if routing_policy is not None:
            self.gateway.policy = routing_policy
        elif allow_cloud_fallback:
            self.gateway.policy = RoutingPolicy.AUTO_FALLBACK
        else:
            self.gateway.policy = RoutingPolicy.LOCAL_ONLY

        # Load or initialize session history
        if session_id not in self._session_histories:
            history: List[ChatMessage] = []
            if self.memory_store:
                try:
                    loaded = await self.memory_store.load_session(session_id)
                    if loaded:
                        history = loaded
                except Exception as e:
                    logger.debug("Failed loading session history: %s", e)
            self._session_histories[session_id] = history
        else:
            history = self._session_histories[session_id]

        # Ensure companion persona system prompt is up-to-date at index 0
        persona_prompt = companion.build_system_prompt()
        if history and history[0].role == Role.SYSTEM:
            history[0] = ChatMessage(role=Role.SYSTEM, content=persona_prompt)
        else:
            history.insert(0, ChatMessage(role=Role.SYSTEM, content=persona_prompt))

        # Hybrid retrieval augmentation (blocked in Quarantine Mode)
        query = extract_user_query(prompt)
        augmented_prompt = prompt
        retrieved = []
        if not self.quarantine_mode and self.retriever and query:
            try:
                try:
                    retrieved = await self.retriever.retrieve(query, session_id=session_id, dedup_session=True)
                except TypeError:
                    retrieved = await self.retriever.retrieve(query)
                if retrieved:
                    augmented_prompt = assemble_user_message_content(prompt, retrieved)
            except Exception as ret_err:
                logger.warning("Hybrid retrieval error: %s", ret_err)

        user_msg = ChatMessage(role=Role.USER, content=augmented_prompt)
        history.append(user_msg)

        if self.orchestrator is None:
            self.orchestrator = AgentOrchestrator(
                gateway=self.gateway,
                firewall=self.firewall,
                compactor=self.compactor,
            )

        had_error = False
        self._active_turns += 1
        try:
            async for event in self.orchestrator.run_turn(history, session_id=session_id):
                if isinstance(event, TurnError):
                    had_error = True
                yield event
        except Exception:
            had_error = True
            raise
        finally:
            self._active_turns = max(0, self._active_turns - 1)
            if had_error:
                if history and history[-1] is user_msg:
                    history.pop()
                if retrieved and self.retriever is not None and hasattr(self.retriever, "unmark_surfaced"):
                    self.retriever.unmark_surfaced(session_id, retrieved)

        # Persist session & personality growth if completed without error
        if not had_error and self.memory_store:
            try:
                await self.memory_store.save_session(session_id, history)
            except Exception as s_err:
                logger.warning("Failed saving session history: %s", s_err)
            comp_cfg = getattr(self.cfg, "companion", None)
            growth_on = getattr(comp_cfg, "personality_growth_enabled", True) if comp_cfg is not None else True
            if not self.quarantine_mode and growth_on and query:
                from caelus.companions import extract_interaction_trait
                trait = extract_interaction_trait(query, companion.id)
                if trait and trait not in companion.learned_traits:
                    await companion.record_interaction_trait(self.memory_store, trait)
                    companion.learned_traits.append(trait)

    def health_check(self) -> Dict[str, Any]:
        """Returns structured health diagnostics for the running service daemon."""
        kg_stats = {"nodes": 0, "edges": 0}
        if (
            self.memory_store is not None
            and not getattr(self.memory_store, "_closed", False)
            and hasattr(self.memory_store, "get_kg_stats_sync")
        ):
            try:
                kg_stats = self.memory_store.get_kg_stats_sync()
            except RuntimeError:
                kg_stats = {"nodes": 0, "edges": 0}
        return {
            "status": "running" if self._running else "stopped",
            "user_sid": self.user_sid,
            "mutex_held": self._mutex_handle is not None,
            "gateway_policy": self.gateway.policy.value if hasattr(self.gateway, "policy") else "unknown",
            "memory_active": self.memory_store is not None,
            "active_turns": self._active_turns,
            "quarantine_mode": self.quarantine_mode,
            "autodream_cycles": getattr(self.consolidator, "cycles_completed", 0),
            "audit_ledger_locked": getattr(self.audit_ledger, "is_locked", False),
            "obsidian_enabled": self.obsidian_vault is not None,
            "kg_stats": kg_stats,
            "version": "1.0.0",
        }
