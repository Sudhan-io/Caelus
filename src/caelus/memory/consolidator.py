"""In-daemon idle memory consolidator (autoDream) with quarantine & provenance awareness."""

from __future__ import annotations

import asyncio
import logging
import math
import re
import time
from typing import Any, Callable, Dict, List, Optional

from caelus.memory.embedding import cosine_similarity
from caelus.security.tool_registry import PermissionTier
from caelus.types import MemoryRecord

logger = logging.getLogger(__name__)


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


def _token_set(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9_]+", _normalize_text(text))
        if len(t) > 2
    }


def compute_decayed_salience(record: MemoryRecord, now: Optional[float] = None, half_life_days: float = 30.0) -> float:
    """Computes age-decayed salience [0.0..1.0] for unpinned records."""
    base = float(getattr(record, "salience", 0.5))
    created = float(getattr(record, "created_at", 0.0) or 0.0)
    if created <= 0 or half_life_days <= 0:
        return base
    ref = time.time() if now is None else now
    age_days = max(0.0, (ref - created) / 86400.0)
    decay = math.pow(0.5, age_days / half_life_days)
    return round(max(0.0, min(1.0, base * decay)), 4)


def _looks_contradictory(older: MemoryRecord, newer: MemoryRecord) -> bool:
    """Detects likely factual contradiction between two active records in the same category."""
    if _normalize_text(older.content) == _normalize_text(newer.content):
        return False
    older_subj = (older.metadata or {}).get("subject_key")
    newer_subj = (newer.metadata or {}).get("subject_key")
    if older_subj and newer_subj and older_subj == newer_subj:
        return True
    if bool((newer.metadata or {}).get("is_correction")):
        t_old = _token_set(older.content)
        t_new = _token_set(newer.content)
        if t_old and t_new:
            overlap = len(t_old & t_new) / max(1, min(len(t_old), len(t_new)))
            if overlap >= 0.45:
                return True
    return False


