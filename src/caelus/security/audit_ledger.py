"""Tamper-Evident HMAC-SHA-256 Audit Ledger with Tail Checkpointing & DPAPI Key Storage."""

from __future__ import annotations

import atexit
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import weakref
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

import sys
import ctypes
from ctypes import wintypes

try:
    import keyring
    from keyring.errors import NoKeyringError as _KeyringNoBackendError
except Exception:
    keyring = None
    _KeyringNoBackendError = ()  # type: ignore[assignment,misc]

from caelus.protocols import CaelusError
from caelus.security.tool_registry import PermissionTier
from caelus.win32_types import configure_crypt32, configure_kernel32

logger = logging.getLogger(__name__)
_active_ledgers = weakref.WeakSet()


def _cleanup_all_ledgers() -> None:
    """Closes all active audit ledger checkpoint connections deterministically upon process exit."""
    for ledger in list(_active_ledgers):
        try:
            ledger.close()
        except Exception:
            pass


atexit.register(_cleanup_all_ledgers)

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_byte)),
    ]


def _dpapi_protect(data: bytes) -> bytes:
    """Encrypts bytes using Windows DPAPI CryptProtectData."""
    if sys.platform != "win32":
        raise OSError("DPAPI is only supported on Windows.")

    data_in = _DATA_BLOB()
    data_in.cbData = len(data)
    data_in.pbData = ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_byte))
    data_out = _DATA_BLOB()

    # dwFlags = 1: CRYPTPROTECT_UI_FORBIDDEN
    res = configure_crypt32(ctypes.WinDLL("crypt32", use_last_error=True), _DATA_BLOB).CryptProtectData(
        ctypes.byref(data_in),
        "caelus_master_key",
        None,
        None,
        None,
        1,
        ctypes.byref(data_out),
    )
    if not res:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        configure_kernel32(ctypes.WinDLL("kernel32", use_last_error=True)).LocalFree(ctypes.cast(data_out.pbData, wintypes.HANDLE))


def _dpapi_unprotect(data: bytes) -> bytes:
    """Decrypts bytes using Windows DPAPI CryptUnprotectData."""
    if sys.platform != "win32":
        raise OSError("DPAPI is only supported on Windows.")

    data_in = _DATA_BLOB()
    data_in.cbData = len(data)
    data_in.pbData = ctypes.cast(ctypes.create_string_buffer(data, len(data)), ctypes.POINTER(ctypes.c_byte))
    data_out = _DATA_BLOB()

    # dwFlags = 1: CRYPTPROTECT_UI_FORBIDDEN
    res = configure_crypt32(ctypes.WinDLL("crypt32", use_last_error=True), _DATA_BLOB).CryptUnprotectData(
        ctypes.byref(data_in),
        None,
        None,
        None,
        None,
        1,
        ctypes.byref(data_out),
    )
    if not res:
        raise ctypes.WinError()
    try:
        return ctypes.string_at(data_out.pbData, data_out.cbData)
    finally:
        configure_kernel32(ctypes.WinDLL("kernel32", use_last_error=True)).LocalFree(ctypes.cast(data_out.pbData, wintypes.HANDLE))

SENSITIVE_KEY_SUBSTRINGS = (
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "token",
    "access_token",
    "refresh_token",
    "auth",
    "authorization",
    "bearer",
    "private_key",
    "credential",
    "cookie",
    "passphrase",
)

