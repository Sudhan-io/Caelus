"""HMAC-chained M3 deletion tombstone ledger preventing memory resurrection."""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from caelus.security.audit_ledger import _dpapi_protect, _dpapi_unprotect
from caelus.security.sync_root import SyncRootBackend, WindowsRegistrySyncRoot


def normalize_content_hash(content: str) -> str:
    normalized = " ".join((content or "").strip().split())
    return hashlib.sha256(normalized.encode("utf-8", errors="replace")).hexdigest()


class TombstoneIntegrityError(RuntimeError):
    """Raised when memory_deletions.db fails HMAC chain or HKCU sync-root verification."""


class DeletionTombstoneLedger:
    """Append-only HMAC-chained tombstone ledger backed by HKCU sync-root anchor."""

    GENESIS_HMAC = "0" * 64

    def __init__(
        self,
        db_path: Path,
        hmac_key: Optional[bytes] = None,
        sync_root: Optional[SyncRootBackend] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._key = hmac_key if hmac_key is not None else self._load_or_create_key(self.db_path.parent / "tombstone.key")
        if sync_root is not None:
            self.sync_root: SyncRootBackend = sync_root
        else:
            from caelus.security.sync_root import SYNC_ROOT_KEY_PATH
            scope_id = hashlib.sha256(str(self.db_path.parent.resolve()).lower().encode("utf-8")).hexdigest()[:16]
            self.sync_root = WindowsRegistrySyncRoot(subkey=f"{SYNC_ROOT_KEY_PATH}\\ledgers\\{scope_id}")
        self._lock = threading.RLock()
        self.is_locked = False
        self._conn = sqlite3.connect(str(self.db_path), timeout=30.0, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    @staticmethod
    def _load_or_create_key(key_path: Path) -> bytes:
        if key_path.exists():
            raw = key_path.read_bytes()
            if not raw:
                raise TombstoneIntegrityError("Tombstone key file is empty/corrupt.")
            try:
                unprotected = _dpapi_unprotect(raw)
                if len(unprotected) >= 32:
                    return unprotected[:32]
            except Exception:
                # Backward compatibility for legacy raw 32-byte key on disk
                if len(raw) == 32:
                    return raw
            raise TombstoneIntegrityError("Tombstone key file is invalid or failed DPAPI unprotect.")
        key = os.urandom(32)
        if os.name == "nt":
            key_path.write_bytes(_dpapi_protect(key))
        else:
            key_path.write_bytes(key)
        return key

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode = WAL;")
            self._conn.execute("PRAGMA synchronous = FULL;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS deletion_tombstones (
                    seq INTEGER PRIMARY KEY,
                    record_id TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    source_uri_hash TEXT NOT NULL DEFAULT '',
                    deleted_at REAL NOT NULL,
                    prev_hmac TEXT NOT NULL,
                    entry_hmac TEXT NOT NULL
                );
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tomb_record_id ON deletion_tombstones(record_id);"
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_tomb_content_hash ON deletion_tombstones(content_hash);"
            )

    def _compute_hmac(
        self,
        seq: int,
        record_id: str,
        content_hash: str,
        source_uri_hash: str,
        deleted_at: float,
        prev_hmac: str,
    ) -> str:
        msg = f"{seq}|{record_id}|{content_hash}|{source_uri_hash}|{deleted_at:.6f}|{prev_hmac}".encode("utf-8")
        return hmac.new(self._key, msg, hashlib.sha256).hexdigest()

    def record_deletion(
        self,
        record_id: str,
        content: str = "",
        source_uri: str = "",
    ) -> int:
        content_hash = normalize_content_hash(content) if (content and content.strip()) else ""
        source_uri_hash = (
            hashlib.sha256(source_uri.encode("utf-8", errors="replace")).hexdigest()
            if source_uri
            else ""
        )
        now = round(time.time(), 6)
        with self._lock:
            if self.is_locked:
                raise TombstoneIntegrityError("Tombstone ledger is locked due to integrity violation.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                row = cur.execute(
                    "SELECT seq, entry_hmac FROM deletion_tombstones ORDER BY seq DESC LIMIT 1;"
                ).fetchone()
                next_seq = (int(row["seq"]) + 1) if row else 1
                prev_hmac = str(row["entry_hmac"]) if row else self.GENESIS_HMAC
                entry_hmac = self._compute_hmac(
                    next_seq, record_id, content_hash, source_uri_hash, now, prev_hmac
                )
                cur.execute(
                    """
                    INSERT INTO deletion_tombstones
                        (seq, record_id, content_hash, source_uri_hash, deleted_at, prev_hmac, entry_hmac)
                    VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (next_seq, record_id, content_hash, source_uri_hash, now, prev_hmac, entry_hmac),
                )
                anchor = self.sync_root.read_anchor()
                epoch = int(anchor.get("memory_epoch") or 1)
                self.sync_root.write_anchor(seq=next_seq, tail_hmac=entry_hmac, memory_epoch=epoch)
                cur.execute("COMMIT;")
                return next_seq
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def verify_integrity(self) -> Tuple[int, str]:
        """Verifies full HMAC chain and HKCU sync-root anchor. Fails closed on tamper or truncation."""
        with self._lock:
            try:
                try:
                    anchor = self.sync_root.read_anchor()
                except Exception as exc:
                    raise TombstoneIntegrityError(f"Sync-root anchor read failed: {exc}") from exc

                anchor_seq = int(anchor.get("seq") or 0)
                anchor_tail = str(anchor.get("tail_hmac") or "")

                rows = self._conn.execute(
                    "SELECT seq, record_id, content_hash, source_uri_hash, deleted_at, prev_hmac, entry_hmac "
                    "FROM deletion_tombstones ORDER BY seq ASC;"
                ).fetchall()

                expected_prev = self.GENESIS_HMAC
                expected_seq = 1
                tail_hmac = self.GENESIS_HMAC
                last_seq = 0
                anchor_row_hmac: Optional[str] = None
                for r in rows:
                    seq = int(r["seq"])
                    if seq != expected_seq:
                        raise TombstoneIntegrityError(
                            f"Tombstone sequence gap/tamper: expected {expected_seq}, got {seq}"
                        )
                    if str(r["prev_hmac"]) != expected_prev:
                        raise TombstoneIntegrityError(
                            f"Tombstone prev_hmac mismatch at seq {seq}"
                        )
                    calc = self._compute_hmac(
                        seq,
                        str(r["record_id"]),
                        str(r["content_hash"]),
                        str(r["source_uri_hash"]),
                        float(r["deleted_at"]),
                        expected_prev,
                    )
                    if not hmac.compare_digest(calc, str(r["entry_hmac"])):
                        raise TombstoneIntegrityError(f"Tombstone entry_hmac invalid at seq {seq}")
                    if seq == anchor_seq:
                        anchor_row_hmac = calc
                    expected_prev = calc
                    tail_hmac = calc
                    last_seq = seq
                    expected_seq += 1

                if anchor_seq > last_seq:
                    raise TombstoneIntegrityError(
                        f"Tombstone ledger truncated/rolled back: HKCU seq={anchor_seq} > ledger seq={last_seq}"
                    )
                if last_seq > 0 and anchor_seq == 0:
                    raise TombstoneIntegrityError(
                        "HKCU sync-root anchor missing while tombstone ledger is non-empty."
                    )
                if anchor_seq > 0:
                    if not anchor_tail or anchor_row_hmac is None or not hmac.compare_digest(anchor_tail, anchor_row_hmac):
                        raise TombstoneIntegrityError("Tombstone anchor HMAC does not match HKCU sync-root anchor")
                self.is_locked = False
                return last_seq, tail_hmac
            except TombstoneIntegrityError:
                self.is_locked = True
                raise

    def is_tombstoned(self, record_id: str, content: str = "") -> bool:
        c_hash = normalize_content_hash(content) if (content and content.strip()) else ""
        with self._lock:
            if c_hash:
                row = self._conn.execute(
                    "SELECT 1 FROM deletion_tombstones WHERE record_id = ? OR (content_hash != '' AND content_hash = ?) LIMIT 1;",
                    (record_id, c_hash),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT 1 FROM deletion_tombstones WHERE record_id = ? LIMIT 1;",
                    (record_id,),
                ).fetchone()
            return row is not None

    def get_tombstoned_sets(self) -> Tuple[Set[str], Set[str]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT record_id, content_hash FROM deletion_tombstones;"
            ).fetchall()
            ids = {str(r["record_id"]) for r in rows if r["record_id"]}
            hashes = {str(r["content_hash"]) for r in rows if r["content_hash"]}
            return ids, hashes

    def get_tombstoned_source_hashes(self) -> Set[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT source_uri_hash FROM deletion_tombstones WHERE source_uri_hash != '';"
            ).fetchall()
            return {str(r["source_uri_hash"]) for r in rows if r["source_uri_hash"]}

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM deletion_tombstones;").fetchone()
            return int(row["cnt"]) if row else 0

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
