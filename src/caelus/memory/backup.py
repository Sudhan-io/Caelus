"""Passphrase-encrypted SQLite backup, dry-run verification, and safe restore."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import sys
import tempfile
import zipfile
from typing import Any, Dict, Optional

BACKUP_MAGIC = b"CAELUSB1"
SCRYPT_N = 1 << 15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAXMEM = 128 * 1024 * 1024


class BackupCryptoError(RuntimeError):
    """Raised when backup encryption, decryption, or AEAD tag verification fails."""


def derive_backup_key(passphrase: str, salt: bytes, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> bytes:
    if not passphrase:
        raise ValueError("Passphrase must be non-empty.")
    pw_bytes = bytearray(passphrase.encode("utf-8"))
    try:
        return hashlib.scrypt(bytes(pw_bytes), salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAXMEM, dklen=32)
    finally:
        for i in range(len(pw_bytes)):
            pw_bytes[i] = 0


def _cng_aes_gcm(encrypt: bool, key: bytes, nonce: bytes, data: bytes, aad: bytes, tag: Optional[bytes] = None):
    """Windows CNG (bcrypt.dll) AES-256-GCM AEAD without external crypto dependencies."""
    if sys.platform != "win32":
        raise RuntimeError("Win32 CNG AES-GCM requires Windows.")
    if len(key) != 32 or len(nonce) != 12:
        raise ValueError("AES-256-GCM requires 32-byte key and 12-byte nonce.")

    bcrypt = ctypes.WinDLL("bcrypt")
    BCRYPT_ALG_HANDLE = ctypes.c_void_p
    BCRYPT_KEY_HANDLE = ctypes.c_void_p
    NTSTATUS = ctypes.c_long

    bcrypt.BCryptOpenAlgorithmProvider.argtypes = [ctypes.POINTER(BCRYPT_ALG_HANDLE), wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.ULONG]
    bcrypt.BCryptOpenAlgorithmProvider.restype = NTSTATUS
    bcrypt.BCryptSetProperty.argtypes = [BCRYPT_ALG_HANDLE, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG]
    bcrypt.BCryptSetProperty.restype = NTSTATUS
    bcrypt.BCryptGenerateSymmetricKey.argtypes = [BCRYPT_ALG_HANDLE, ctypes.POINTER(BCRYPT_KEY_HANDLE), ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG]
    bcrypt.BCryptGenerateSymmetricKey.restype = NTSTATUS
    bcrypt.BCryptEncrypt.argtypes = [BCRYPT_KEY_HANDLE, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]
    bcrypt.BCryptEncrypt.restype = NTSTATUS
    bcrypt.BCryptDecrypt.argtypes = [BCRYPT_KEY_HANDLE, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG, ctypes.POINTER(wintypes.ULONG), wintypes.ULONG]
    bcrypt.BCryptDecrypt.restype = NTSTATUS
    bcrypt.BCryptDestroyKey.argtypes = [BCRYPT_KEY_HANDLE]
    bcrypt.BCryptDestroyKey.restype = NTSTATUS
    bcrypt.BCryptCloseAlgorithmProvider.argtypes = [BCRYPT_ALG_HANDLE, wintypes.ULONG]
    bcrypt.BCryptCloseAlgorithmProvider.restype = NTSTATUS

    class BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.ULONG),
            ("dwInfoVersion", wintypes.ULONG),
            ("pbNonce", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbNonce", wintypes.ULONG),
            ("pbAuthData", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbAuthData", wintypes.ULONG),
            ("pbTag", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbTag", wintypes.ULONG),
            ("pbMacContext", ctypes.POINTER(ctypes.c_ubyte)),
            ("cbMacContext", wintypes.ULONG),
            ("cbAAD", wintypes.ULONG),
            ("cbData", ctypes.c_uint64),
            ("dwFlags", wintypes.ULONG),
        ]

    h_alg = BCRYPT_ALG_HANDLE()
    h_key = BCRYPT_KEY_HANDLE()
    key_buf = None
    try:
        st = bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(h_alg), "AES", None, 0)
        if st != 0:
            raise BackupCryptoError(f"BCryptOpenAlgorithmProvider failed: 0x{st & 0xFFFFFFFF:08x}")

        mode = "ChainingModeGCM".encode("utf-16-le") + b"\x00\x00"
        mode_buf = (ctypes.c_ubyte * len(mode)).from_buffer_copy(mode)
        st = bcrypt.BCryptSetProperty(
            h_alg,
            "ChainingMode",
            mode_buf,
            len(mode),
            0,
        )
        if st != 0:
            raise BackupCryptoError(f"BCryptSetProperty(ChainingModeGCM) failed: 0x{st & 0xFFFFFFFF:08x}")

        key_buf = (ctypes.c_ubyte * 32).from_buffer_copy(key)
        st = bcrypt.BCryptGenerateSymmetricKey(h_alg, ctypes.byref(h_key), None, 0, key_buf, 32, 0)
        if st != 0:
            raise BackupCryptoError(f"BCryptGenerateSymmetricKey failed: 0x{st & 0xFFFFFFFF:08x}")

        nonce_buf = (ctypes.c_ubyte * 12).from_buffer_copy(nonce)
        aad_buf = (ctypes.c_ubyte * len(aad)).from_buffer_copy(aad) if aad else None
        if encrypt:
            tag_buf = (ctypes.c_ubyte * 16)()
        else:
            if tag is None or len(tag) != 16:
                raise BackupCryptoError("Missing or invalid 16-byte GCM tag.")
            tag_buf = (ctypes.c_ubyte * 16).from_buffer_copy(tag)

        auth = BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO()
        auth.cbSize = ctypes.sizeof(BCRYPT_AUTHENTICATED_CIPHER_MODE_INFO)
        auth.dwInfoVersion = 1
        auth.pbNonce = nonce_buf
        auth.cbNonce = 12
        auth.pbAuthData = aad_buf
        auth.cbAuthData = len(aad)
        auth.pbTag = tag_buf
        auth.cbTag = 16

        in_buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data) if data else (ctypes.c_ubyte * 1)()
        out_buf = (ctypes.c_ubyte * max(1, len(data)))()
        out_len = wintypes.ULONG(0)

        if encrypt:
            st = bcrypt.BCryptEncrypt(
                h_key, in_buf, len(data), ctypes.byref(auth), None, 0, out_buf, max(1, len(data)), ctypes.byref(out_len), 0
            )
            if st != 0:
                raise BackupCryptoError(f"BCryptEncrypt failed: 0x{st & 0xFFFFFFFF:08x}")
            return bytes(out_buf[: out_len.value]), bytes(tag_buf)
        else:
            st = bcrypt.BCryptDecrypt(
                h_key, in_buf, len(data), ctypes.byref(auth), None, 0, out_buf, max(1, len(data)), ctypes.byref(out_len), 0
            )
            if st != 0:
                raise BackupCryptoError("Backup decryption failed: wrong passphrase or tampered archive.")
            return bytes(out_buf[: out_len.value])
    finally:
        if key_buf is not None:
            ctypes.memset(key_buf, 0, 32)
        if h_key:
            bcrypt.BCryptDestroyKey(h_key)
        if h_alg:
            bcrypt.BCryptCloseAlgorithmProvider(h_alg, 0)


def _validate_local_file_path(path: Path) -> Path:
    raw_str = str(path)
    if "\x00" in raw_str or raw_str.startswith("\\\\") or raw_str.startswith("//"):
        raise ValueError(f"UNC, network share, or NUL-byte paths are prohibited: {raw_str}")
    return Path(path).resolve()


def create_encrypted_backup(
    memory_store: Any,
    passphrase: str,
    dest_path: Path,
    tasks_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """WAL-checkpoints and snapshots memory.db (+ optional tasks.db) into an AEAD-encrypted archive."""
    from caelus.security.path_guard import PROTECTED_EXACT_FILENAMES, PROTECTED_EXTENSIONS

    dest = _validate_local_file_path(Path(dest_path))
    dest_lower = dest.name.lower()
    parent_lower = dest.parent.name.lower()
    if (
        dest_lower in PROTECTED_EXACT_FILENAMES
        or dest.suffix.lower() in PROTECTED_EXTENSIONS
        or dest_lower in ("memory.db", "tasks.db", "audit.jsonl", "checkpoints.db", "config.json")
        or (parent_lower in ("security", "audit", "checkpoints") and dest.parent.parent.name.lower() == ".caelus")
    ):
        raise ValueError(f"Refusing to write backup to protected path: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(tempfile.mkdtemp(prefix="caelus-bkp-"))
    try:
        mem_snap = tmp_dir / "memory.db"
        with memory_store._lock:
            memory_store._sync_checkpoint(mode="TRUNCATE", raise_on_error=False)
            dst_conn = sqlite3.connect(str(mem_snap))
            try:
                memory_store._conn.backup(dst_conn, pages=-1)
            finally:
                dst_conn.close()

        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(mem_snap, arcname="memory.db")
            if tasks_db_path and Path(tasks_db_path).exists():
                tasks_snap = tmp_dir / "tasks.db"
                t_src = sqlite3.connect(str(tasks_db_path), timeout=30.0)
                t_dst = sqlite3.connect(str(tasks_snap))
                try:
                    t_src.backup(t_dst, pages=-1)
                finally:
                    t_dst.close()
                    t_src.close()
                zf.write(tasks_snap, arcname="tasks.db")

        plaintext = zip_buf.getvalue()
        pt_hash = hashlib.sha256(plaintext).hexdigest()
        salt = os.urandom(32)
        nonce = os.urandom(12)
        key = bytearray(derive_backup_key(passphrase, salt))
        try:
            header = {
                "version": 1,
                "kdf": "scrypt",
                "n": SCRYPT_N,
                "r": SCRYPT_R,
                "p": SCRYPT_P,
                "salt": base64.b64encode(salt).decode("ascii"),
                "nonce": base64.b64encode(nonce).decode("ascii"),
                "plaintext_sha256": pt_hash,
            }
            header_bytes = json.dumps(header, sort_keys=True).encode("utf-8")
            aad = BACKUP_MAGIC + struct.pack(">I", len(header_bytes)) + header_bytes
            ciphertext, tag = _cng_aes_gcm(True, bytes(key), nonce, plaintext, aad)
        finally:
            for i in range(len(key)):
                key[i] = 0

        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".cbak_", suffix=".tmp", delete=False) as tf:
            tmp_out = Path(tf.name)
            tf.write(aad + ciphertext + tag)
            tf.flush()
            os.fsync(tf.fileno())
        tmp_out.replace(dest)
        return {"backup_path": str(dest), "bytes": dest.stat().st_size, "sha256": pt_hash}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _decrypt_and_validate_archive(backup_path: Path, passphrase: str) -> bytes:
    try:
        bp = _validate_local_file_path(Path(backup_path))
    except ValueError as exc:
        raise BackupCryptoError(str(exc)) from exc
    if not bp.exists() or not bp.is_file():
        raise BackupCryptoError(f"Backup path is not an existing regular file: {bp}")
    if bp.stat().st_size > 1_073_741_824:
        raise BackupCryptoError("Backup archive exceeds 1 GiB maximum permitted size.")
    raw = bp.read_bytes()
    if len(raw) < len(BACKUP_MAGIC) + 4 + 16 or not raw.startswith(BACKUP_MAGIC):
        raise BackupCryptoError("Invalid backup file header.")
    hdr_len = struct.unpack(">I", raw[len(BACKUP_MAGIC) : len(BACKUP_MAGIC) + 4])[0]
    if hdr_len == 0 or hdr_len > 65536:
        raise BackupCryptoError("Invalid backup header length.")
    aad_end = len(BACKUP_MAGIC) + 4 + hdr_len
    if aad_end + 16 > len(raw):
        raise BackupCryptoError("Corrupt or truncated backup archive.")
    aad = raw[:aad_end]
    try:
        header = json.loads(raw[len(BACKUP_MAGIC) + 4 : aad_end].decode("utf-8"))
        if not isinstance(header, dict) or header.get("version") != 1 or header.get("kdf") != "scrypt":
            raise BackupCryptoError("Unsupported backup header version or KDF.")
        n = int(header["n"])
        r = int(header["r"])
        p = int(header["p"])
        if not (1 << 12 <= n <= 1 << 18) or (n & (n - 1)) != 0 or not (1 <= r <= 16) or not (1 <= p <= 4):
            raise BackupCryptoError("Backup KDF parameters out of permitted bounds.")
        salt = base64.b64decode(header["salt"], validate=True)
        nonce = base64.b64decode(header["nonce"], validate=True)
        if len(salt) != 32 or len(nonce) != 12:
            raise BackupCryptoError("Invalid backup salt or nonce length.")
    except BackupCryptoError:
        raise
    except Exception as exc:
        raise BackupCryptoError(f"Malformed backup header: {exc}") from exc

    ciphertext = raw[aad_end:-16]
    tag = raw[-16:]

    key = bytearray(derive_backup_key(passphrase, salt, n=n, r=r, p=p))
    try:
        plaintext = _cng_aes_gcm(False, bytes(key), nonce, ciphertext, aad, tag=tag)
    finally:
        for i in range(len(key)):
            key[i] = 0

    expected_hash = str(header.get("plaintext_sha256", ""))
    actual_hash = hashlib.sha256(plaintext).hexdigest()
    if not hmac.compare_digest(expected_hash, actual_hash):
        raise BackupCryptoError("Plaintext SHA-256 mismatch after AEAD decryption.")
    return plaintext


def _extract_and_check_db(zf: zipfile.ZipFile, member: str, out_path: Path) -> None:
    info = zf.getinfo(member)
    if info.file_size > 512 * 1024 * 1024:
        raise BackupCryptoError(f"Backup member {member} exceeds maximum permitted size.")
    out_path.write_bytes(zf.read(member))
    conn = sqlite3.connect(str(out_path))
    try:
        chk = conn.execute("PRAGMA integrity_check;").fetchone()
        if not chk or str(chk[0]).lower() != "ok":
            raise BackupCryptoError(f"SQLite integrity_check failed for {member}: {chk}")
    finally:
        conn.close()


def verify_backup(backup_path: Path, passphrase: str) -> Dict[str, Any]:
    """Dry-run verification of passphrase, AEAD tag, and SQLite PRAGMA integrity_check."""
    plaintext = _decrypt_and_validate_archive(backup_path, passphrase)
    tmp_dir = Path(tempfile.mkdtemp(prefix="caelus-vfy-"))
    try:
        with zipfile.ZipFile(io.BytesIO(plaintext), "r") as zf:
            names = zf.namelist()
            if "memory.db" not in names:
                raise BackupCryptoError("Backup archive missing memory.db")
            _extract_and_check_db(zf, "memory.db", tmp_dir / "memory.db")
            if "tasks.db" in names:
                _extract_and_check_db(zf, "tasks.db", tmp_dir / "tasks.db")
        return {"valid": True, "entries": names}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def restore_encrypted_backup(
    backup_path: Path,
    passphrase: str,
    target_memory_db: Path,
    tombstone_ledger: Optional[Any] = None,
    tasks_db_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Verifies archive in staging, removes stale WAL/SHM, swaps memory.db (+ optional tasks.db) atomically, and reconciles tombstones."""
    target = Path(target_memory_db).resolve()
    if tombstone_ledger is not None:
        tombstone_ledger.verify_integrity()

    plaintext = _decrypt_and_validate_archive(backup_path, passphrase)
    tmp_dir = Path(tempfile.mkdtemp(prefix="caelus-rst-"))
    tasks_restored = False
    try:
        staged_tasks: Optional[Path] = None
        with zipfile.ZipFile(io.BytesIO(plaintext), "r") as zf:
            names = zf.namelist()
            if "memory.db" not in names:
                raise BackupCryptoError("Backup archive missing memory.db")
            staged_db = tmp_dir / "memory.db"
            _extract_and_check_db(zf, "memory.db", staged_db)
            if tasks_db_path is not None and "tasks.db" in names:
                staged_tasks = tmp_dir / "tasks.db"
                _extract_and_check_db(zf, "tasks.db", staged_tasks)

        target.parent.mkdir(parents=True, exist_ok=True)
        for suffix in ("-wal", "-shm"):
            sidecar = Path(str(target) + suffix)
            if sidecar.exists():
                sidecar.unlink()

        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".restore_", suffix=".tmp", delete=False) as tf:
            tmp_target = Path(tf.name)
            tf.write(staged_db.read_bytes())
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_target, target)

        if staged_tasks is not None and tasks_db_path is not None:
            t_target = Path(tasks_db_path).resolve()
            t_target.parent.mkdir(parents=True, exist_ok=True)
            for suffix in ("-wal", "-shm"):
                sidecar = Path(str(t_target) + suffix)
                if sidecar.exists():
                    sidecar.unlink()
            with tempfile.NamedTemporaryFile(dir=t_target.parent, prefix=".restore_tasks_", suffix=".tmp", delete=False) as tf:
                tmp_t = Path(tf.name)
                tf.write(staged_tasks.read_bytes())
                tf.flush()
                os.fsync(tf.fileno())
            os.replace(tmp_t, t_target)
            tasks_restored = True

        purged = 0
        if tombstone_ledger is not None:
            from caelus.config import MemoryConfig
            from caelus.memory.sqlite_store import SQLiteMemoryStore

            tmp_store = SQLiteMemoryStore(
                MemoryConfig(db_path=str(target)),
                tombstone_ledger=tombstone_ledger,
            )
            try:
                purged = tmp_store._sync_reconcile_tombstones()
            finally:
                tmp_store.close()

        return {
            "restored": True,
            "target": str(target),
            "tombstones_purged": purged,
            "tasks_restored": tasks_restored,
        }
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