class AutoDreamConsolidator:
    """Background memory consolidator scheduled inside CaelusCoreService's asyncio loop.

    Design invariants:
    - Fails closed whenever AuditLedger is locked (zero un-audited hard deletes).
    - Immediately yields/pauses whenever active_turns > 0 or quarantine_mode is active.
    - Queries non-archive records so conversation_history cannot starve consolidation.
    - Executes lineage + delete atomically per consolidated record.
    - Uses local-only model routing by default unless `allow_cloud_background=True`.
    """

    def __init__(
        self,
        store: Any,
        audit_ledger: Optional[Any] = None,
        embedding_engine: Optional[Any] = None,
        gateway: Optional[Any] = None,
        is_busy_fn: Optional[Callable[[], bool]] = None,
        is_quarantined_fn: Optional[Callable[[], bool]] = None,
        interval_sec: float = 60.0,
        batch_size: int = 10,
        allow_cloud_background: bool = False,
        obsidian_vault: Optional[Any] = None,
    ) -> None:
        self.store = store
        self.audit_ledger = audit_ledger
        self.embedding_engine = embedding_engine
        self.gateway = gateway
        self._is_busy_fn = is_busy_fn or (lambda: False)
        self._is_quarantined_fn = is_quarantined_fn or (lambda: False)
        self.interval_sec = max(1.0, float(interval_sec))
        self.batch_size = max(1, int(batch_size))
        self.allow_cloud_background = bool(allow_cloud_background)
        self.obsidian_vault = obsidian_vault
        self._task: Optional[asyncio.Task] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop_event = asyncio.Event()
        self.cycles_completed = 0
        self.records_consolidated = 0
        self.records_superseded = 0

    def should_pause(self) -> bool:
        """Returns True if consolidation must pause (busy, quarantined, or locked audit ledger)."""
        if getattr(self.audit_ledger, "is_locked", False):
            return True
        return bool(self._is_busy_fn() or self._is_quarantined_fn())

    def start(self) -> None:
        """Start the background consolidator task on the running asyncio loop."""
        if self._task is not None and not self._task.done():
            return
        self._loop = asyncio.get_running_loop()
        self._stop_event = asyncio.Event()
        self._task = asyncio.create_task(self._run_loop(), name="caelus-autodream")

    async def stop(self) -> None:
        """Gracefully cancel and await the background consolidator task across threads/loops."""
        if self._task is None:
            return
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        if self._loop is not None and self._loop is not current_loop and self._loop.is_running():
            import threading

            done_evt = threading.Event()
            task_ref = self._task

            def _cancel_and_signal() -> None:
                self._stop_event.set()
                if not task_ref.done():
                    task_ref.add_done_callback(lambda _t: done_evt.set())
                    task_ref.cancel()
                else:
                    done_evt.set()

            self._loop.call_soon_threadsafe(_cancel_and_signal)
            await asyncio.to_thread(done_evt.wait, 2.0)
            self._task = None
            return

        self._stop_event.set()
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self.interval_sec)
                break
            except asyncio.TimeoutError:
                pass

            if self.should_pause():
                continue

            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("autoDream cycle error: %s", exc)

    async def run_once(self) -> Dict[str, int]:
        """Run one small batched consolidation pass, yielding if busy, quarantined, or locked."""
        if self.store is None or self.should_pause():
            return {"processed": 0, "consolidated": 0, "superseded": 0}

        try:
            records: List[MemoryRecord] = await self.store.async_list_recent_memories(
                limit=max(25, self.batch_size * 3),
                exclude_categories=["conversation_history", "obsidian_note"],
            )
        except TypeError:
            records = await self.store.async_list_recent_memories(limit=max(25, self.batch_size * 3))

        if len(records) < 2:
            if self.obsidian_vault is not None and not self.should_pause():
                await self._sync_and_export_obsidian(records)
            self.cycles_completed += 1
            return {"processed": len(records), "consolidated": 0, "superseded": 0}

        seen_by_cat: Dict[tuple[str, str], MemoryRecord] = {}
        consolidated_count = 0
        deleted_ids: set[str] = set()

        for rec in records:
            if self.should_pause():
                break
            if rec.category in ("conversation_history", "obsidian_note"):
                continue

            key = (str(rec.category).strip().lower(), _normalize_text(rec.content))
            if not key[1]:
                continue

            if key not in seen_by_cat:
                seen_by_cat[key] = rec
                continue

            canonical = seen_by_cat[key]
            if canonical.id == rec.id:
                continue

            # Fail closed on audit ledger lock/failure BEFORE hard deletion
            if self.audit_ledger is not None:
                if getattr(self.audit_ledger, "is_locked", False):
                    break
                try:
                    self.audit_ledger.append_event(
                        session_id="autodream",
                        turn_id=f"dream-{int(time.time())}",
                        tool_name="autoDream",
                        arguments={"deleted_id": rec.id, "canonical_id": canonical.id},
                        tier=PermissionTier.TIER_1_READ_ONLY,
                        decision="ALLOW",
                        outcome="PENDING",
                        action_type="MEMORY_HARD_DELETE",
                    )
                except Exception as audit_err:
                    logger.warning("Audit ledger append failed during autoDream; aborting delete: %s", audit_err)
                    break

            if self.should_pause():
                break

            if hasattr(self.store, "consolidate_record"):
                deleted = await self.store.consolidate_record(
                    source_id=rec.id,
                    target_id=canonical.id,
                    relation="consolidated_into",
                    reason="autoDream exact-normalized deduplication",
                )
            else:
                if hasattr(self.store, "record_lineage"):
                    await self.store.record_lineage(
                        source_id=rec.id,
                        target_id=canonical.id,
                        relation="consolidated_into",
                        reason="autoDream exact-normalized deduplication",
                    )
                deleted = await self.store.delete(rec.id)

            if deleted:
                deleted_ids.add(rec.id)
                consolidated_count += 1
                self.records_consolidated += 1

            if self.audit_ledger is not None and not getattr(self.audit_ledger, "is_locked", False):
                try:
                    self.audit_ledger.append_event(
                        session_id="autodream",
                        turn_id=f"dream-{int(time.time())}",
                        tool_name="autoDream",
                        arguments={"deleted_id": rec.id, "canonical_id": canonical.id},
                        tier=PermissionTier.TIER_1_READ_ONLY,
                        decision="ALLOW",
                        outcome="SUCCESS" if deleted else "FAILED",
                        action_type="MEMORY_HARD_DELETE",
                    )
                except Exception as audit_err:
                    logger.warning("Audit ledger post-delete append failed: %s", audit_err)

            if consolidated_count >= self.batch_size:
                break

        # Semantic duplicate merge + contradiction supersession among surviving active records
        surviving_records = [r for r in records if r.id not in deleted_ids]
        superseded_count = 0
        superseded_ids: set[str] = set()
        embedding_cache: Dict[str, Optional[List[float]]] = {}
        audit_aborted = False

        async def _get_embedding(rec: MemoryRecord) -> Optional[List[float]]:
            if rec.id in embedding_cache:
                return embedding_cache[rec.id]
            vec = await self.embedding_engine.embed_text_async(rec.content)
            embedding_cache[rec.id] = vec
            return vec

        # Sort newest-first so newer assertions supersede older contradictory ones
        ordered = sorted(surviving_records, key=lambda r: float(getattr(r, "created_at", 0.0) or 0.0), reverse=True)
        for i, newer in enumerate(ordered):
            if audit_aborted or self.should_pause() or (consolidated_count + superseded_count) >= self.batch_size:
                break
            if newer.id in superseded_ids or newer.id in deleted_ids:
                continue
            if newer.category in ("conversation_history", "obsidian_note", "companion_personality"):
                continue

            for older in ordered[i + 1 :]:
                if audit_aborted or self.should_pause() or (consolidated_count + superseded_count) >= self.batch_size:
                    break
                if older.id in superseded_ids or older.id in deleted_ids:
                    continue
                if str(older.category).strip().lower() != str(newer.category).strip().lower():
                    continue

                if _looks_contradictory(older, newer) and hasattr(self.store, "supersede_memory"):
                    if await self.store.supersede_memory(
                        old_id=older.id,
                        new_id=newer.id,
                        reason="autoDream_contradiction_resolution",
                    ):
                        superseded_ids.add(older.id)
                        superseded_count += 1
                        self.records_superseded += 1
                    continue

                # Optional semantic duplicate check via embedding engine
                if (
                    self.embedding_engine is not None
                    and hasattr(self.embedding_engine, "is_available")
                    and self.embedding_engine.is_available()
                    and hasattr(self.store, "consolidate_record")
                ):
                    try:
                        v1 = await _get_embedding(newer)
                        v2 = await _get_embedding(older)
                        if v1 and v2 and cosine_similarity(v1, v2) >= 0.92:
                            if self.audit_ledger is not None:
                                if getattr(self.audit_ledger, "is_locked", False):
                                    audit_aborted = True
                                    break
                                try:
                                    self.audit_ledger.append_event(
                                        session_id="autodream",
                                        turn_id=f"dream-{int(time.time())}",
                                        tool_name="autoDream",
                                        arguments={"deleted_id": older.id, "canonical_id": newer.id},
                                        tier=PermissionTier.TIER_1_READ_ONLY,
                                        decision="ALLOW",
                                        outcome="PENDING",
                                        action_type="MEMORY_HARD_DELETE",
                                    )
                                except Exception as audit_err:
                                    logger.warning(
                                        "Audit ledger append failed during semantic autoDream merge; aborting delete: %s",
                                        audit_err,
                                    )
                                    audit_aborted = True
                                    break

                            if self.should_pause():
                                break

                            deleted = await self.store.consolidate_record(
                                source_id=older.id,
                                target_id=newer.id,
                                relation="consolidated_into",
                                reason="autoDream semantic similarity merge",
                            )
                            if deleted:
                                deleted_ids.add(older.id)
                                consolidated_count += 1
                                self.records_consolidated += 1

                            if self.audit_ledger is not None and not getattr(self.audit_ledger, "is_locked", False):
                                try:
                                    self.audit_ledger.append_event(
                                        session_id="autodream",
                                        turn_id=f"dream-{int(time.time())}",
                                        tool_name="autoDream",
                                        arguments={"deleted_id": older.id, "canonical_id": newer.id},
                                        tier=PermissionTier.TIER_1_READ_ONLY,
                                        decision="ALLOW",
                                        outcome="SUCCESS" if deleted else "FAILED",
                                        action_type="MEMORY_HARD_DELETE",
                                    )
                                except Exception as audit_err:
                                    logger.warning("Audit ledger post-delete append failed: %s", audit_err)
                    except Exception as sem_err:
                        logger.debug("Semantic consolidation skipped: %s", sem_err)

        if self.obsidian_vault is not None and not self.should_pause():
            surviving = [r for r in records if r.id not in deleted_ids and r.id not in superseded_ids]
            await self._sync_and_export_obsidian(surviving)

        self.cycles_completed += 1
        return {
            "processed": len(records),
            "consolidated": consolidated_count,
            "superseded": superseded_count,
        }

    async def _sync_and_export_obsidian(self, records: List[MemoryRecord]) -> None:
        """Sync Obsidian vault notes/edges and export curated non-history memories."""
        try:
            await self.obsidian_vault.sync_vault_to_store(self.store)
            if getattr(getattr(self.obsidian_vault, "config", None), "auto_export_memories", False):
                for rec in records[: self.batch_size]:
                    if self.should_pause():
                        break
                    if rec.category not in ("conversation_history", "obsidian_note"):
                        await asyncio.to_thread(self.obsidian_vault.export_memory_to_vault, rec)
        except Exception as obs_err:
            logger.debug("Obsidian vault background sync skipped: %s", obs_err)
