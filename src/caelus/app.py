"""CAELUS Headless Application Controller & Tauri Desktop Launcher."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from caelus.agent.orchestrator import is_complete_json_object, sanitize_error_message
from caelus.config import CaelusConfig, get_config, setup_logging
from caelus.core.bridge import (
    AgentWorker,
    CompanionState,
    HeadlessAgentWorker,
    HeadlessBridge,
    UIBridge,
)
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.memory.context_compactor import ContextCompactor
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.approval_manager import ApprovalRequest, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.security.log_scrubber import configure_centralized_logging
from caelus.types import Role

VoicePipeline: Any = None


def _get_voice_pipeline_cls() -> Any:
    global VoicePipeline
    if VoicePipeline is None:
        from caelus.speech.pipeline import VoicePipeline as _VP
        VoicePipeline = _VP
    return VoicePipeline

logger = logging.getLogger(__name__)

__all__ = [
    "AgentWorker",
    "CaelusApp",
    "CompanionState",
    "HeadlessAgentWorker",
    "HeadlessBridge",
    "UIBridge",
    "is_complete_json_object",
    "main",
    "sanitize_error_message",
]


class CaelusApp:
    """Headless master controller managing gateway, firewall, memory, voice, and worker lifecycle."""

    def __init__(
        self,
        cfg: Optional[CaelusConfig] = None,
        gateway: Optional[ModelGateway] = None,
        firewall: Optional[ExecutionFirewall] = None,
        enable_voice: bool = False,
        enable_companion_overlay: bool = False,
        enable_global_hotkeys: bool = False,
        enable_workspace_drawer: bool = False,
    ) -> None:
        self.cfg = cfg or get_config()
        try:
            setup_logging(getattr(self.cfg, "logging", None))
        except Exception as log_err:
            logger.warning("Centralized logging initialization deferred: %s", log_err)

        self.gateway = gateway or ModelGateway(policy=RoutingPolicy.LOCAL_ONLY)
        self.gateway.policy = RoutingPolicy.LOCAL_ONLY
        self.firewall = firewall or ExecutionFirewall(workspace_root=self.cfg.workspace_root, config=self.cfg)
        self.audit = self.firewall.audit_ledger
        self.quarantine_mode: bool = False
        self.tombstone_ledger: Optional[Any] = None

        self.enable_voice = enable_voice
        self.enable_companion_overlay = enable_companion_overlay
        self.enable_global_hotkeys = enable_global_hotkeys
        self.enable_workspace_drawer = enable_workspace_drawer

        # Initialize Memory subsystem
        self.memory_store: Optional[SQLiteMemoryStore] = None
        self.embedding_engine: Optional[EmbeddingEngine] = None
        self.retriever: Optional[HybridRetriever] = None
        self.compactor: Optional[ContextCompactor] = None
        self.memory_init_error: Optional[str] = None

        try:
            if not getattr(self.cfg, "memory", None):
                raise ValueError("Memory configuration is missing or disabled")
            from caelus.memory.tombstones import DeletionTombstoneLedger, TombstoneIntegrityError
            tomb_path = self.cfg.data_dir / "security" / "memory_deletions.db"
            self.tombstone_ledger = DeletionTombstoneLedger(tomb_path)
            try:
                self.tombstone_ledger.verify_integrity()
            except TombstoneIntegrityError as tomb_err:
                logger.critical("Tombstone ledger integrity failure in CaelusApp — Quarantine enabled: %s", tomb_err)
                self.quarantine_mode = True
                self.firewall.quarantine_mode = True
            self.memory_store = SQLiteMemoryStore(self.cfg.memory, tombstone_ledger=self.tombstone_ledger)
            if not self.quarantine_mode:
                self.memory_store._sync_reconcile_tombstones()
            self.embedding_engine = EmbeddingEngine(self.cfg.memory)
            self.retriever = HybridRetriever(
                store=self.memory_store,
                embedding_engine=self.embedding_engine,
                config=self.cfg.memory,
            )
            self.compactor = ContextCompactor(
                store=None if self.quarantine_mode else self.memory_store,
                config=self.cfg.memory,
            )
            try:
                if getattr(self.firewall, "memory_store", None) is None:
                    self.firewall.memory_store = self.memory_store
                if getattr(self.firewall, "retriever", None) is None:
                    self.firewall.retriever = self.retriever
            except Exception:
                pass
            logger.info("Memory subsystem initialized successfully.")
        except Exception as exc:
            self.memory_init_error = str(exc)
            self.quarantine_mode = True
            self.firewall.quarantine_mode = True
            logger.error("Failed to initialize memory subsystem (Quarantine enabled): %s", exc, exc_info=True)
            if self.memory_store:
                try:
                    self.memory_store.close()
                except Exception:
                    pass
            self.memory_store = None
            self.embedding_engine = None
            self.retriever = None
            self.compactor = None

        if self.enable_voice:
            try:
                vp_cls = _get_voice_pipeline_cls()
                self.voice_pipeline: Optional[Any] = vp_cls(
                    gateway=self.gateway,
                    retriever=self.retriever,
                    compactor=self.compactor,
                    firewall=self.firewall,
                    speech_config=self.cfg.speech,
                )
            except Exception:
                self.voice_pipeline = None
        else:
            self.voice_pipeline = None

        self.bridge = HeadlessBridge()
        if self.voice_pipeline and hasattr(self.voice_pipeline, "bridge"):
            self.voice_pipeline.bridge = self.bridge

        self.worker = HeadlessAgentWorker(
            self.gateway,
            self.bridge,
            firewall=self.firewall,
            voice_pipeline=self.voice_pipeline,
            retriever=self.retriever,
            compactor=self.compactor,
            memory_store=self.memory_store,
        )

        self._setup_approval_handler()
        self._connect_signals()

        # Restore active session into worker history
        if self.memory_store and not self.quarantine_mode:
            try:
                saved_messages = self.memory_store._sync_load_session("default")
                if saved_messages:
                    self.worker.history = list(saved_messages)
                    logger.info("Restored %d messages from previous active session.", len(saved_messages))
            except Exception as exc:
                logger.warning("Failed to restore active session on startup: %s", exc)

    def _setup_approval_handler(self) -> None:
        async def bridge_approval_handler(req: ApprovalRequest) -> ApprovalResponse:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            if hasattr(self.bridge, "companion_state_changed"):
                try:
                    self.bridge.companion_state_changed.emit(CompanionState.WAITING_APPROVAL.value)
                except Exception:
                    pass
            self.bridge.approval_requested.emit(req, future)
            return await future

        self.firewall.approval_manager.register_handler(bridge_approval_handler)

    def _connect_signals(self) -> None:
        self.bridge.user_message_sent.connect(self.worker.submit_user_message)
        self.bridge.ptt_clicked.connect(self.on_ptt_triggered)
        self.bridge.ptt_pressed.connect(self.on_ptt_pressed)
        self.bridge.ptt_released.connect(self.on_ptt_released)

    def on_ptt_pressed(self) -> None:
        if hasattr(self.worker, "start_push_to_talk"):
            self.worker.start_push_to_talk()
        elif hasattr(self.worker, "submit_listen"):
            self.worker.submit_listen()

    def on_ptt_released(self) -> None:
        if hasattr(self.worker, "stop_push_to_talk"):
            self.worker.stop_push_to_talk()

    def on_ptt_triggered(self) -> None:
        self.worker.submit_listen()

    def _on_settings_saved(self, settings: Dict[str, Any]) -> None:
        logger.info("Applying updated user settings: %s", settings)
        if self.voice_pipeline and hasattr(self.voice_pipeline, "tts") and self.voice_pipeline.tts:
            if "voice_id" in settings:
                self.voice_pipeline.tts.voice = settings["voice_id"]
            if "speech_speed" in settings:
                self.voice_pipeline.tts.speed = float(settings["speech_speed"])

    def quit(self) -> None:
        self.worker.stop()
        if self.voice_pipeline is not None:
            try:
                if hasattr(self.voice_pipeline, "capture") and hasattr(self.voice_pipeline.capture, "cancel"):
                    self.voice_pipeline.capture.cancel()
            except Exception:
                pass
        if self.memory_store:
            try:
                self.memory_store.close()
            except Exception:
                pass
        if getattr(self, "tombstone_ledger", None) is not None:
            try:
                self.tombstone_ledger.close()
            except Exception:
                pass

    def run(self) -> int:
        self.worker.start()
        return 0


def _find_tauri_executable() -> Optional[Path]:
    """Locate a built Tauri desktop binary or packaged side-by-side executable."""
    repo_root = Path(__file__).resolve().parents[2]
    candidates = [
        Path(sys.executable).resolve().parent / "caelus-desktop.exe",
        repo_root / "desktop" / "src-tauri" / "target" / "release" / "caelus-desktop.exe",
        repo_root / "desktop" / "src-tauri" / "target" / "debug" / "caelus-desktop.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    in_path = shutil.which("caelus-desktop")
    return Path(in_path) if in_path else None


def _is_valid_python_candidate(candidate: Path) -> bool:
    """Verifies candidate executable can run or import caelus.core.service safely."""
    name = candidate.name.lower()
    if not candidate.is_file():
        return False
    if name.startswith("caelus-daemon") or name == "caelus.exe":
        return True
    try:
        probe = subprocess.run(
            [str(candidate), "-c", "import caelus.core.service"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5.0,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0,
        )
        return probe.returncode == 0
    except Exception:
        return False


def _ensure_daemon_running(timeout_sec: float = 5.0) -> Optional[subprocess.Popen]:
    """Ensure CaelusCoreService Named Pipe is listening before launching desktop UI."""
    from caelus.ipc import NamedPipeClient, PipeConnectionError

    client = NamedPipeClient(timeout=0.4)
    try:
        client.connect()
        client.health_check()
        client.close()
        return None
    except PipeConnectionError:
        client.close()
    except Exception:
        client.close()

    repo_root = Path(__file__).resolve().parents[2]
    exe_dir = Path(sys.executable).resolve().parent
    candidates: list[tuple[list[str], Path]] = [
        ([str(exe_dir / "caelus-daemon.exe"), "daemon", "start"], exe_dir / "caelus-daemon.exe"),
        ([str(repo_root / ".venv" / "Scripts" / "python.exe"), "-m", "caelus", "daemon", "start"], repo_root / ".venv" / "Scripts" / "python.exe"),
        ([sys.executable, "-m", "caelus", "daemon", "start"], Path(sys.executable)),
    ]
    cmd: Optional[list[str]] = None
    for candidate_cmd, exe_path in candidates:
        if _is_valid_python_candidate(exe_path):
            cmd = candidate_cmd
            break
    if cmd is None:
        logger.error("No valid Python/daemon executable found to start CaelusCoreService.")
        return None

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    boot_log_dir = Path.home() / ".caelus" / "logs"
    boot_log_dir.mkdir(parents=True, exist_ok=True)
    boot_log_path = boot_log_dir / "daemon_boot.log"
    stderr_handle = open(boot_log_path, "w", encoding="utf-8", errors="replace")
    spawn_env = dict(os.environ)
    spawn_env["CAELUS_DAEMON_QUIET_STDERR"] = "1"
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=stderr_handle,
            env=spawn_env,
            creationflags=creationflags,
        )
    finally:
        stderr_handle.close()

    deadline = time.monotonic() + timeout_sec
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            try:
                err_tail = boot_log_path.read_text(encoding="utf-8", errors="replace")[-1000:]
            except Exception:
                err_tail = ""
            logger.error("Caelus daemon exited during startup (code=%s): %s", proc.returncode, err_tail)
            break
        probe = NamedPipeClient(timeout=0.2)
        try:
            probe.connect()
            probe.close()
            return proc
        except Exception:
            probe.close()
            time.sleep(0.1)
    return proc


def main() -> None:
    """Launch the CaelusCoreService daemon alongside the Tauri desktop shell."""
    try:
        configure_centralized_logging()
    except Exception:
        pass

    tauri_exe = _find_tauri_executable()
    if tauri_exe is not None:
        _ensure_daemon_running()
        proc = subprocess.run([str(tauri_exe), *sys.argv[1:]], check=False)
        sys.exit(proc.returncode)

    from caelus.cli import main as cli_main

    logger.warning(
        "Built Tauri binary (caelus-desktop.exe) not found; falling back to `caelus daemon start`. "
        "Run `npm run tauri dev --prefix desktop` to launch the development UI."
    )
    sys.argv = [sys.argv[0], "daemon", "start"]
    cli_main()


if __name__ == "__main__":
    main()