SECRET_VALUE_PATTERNS = [
    re.compile(r"sk-[a-zA-Z0-9_\-]{20,}", re.IGNORECASE),
    re.compile(r"gh[pousr]_[a-zA-Z0-9]{36}", re.IGNORECASE),
    re.compile(r"\b(?:AKIA|ABIA|ACCA|ASIA)[0-9A-Z]{16}\b"),
    re.compile(r"Bearer\s+[a-zA-Z0-9_\-\.]+", re.IGNORECASE),
    re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----[\s\S]*?-----END [A-Z ]+ PRIVATE KEY-----"),
    re.compile(
        r"(?i)([?&](?:api_?key|access_token|refresh_token|id_token|auth_token|client_secret|token|secret|password|passwd|passphrase|auth|signature|sig|sas|key|code|X-Amz-Security-Token|X-Amz-Signature)=)([^&#\s]+)"
    ),
    re.compile(
        r"(?i)([A-Za-z0-9_.-]*(?:passphrase|password|passwd|secret|token|api[_-]?key)[\"']?\s*[:=]\s*)(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s'\",;&}]+)"
    ),
]


def sanitize_audit_arguments(data: Any, tool_name: Optional[str] = None) -> Any:
    """Recursively scrub sensitive keys and secret token patterns from audit arguments."""
    if isinstance(data, dict):
        sanitized: Dict[str, Any] = {}
        for k, v in data.items():
            k_lower = str(k).lower()
            if (tool_name == "uia_type_field" and k_lower in ("text", "value")) or any(
                s in k_lower for s in SENSITIVE_KEY_SUBSTRINGS
            ):
                sanitized[k] = "[REDACTED]"
            else:
                sanitized[k] = sanitize_audit_arguments(v, tool_name=tool_name)
        return sanitized
    elif isinstance(data, list):
        return [sanitize_audit_arguments(item, tool_name=tool_name) for item in data]
    elif isinstance(data, str):
        val = data
        for pattern in SECRET_VALUE_PATTERNS:
            if pattern.groups >= 1:
                val = pattern.sub(r"\1[REDACTED]", val)
            else:
                val = pattern.sub("[REDACTED]", val)
        return val
    return data



def _parse_keyring_master_key(stored_val: Any) -> bytes:
    if not isinstance(stored_val, str) or not stored_val.strip():
        raise AuditIntegrityError("Stored keyring audit master key is empty or invalid.")
    try:
        decoded = bytes.fromhex(stored_val.strip())
    except ValueError as exc:
        raise AuditIntegrityError(f"Stored keyring audit master key is malformed: {exc}") from exc
    if len(decoded) != 32:
        raise AuditIntegrityError(
            f"Stored keyring audit master key has invalid length: {len(decoded)} bytes."
        )
    return decoded


