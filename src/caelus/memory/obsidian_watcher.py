"""Real-time debounced Obsidian vault filesystem watcher and sync coordinator."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import threading
from typing import Any, Awaitable, Callable, Dict, Optional

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from caelus.memory.obsidian import ObsidianVault, _is_reparse_or_link

logger = logging.getLogger(__name__)


class _ObsidianWatchHandler(FileSystemEventHandler):
    """Forwards non-excluded Markdown filesystem events to ObsidianSyncCoordinator."""

    def __init__(self, coordinator: "ObsidianSyncCoordinator") -> None:
        super().__init__()
        self._coordinator = coordinator

    def _handle(self, event: FileSystemEvent) -> None:
        if getattr(event, "is_directory", False):
            return
        src_path = getattr(event, "src_path", None)
        dest_path = getattr(event, "dest_path", None)
        for p in (src_path, dest_path):
            if p and str(p).lower().endswith(".md"):
                self._coordinator._notify_file_event(Path(str(p)))

    def on_created(self, event: FileSystemEvent) -> None:
        self._handle(event)

    def on_modified(self, event: FileSystemEvent) -> None:
        self._handle(event)

    def on_deleted(self, event: FileSystemEvent) -> None:
        self._handle(event)

    def on_moved(self, event: FileSystemEvent) -> None:
        self._handle(event)


class ObsidianSyncCoordinator:
    """Coordinates startup hash scan + debounced watchdog incremental Obsidian sync."""

    def __init__(
        self,
        vault: ObsidianVault,
        store: Any,
        sync_mode: str = "auto_watch",
        debounce_ms: int = 500,
        is_busy_fn: Optional[Callable[[], bool]] = None,
        is_quarantined_fn: Optional[Callable[[], bool]] = None,
        on_synced_callback: Optional[Callable[[Dict[str, int]], Awaitable[None] | None]] = None,
    ) -> None:
        self.vault = vault
        self.store = store
        self.sync_mode = sync_mode
        self.debounce_sec = max(0.05, float(debounce_ms) / 1000.0)
        self._is_busy_fn = is_busy_fn or (lambda: False)
        self._is_quarantined_fn = is_quarantined_fn or (lambda: False)
        self.on_synced_callback = on_synced_callback

        self._observer: Optional[Any] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._timer_lock = threading.Lock()
        self._debounce_timer: Optional[threading.Timer] = None
        self._sync_lock = asyncio.Lock()
        self._pending_sync = False
        self.total_syncs = 0
        self.last_stats: Dict[str, int] = {"scanned": 0, "updated": 0, "skipped": 0}

    def _is_eligible_path(self, fpath: Path) -> bool:
        try:
            if _is_reparse_or_link(fpath):
                return False
            resolved = fpath.resolve() if fpath.exists() else (fpath.parent.resolve() / fpath.name)
            rel = resolved.relative_to(self.vault.vault_path)
            return not self.vault._is_excluded_rel(rel)
        except Exception:
            return False

    def _notify_file_event(self, fpath: Path) -> None:
        if self.sync_mode != "auto_watch" or self._is_quarantined_fn():
            return
        if not self._is_eligible_path(fpath):
            return
        with self._timer_lock:
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
            timer = threading.Timer(self.debounce_sec, self._schedule_async_sync)
            timer.daemon = True
            self._debounce_timer = timer
            timer.start()

    def _schedule_async_sync(self) -> None:
        with self._timer_lock:
            self._debounce_timer = None
        if self._loop is None or not self._loop.is_running():
            return
        try:
            asyncio.run_coroutine_threadsafe(self.sync_now(), self._loop)
        except Exception as exc:
            logger.debug("Failed scheduling Obsidian sync: %s", exc)

    async def sync_now(self, force: bool = False) -> Dict[str, int]:
        """Runs incremental vault sync under async lock, respecting quarantine and sync_mode."""
        if self.store is None or not self.vault.is_available():
            return {"scanned": 0, "updated": 0, "skipped": 0}
        if self._is_quarantined_fn():
            return {"scanned": 0, "updated": 0, "skipped": 0}
        if not force and self.sync_mode == "paused":
            return {"scanned": 0, "updated": 0, "skipped": 0}
        if not force and self._is_busy_fn():
            self._pending_sync = True
            return {"scanned": 0, "updated": 0, "skipped": 0}

        async with self._sync_lock:
            self._pending_sync = False
            stats = await self.vault.sync_vault_to_store(self.store)
            self.last_stats = dict(stats)
            self.total_syncs += 1
            if self.on_synced_callback is not None:
                try:
                    res = self.on_synced_callback(stats)
                    if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
                        await res
                except Exception as cb_err:
                    logger.debug("Obsidian sync callback failed: %s", cb_err)
            return stats

    def start(self, loop: Optional[asyncio.AbstractEventLoop] = None) -> bool:
        """Starts the watchdog observer if sync_mode == 'auto_watch' and vault exists."""
        if self.sync_mode != "auto_watch" or not self.vault.is_available():
            return False
        if self._observer is not None:
            return True
        self._loop = loop or asyncio.get_running_loop()
        obs = Observer()
        handler = _ObsidianWatchHandler(self)
        obs.schedule(handler, str(self.vault.vault_path), recursive=True)
        obs.daemon = True
        obs.start()
        self._observer = obs
        return True

    async def stop(self) -> None:
        """Stops any pending debounce timer and shuts down the watchdog observer."""
        with self._timer_lock:
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
                self._debounce_timer = None
        if self._observer is not None:
            obs = self._observer
            self._observer = None
            try:
                obs.stop()
                await asyncio.to_thread(obs.join, 2.0)
            except Exception as exc:
                logger.debug("Obsidian watcher stop error: %s", exc)