def _ledger_has_records(log_path: Path) -> bool:
    if not log_path.exists():
        return False
    try:
        size = log_path.stat().st_size
        if size == 0:
            return False
        max_chunks = (size // 65536) + 2
        with open(log_path, "rb") as fh:
            for _ in range(max_chunks):
                chunk = fh.read(65536)
                if not chunk:
                    return False
                if chunk.strip():
                    return True
        return False
    except OSError as exc:
        raise AuditIntegrityError(f"Failed to inspect audit log before creating master key: {exc}") from exc


def _read_master_key_file(target_file: Path) -> bytes:
    try:
        encrypted_data = target_file.read_bytes()
    except OSError as exc:
        raise AuditIntegrityError(f"Failed to read audit master key file {target_file}: {exc}") from exc
    if not encrypted_data:
        raise AuditIntegrityError(f"Audit master key file is empty: {target_file}")
    try:
        decrypted_key = _dpapi_unprotect(encrypted_data)
    except Exception as exc:
        raise AuditIntegrityError(f"Failed to decrypt audit master key file {target_file}: {exc}") from exc
    if len(decrypted_key) != 32:
        raise AuditIntegrityError(
            f"Decrypted audit master key has invalid length ({len(decrypted_key)} bytes)."
        )
    return decrypted_key


def _write_master_key_file_atomic(target_file: Path, key: bytes) -> bytes:
    target_file.parent.mkdir(parents=True, exist_ok=True)
    encrypted_blob = _dpapi_protect(key)
    with tempfile.NamedTemporaryFile(
        dir=target_file.parent, prefix=".master_key_", suffix=".tmp", delete=False
    ) as tf:
        tmp_path = Path(tf.name)
        tf.write(encrypted_blob)
        tf.flush()
        os.fsync(tf.fileno())
    try:
        try:
            os.link(tmp_path, target_file)
            return key
        except FileExistsError:
            return _read_master_key_file(target_file)
        except OSError:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            try:
                fd = os.open(str(target_file), flags, 0o600)
            except FileExistsError:
                return _read_master_key_file(target_file)
            with os.fdopen(fd, "wb") as ef:
                ef.write(encrypted_blob)
                ef.flush()
                os.fsync(ef.fileno())
            return key
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


class AuditIntegrityError(CaelusError):
    """Raised when audit ledger tampering, corruption, or truncation is detected."""
    pass


@dataclass
class AuditRecord:
    """An individual cryptographically authenticated audit log record."""
    sequence_id: int
    timestamp: str
    session_id: str
    turn_id: str
    tool_name: str
    action_type: str
    sanitized_arguments: Dict[str, Any]
    tier: str
    decision: str
    approval_id: Optional[str] = None
    outcome: str = "SUCCESS"
    duration_ms: Optional[float] = None
    error_category: Optional[str] = None
    prev_hash: str = "0" * 64
    current_hash: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def payload_dict(self) -> Dict[str, Any]:
        """Extract canonical payload fields for HMAC computation."""
        d = self.to_dict()
        d.pop("prev_hash", None)
        d.pop("current_hash", None)
        return d


@dataclass
class AuditVerificationResult:
    """Outcome of an audit ledger integrity verification scan."""
    is_valid: bool
    verified_records: int
    violation_reason: Optional[str] = None
    tampered_sequence_id: Optional[int] = None


class AuditLedger:
    """Append-only, tamper-evident audit ledger chained via HMAC-SHA-256."""

    KEYRING_SERVICE = "caelus_audit_ledger"
    KEYRING_USERNAME = "master_key"
    GENESIS_HASH = "0" * 64

    def __init__(
        self,
        log_path: Optional[Path] = None,
        checkpoint_path: Optional[Path] = None,
        master_key: Optional[bytes] = None,
        auto_verify: bool = True,
        key_path: Optional[Path] = None,
    ) -> None:
        if log_path is None:
            base_dir = Path.home() / ".caelus" / "audit"
            base_dir.mkdir(parents=True, exist_ok=True)
            self.log_path = base_dir / "audit.jsonl"
        else:
            self.log_path = Path(log_path)
            self.log_path.parent.mkdir(parents=True, exist_ok=True)

        if checkpoint_path is None:
            # SEC-10: Store checkpoints in a segregated secondary directory from the append log
            # to protect against co-located directory deletion and rollback attacks.
            base_dir = self.log_path.parent.parent / "checkpoints" if self.log_path.parent.name == "audit" else self.log_path.parent
            self.checkpoint_path = base_dir / "checkpoints.db"
            self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        else:
            self.checkpoint_path = Path(checkpoint_path)
            self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

        self.key_path = Path(key_path) if key_path is not None else None
        self.is_locked = False
        self._lock = threading.Lock()
        self._checkpoint_conn: Optional[sqlite3.Connection] = None
        if master_key is not None:
            self.master_key = master_key
        else:
            try:
                self.master_key = self.get_or_create_master_key(
                    key_path=self.key_path, log_path=self.log_path
                )
            except AuditIntegrityError:
                self.is_locked = True
                raise
        self._last_record_cache: Optional[Tuple[int, str]] = None
        self._last_log_size: int = -1

        _active_ledgers.add(self)

        self._init_checkpoint_db()

        # SEC-06: Automatically verify ledger integrity on startup
        if auto_verify:
            try:
                self.verify_integrity()
            except AuditIntegrityError:
                pass

    @classmethod
    def get_or_create_master_key(
        cls,
        key_path: Optional[Path] = None,
        log_path: Optional[Path] = None,
    ) -> bytes:
        """Retrieve master key from keyring or DPAPI file; fall back to valid master.key on keyring read errors."""
        target_file = Path(key_path) if key_path is not None else (Path.home() / ".caelus" / "master.key")
        check_log = (
            Path(log_path)
            if log_path is not None
            else ((Path.home() / ".caelus" / "audit" / "audit.jsonl") if key_path is None else None)
        )

        # 1. Try keyring if available (malformed non-None value always fails closed immediately)
        keyring_err: Optional[Exception] = None
        if keyring is not None:
            try:
                stored_val = keyring.get_password(cls.KEYRING_SERVICE, cls.KEYRING_USERNAME)
            except Exception as exc:
                keyring_err = exc
            else:
                if stored_val is not None:
                    return _parse_keyring_master_key(stored_val)

        # 2. Load existing DPAPI-protected master.key (also serves as fallback on keyring read errors)
        if target_file.exists():
            key = _read_master_key_file(target_file)
            if keyring_err is not None:
                logger.warning(
                    "Failed to read audit master key from keyring (%s); falling back to existing master.key.",
                    type(keyring_err).__name__,
                )
            return key

        # 3. Without master.key, only NoKeyringError (missing backend) may proceed to clean first-run init
        is_no_keyring = bool(_KeyringNoBackendError) and isinstance(keyring_err, _KeyringNoBackendError)
        if keyring_err is not None and not is_no_keyring:
            raise AuditIntegrityError(
                f"Failed to read audit master key from keyring: {keyring_err}"
            ) from keyring_err

        # 4. Refuse to mint a fresh key if the audit ledger already contains records
        if check_log is not None and _ledger_has_records(check_log):
            raise AuditIntegrityError(
                f"Audit ledger {check_log} contains existing records but no master key is present."
            )

        # 5. Generate and durably persist a new 32-byte key on genuine clean first run
        new_key = secrets.token_bytes(32)
        if keyring is not None and keyring_err is None:
            try:
                keyring.set_password(cls.KEYRING_SERVICE, cls.KEYRING_USERNAME, new_key.hex())
                return new_key
            except Exception as exc:
                logger.warning("Failed to persist audit master key to keyring (%s).", type(exc).__name__)
        elif keyring_err is not None:
            logger.warning(
                "No keyring backend available (%s); persisting audit master key to master.key.",
                type(keyring_err).__name__,
            )

        try:
            return _write_master_key_file_atomic(target_file, new_key)
        except AuditIntegrityError:
            raise
        except Exception as exc:
            logger.warning("Failed to persist audit master key to %s (%s).", target_file, type(exc).__name__)
            raise AuditIntegrityError(
                "Failed to persist newly generated audit master key to keyring or master.key."
            ) from exc

    def _get_checkpoint_conn(self) -> sqlite3.Connection:
        if self._checkpoint_conn is None:
            conn = sqlite3.connect(
                self.checkpoint_path,
                timeout=30.0,
                check_same_thread=False,
            )
            try:
                # Set busy_timeout before WAL so concurrent openers wait instead of failing immediately.
                conn.execute("PRAGMA busy_timeout=30000;")
                max_attempts = 5
                for attempt in range(max_attempts):
                    try:
                        conn.execute("PRAGMA journal_mode=WAL;")
                        break
                    except sqlite3.OperationalError as exc:
                        msg = str(exc).lower()
                        if (
                            ("locked" in msg or "busy" in msg)
                            and attempt < max_attempts - 1
                        ):
                            time.sleep(0.05 * (attempt + 1))
                            continue
                        raise
                conn.execute("PRAGMA synchronous=NORMAL;")
            except Exception:
                conn.close()
                raise
            self._checkpoint_conn = conn
        return self._checkpoint_conn

    def _init_checkpoint_db(self) -> None:
        """Ensure the secondary checkpoint table exists."""
        with self._lock:
            with self._file_lock():
                conn = self._get_checkpoint_conn()
                cursor = conn.cursor()
                try:
                    cursor.execute(
                        """
                        CREATE TABLE IF NOT EXISTS audit_checkpoints (
                            id INTEGER PRIMARY KEY CHECK (id = 1),
                            sequence_id INTEGER NOT NULL,
                            current_hash TEXT NOT NULL,
                            updated_at TEXT NOT NULL
                        )
                        """
                    )
                    conn.commit()
                finally:
                    cursor.close()

    def _get_tail_checkpoint(self) -> Optional[Tuple[int, str]]:
        """Get the last recorded checkpoint (sequence_id, current_hash)."""
        if not self.checkpoint_path.exists():
            return None
        try:
            conn = self._get_checkpoint_conn()
            cursor = conn.cursor()
            try:
                cursor.execute("SELECT sequence_id, current_hash FROM audit_checkpoints WHERE id = 1")
                row = cursor.fetchone()
                if row:
                    return int(row[0]), str(row[1])
                return None
            finally:
                cursor.close()
        except Exception:
            return None

    def _save_tail_checkpoint(self, sequence_id: int, current_hash: str) -> None:
        """Update the secondary checkpoint store with the latest sequence and hash."""
        now_str = datetime.now(timezone.utc).isoformat()
        conn = self._get_checkpoint_conn()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                INSERT INTO audit_checkpoints (id, sequence_id, current_hash, updated_at)
                VALUES (1, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    sequence_id = excluded.sequence_id,
                    current_hash = excluded.current_hash,
                    updated_at = excluded.updated_at
                """,
                (sequence_id, current_hash, now_str),
            )
            conn.commit()
        finally:
            cursor.close()

    def close(self) -> None:
        """Closes secondary checkpoint connection if open."""
        with self._lock:
            _active_ledgers.discard(self)
            if self._checkpoint_conn is not None:
                try:
                    self._checkpoint_conn.close()
                except Exception:
                    pass
                self._checkpoint_conn = None

    def __enter__(self) -> "AuditLedger":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    def _calculate_hmac(self, prev_hash: str, payload_dict: Dict[str, Any]) -> str:
        """Compute deterministic HMAC-SHA-256 over prev_hash and canonical JSON payload."""
        canonical_bytes = json.dumps(payload_dict, sort_keys=True, separators=(",", ":")).encode("utf-8")
        hmac_input = prev_hash.encode("utf-8") + canonical_bytes
        return hmac.new(self.master_key, hmac_input, hashlib.sha256).hexdigest()

    @contextmanager
    def _file_lock(self, timeout_sec: float = 5.0) -> Iterator[None]:
        """Cross-process/cross-instance advisory file lock for append serialization."""
        lock_path = self.log_path.with_suffix(self.log_path.suffix + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + timeout_sec
        with open(lock_path, "a+b") as lf:
            acquired = False
            while True:
                try:
                    if sys.platform == "win32":
                        import msvcrt
                        lf.seek(0)
                        msvcrt.locking(lf.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(lf.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise AuditIntegrityError("Timed out acquiring cross-process audit ledger lock.")
                    time.sleep(0.01)
            try:
                yield
            finally:
                if acquired:
                    try:
                        if sys.platform == "win32":
                            import msvcrt
                            lf.seek(0)
                            msvcrt.locking(lf.fileno(), msvcrt.LK_UNLCK, 1)
                        else:
                            import fcntl
                            fcntl.flock(lf.fileno(), fcntl.LOCK_UN)
                    except OSError:
                        pass

    def _get_last_record(self) -> Optional[Tuple[int, str]]:
        """Read the last record in the current log file to determine sequence and prev_hash."""
        if not self.log_path.exists():
            self._last_record_cache = None
            self._last_log_size = 0
            return None

        cur_size = self.log_path.stat().st_size
        if cur_size == 0:
            self._last_record_cache = None
            self._last_log_size = 0
            return None

        if self._last_record_cache is not None and cur_size == self._last_log_size:
            return self._last_record_cache

        last_line = None
        with open(self.log_path, "r", encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if stripped:
                    last_line = stripped

        if not last_line:
            self._last_record_cache = None
            self._last_log_size = cur_size
            return None

        try:
            data = json.loads(last_line)
            res = (int(data["sequence_id"]), str(data["current_hash"]))
            self._last_record_cache = res
            self._last_log_size = cur_size
            return res
        except Exception:
            return None

    def append_event(
        self,
        session_id: str,
        turn_id: str,
        tool_name: str,
        arguments: Dict[str, Any],
        tier: PermissionTier | str,
        decision: str,
        approval_id: Optional[str] = None,
        outcome: str = "SUCCESS",
        duration_ms: Optional[float] = None,
        error: Optional[str] = None,
        action_type: str = "tool_execution",
    ) -> AuditRecord:
        """Appends a cryptographically authenticated event to the audit ledger."""
        with self._lock:
            if self.is_locked:
                raise AuditIntegrityError("Audit ledger is locked due to integrity violation.")

            with self._file_lock():
                last_rec = self._get_last_record()
                if last_rec is None:
                    seq_id = 1
                    prev_hash = self.GENESIS_HASH
                else:
                    seq_id = last_rec[0] + 1
                    prev_hash = last_rec[1]

                tier_str = tier.value if hasattr(tier, "value") else str(tier)
                timestamp_str = datetime.now(timezone.utc).isoformat()
                sanitized_args = sanitize_audit_arguments(arguments, tool_name=tool_name)

                record = AuditRecord(
                    sequence_id=seq_id,
                    timestamp=timestamp_str,
                    session_id=session_id,
                    turn_id=turn_id,
                    tool_name=tool_name,
                    action_type=action_type,
                    sanitized_arguments=sanitized_args,
                    tier=tier_str,
                    decision=decision,
                    approval_id=approval_id,
                    outcome=outcome,
                    duration_ms=duration_ms,
                    error_category=sanitize_audit_arguments(error, tool_name=tool_name) if error else None,
                    prev_hash=prev_hash,
                    current_hash="",
                )

                record.current_hash = self._calculate_hmac(prev_hash, record.payload_dict())

                # Append to log file atomically
                line_json = json.dumps(record.to_dict()) + "\n"
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line_json)
                    f.flush()

                # Update secondary checkpoint and cache size
                self._save_tail_checkpoint(record.sequence_id, record.current_hash)
                self._last_record_cache = (record.sequence_id, record.current_hash)
                self._last_log_size = self.log_path.stat().st_size

                return record

    def verify_integrity(self) -> AuditVerificationResult:
        """Scan the audit log, recompute HMAC chain, and verify against secondary checkpoint."""
        with self._lock:
            self._last_record_cache = None
            checkpoint = self._get_tail_checkpoint()

            if not self.log_path.exists() or self.log_path.stat().st_size == 0:
                if checkpoint is not None and checkpoint[0] > 0:
                    self.is_locked = True
                    return AuditVerificationResult(
                        is_valid=False,
                        verified_records=0,
                        violation_reason=f"Audit log is empty but checkpoint indicates {checkpoint[0]} records exist (tail truncation detected).",
                        tampered_sequence_id=1,
                    )
                return AuditVerificationResult(is_valid=True, verified_records=0)

            expected_seq = 1
            expected_prev_hash = self.GENESIS_HASH
            verified_count = 0
            last_current_hash = ""

            with open(self.log_path, "r", encoding="utf-8") as f:
                try:
                    lines = list(enumerate(f, start=1))
                except UnicodeDecodeError as exc:
                    self.is_locked = True
                    return AuditVerificationResult(
                        is_valid=False,
                        verified_records=verified_count,
                        violation_reason=f"Corrupt non-UTF8 bytes in audit log: {exc}",
                        tampered_sequence_id=expected_seq,
                    )
                for line_idx, line in lines:
                    stripped = line.strip()
                    if not stripped:
                        continue

                    try:
                        record_dict = json.loads(stripped)
                    except json.JSONDecodeError as exc:
                        self.is_locked = True
                        return AuditVerificationResult(
                            is_valid=False,
                            verified_records=verified_count,
                            violation_reason=f"Malformed JSON at line {line_idx}: {exc}",
                            tampered_sequence_id=expected_seq,
                        )

                    seq = record_dict.get("sequence_id")
                    if seq != expected_seq:
                        self.is_locked = True
                        return AuditVerificationResult(
                            is_valid=False,
                            verified_records=verified_count,
                            violation_reason=f"Sequence continuity broken at line {line_idx}: expected {expected_seq}, got {seq}.",
                            tampered_sequence_id=expected_seq,
                        )

                    prev_h = record_dict.get("prev_hash")
                    if prev_h != expected_prev_hash:
                        self.is_locked = True
                        return AuditVerificationResult(
                            is_valid=False,
                            verified_records=verified_count,
                            violation_reason=f"Hash chain broken at sequence {seq}: expected prev_hash '{expected_prev_hash}', got '{prev_h}'.",
                            tampered_sequence_id=seq,
                        )

                    # Verify HMAC
                    payload = dict(record_dict)
                    payload.pop("prev_hash", None)
                    actual_current_h = payload.pop("current_hash", None)

                    expected_current_h = self._calculate_hmac(prev_h, payload)
                    if not hmac.compare_digest(str(actual_current_h), expected_current_h):
                        self.is_locked = True
                        return AuditVerificationResult(
                            is_valid=False,
                            verified_records=verified_count,
                            violation_reason=f"HMAC mutation detected at sequence {seq}.",
                            tampered_sequence_id=seq,
                        )

                    last_current_hash = str(actual_current_h)
                    expected_prev_hash = last_current_hash
                    expected_seq += 1
                    verified_count += 1

            # Checkpoint tail verification
            if checkpoint is None:
                # AUDIT-03: If log contains records but checkpoint does not exist or has no checkpoint record,
                # fail integrity with AuditIntegrityError and lock ledger.
                if verified_count > 0:
                    self.is_locked = True
                    raise AuditIntegrityError(
                        f"Audit log contains {verified_count} records but checkpoint database or record is missing (tampering/truncation alarm)."
                    )
            else:
                cp_seq, cp_hash = checkpoint
                if cp_seq > verified_count:
                    self.is_locked = True
                    return AuditVerificationResult(
                        is_valid=False,
                        verified_records=verified_count,
                        violation_reason=f"Log truncation detected: checkpoint sequence {cp_seq} > verified log sequence {verified_count}.",
                        tampered_sequence_id=verified_count + 1,
                    )
                if cp_seq == verified_count and cp_hash != last_current_hash:
                    self.is_locked = True
                    return AuditVerificationResult(
                        is_valid=False,
                        verified_records=verified_count,
                        violation_reason=f"Checkpoint hash mismatch at sequence {cp_seq}: expected '{cp_hash}', got '{last_current_hash}'.",
                        tampered_sequence_id=cp_seq,
                    )

            if verified_count > 0:
                self._last_record_cache = (verified_count, last_current_hash)

            return AuditVerificationResult(is_valid=True, verified_records=verified_count)

    def get_recent_events(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Returns up to `limit` most recent audit ledger records (newest first)."""
        lim = max(1, min(int(limit), 500))
        with self._lock:
            if not self.log_path.exists():
                return []
            try:
                with open(self.log_path, "r", encoding="utf-8", errors="replace") as fh:
                    lines = [ln.strip() for ln in fh if ln.strip()]
            except OSError:
                return []
        events: List[Dict[str, Any]] = []
        for raw in reversed(lines[-lim:]):
            try:
                rec = json.loads(raw)
                if isinstance(rec, dict):
                    events.append(rec)
            except Exception:
                continue
        return events
