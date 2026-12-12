"""Handle-first, binary-safe coding file tools routed through WindowsPathGuard."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
import hashlib
import msvcrt
import os
import sys
import threading
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

from caelus.security.path_guard import PathSecurityViolationError, WindowsPathGuard


class BinaryFileError(ValueError):
    """Raised when a binary/NUL-byte file is passed to a text coding tool."""


class StaleFileError(RuntimeError):
    """Raised when a file changed on disk since it was last read (mtime/hash mismatch)."""


@dataclass(frozen=True)
class FileSnapshot:
    """Captured encoding, newline, hash, and mtime metadata for safe round-trip edits."""
    path: str
    encoding: str
    has_bom: bool
    newline: str  # "\r\n" or "\n"
    sha256: str
    mtime: float
    content: str


@dataclass(frozen=True)
class EditResult:
    """Structured result returned by edit_file / write_file / append_file."""
    path: str
    replacements: int
    bytes_written: int
    sha256: str
    mtime: float
    encoding: str
    newline: str


def _detect_encoding_and_newline(raw: bytes) -> Tuple[str, bool, str, str]:
    """Detects BOM, text encoding, and dominant line ending without mutating bytes."""
    if b"\x00" in raw:
        # Allow UTF-16 LE/BE BOM files only; reject raw binary NULs
        if raw.startswith(b"\xff\xfe"):
            text = raw[2:].decode("utf-16-le")
            newline = "\r\n" if "\r\n" in text else "\n"
            return "utf-16-le-bom", True, newline, text
        if raw.startswith(b"\xfe\xff"):
            text = raw[2:].decode("utf-16-be")
            newline = "\r\n" if "\r\n" in text else "\n"
            return "utf-16-be-bom", True, newline, text
        raise BinaryFileError("Binary file detected (NUL bytes present); text operation rejected.")

    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise BinaryFileError("Invalid UTF-8-SIG byte sequence; treating as binary.") from exc
        newline = "\r\n" if "\r\n" in text else "\n"
        return "utf-8-sig", True, newline, text

    try:
        text = raw.decode("utf-8")
        encoding = "utf-8"
    except UnicodeDecodeError:
        try:
            text = raw.decode("cp1252")
            encoding = "cp1252"
        except UnicodeDecodeError as exc:
            raise BinaryFileError("Undecodable byte sequence; treating file as binary.") from exc

    newline = "\r\n" if "\r\n" in text else "\n"
    return encoding, False, newline, text


def _encode_text(text: str, encoding: str) -> bytes:
    if encoding == "utf-16-le-bom":
        return b"\xff\xfe" + text.encode("utf-16-le")
    if encoding == "utf-16-be-bom":
        return b"\xfe\xff" + text.encode("utf-16-be")
    return text.encode(encoding)


def _normalize_newlines(text: str, target_newline: str) -> str:
    unified = text.replace("\r\n", "\n").replace("\r", "\n")
    if target_newline == "\r\n":
        return unified.replace("\n", "\r\n")
    return unified


@contextmanager
def _open_sandboxed_fd(path_guard: WindowsPathGuard, target: Path, access_mode: str) -> Iterator[int]:
    """Opens a file descriptor via WindowsPathGuard.create_sandboxed_file_handle()."""
    if sys.platform == "win32":
        handle = path_guard.create_sandboxed_file_handle(target, access_mode=access_mode)
        flags = os.O_RDONLY if access_mode == "r" else os.O_WRONLY
        try:
            fd = msvcrt.open_osfhandle(handle, flags)
        except Exception:
            path_guard.close_handle(handle)
            raise
        try:
            yield fd
        finally:
            os.close(fd)
    else:
        resolved = path_guard.authorize_path(str(target), mode="read" if access_mode == "r" else "write")
        os_flags = os.O_RDONLY if access_mode == "r" else (os.O_WRONLY | os.O_CREAT)
        fd = os.open(resolved, os_flags, 0o600)
        try:
            yield fd
        finally:
            os.close(fd)


class HandleFirstCodingTools:
    """Provides handle-first read_file, write_file, append_file, edit_file, and undo_edit."""

    def __init__(self, path_guard: WindowsPathGuard, max_undo_files: int = 64, max_undo_per_file: int = 5) -> None:
        self.path_guard = path_guard
        self._max_undo_files = max(1, int(max_undo_files))
        self._max_undo_per_file = max(1, int(max_undo_per_file))
        self._undo_stack: "OrderedDict[str, List[bytes]]" = OrderedDict()
        self._undo_lock = threading.Lock()
        self._async_locks: Dict[str, asyncio.Lock] = {}

    def _resolve_target(self, path: str | Path, mode: str) -> Path:
        return self.path_guard.authorize_path(str(path), mode=mode)

    def _get_async_lock(self, target: Path) -> asyncio.Lock:
        key = str(target).lower()
        lock = self._async_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._async_locks[key] = lock
        return lock

    def _push_undo(self, target: Path, raw_bytes: bytes) -> None:
        key = str(target).lower()
        with self._undo_lock:
            stack = self._undo_stack.get(key)
            if stack is None:
                stack = []
                self._undo_stack[key] = stack
            self._undo_stack.move_to_end(key)
            stack.append(raw_bytes)
            if len(stack) > self._max_undo_per_file:
                del stack[:-self._max_undo_per_file]
            while len(self._undo_stack) > self._max_undo_files:
                self._undo_stack.popitem(last=False)

    def _ensure_parent_dir(self, target: Path) -> None:
        resolved_parent = self.path_guard.authorize_path(str(target.parent), mode="write")
        resolved_parent.mkdir(parents=True, exist_ok=True)

    def _read_raw_handle(self, target: Path) -> Tuple[bytes, float]:
        resolved = self._resolve_target(target, "read")
        with _open_sandboxed_fd(self.path_guard, resolved, "r") as fd:
            st = os.fstat(fd)
            with os.fdopen(os.dup(fd), "rb") as f:
                raw = f.read()
            return raw, float(st.st_mtime)

    def _write_raw_handle(self, target: Path, raw_bytes: bytes) -> float:
        resolved = self._resolve_target(target, "write")
        self._ensure_parent_dir(resolved)
        tmp_target = resolved.parent / f".caelus_tmp_{uuid.uuid4().hex[:8]}"
        try:
            with _open_sandboxed_fd(self.path_guard, tmp_target, "w") as fd:
                written = 0
                view = memoryview(raw_bytes)
                while written < len(raw_bytes):
                    n = os.write(fd, view[written:])
                    if n <= 0:
                        raise OSError("Short write on sandboxed file handle")
                    written += n
                os.fsync(fd)
            os.replace(tmp_target, resolved)
        except Exception:
            if tmp_target.exists():
                try:
                    tmp_target.unlink()
                except OSError:
                    pass
            raise
        with _open_sandboxed_fd(self.path_guard, resolved, "r") as rfd:
            return float(os.fstat(rfd).st_mtime)

    def read_file(self, path: str | Path) -> FileSnapshot:
        """Reads a workspace text file via sandboxed handle, rejecting binary NUL files."""
        target = Path(path)
        raw, mtime = self._read_raw_handle(target)
        encoding, has_bom, newline, text = _detect_encoding_and_newline(raw)
        sha = hashlib.sha256(raw).hexdigest()
        return FileSnapshot(
            path=str(target),
            encoding=encoding,
            has_bom=has_bom,
            newline=newline,
            sha256=sha,
            mtime=mtime,
            content=text,
        )

    def write_file(self, path: str | Path, content: str, encoding: str = "utf-8", newline: str = "\n") -> EditResult:
        """Creates or overwrites a workspace text file via sandboxed handle with undo snapshot."""
        target = Path(path)
        if "\x00" in content:
            raise BinaryFileError("Cannot write NUL bytes into a text file.")
        try:
            prev_raw, _ = self._read_raw_handle(target)
            self._push_undo(target, prev_raw)
        except FileNotFoundError:
            pass
        except OSError:
            pass

        normalized = _normalize_newlines(content, newline)
        raw_out = _encode_text(normalized, encoding)
        resolved = self._resolve_target(target, "write")
        mtime = self._write_raw_handle(resolved, raw_out)
        return EditResult(
            path=str(resolved),
            replacements=1,
            bytes_written=len(raw_out),
            sha256=hashlib.sha256(raw_out).hexdigest(),
            mtime=mtime,
            encoding=encoding,
            newline=newline,
        )

    def append_file(self, path: str | Path, content: str) -> EditResult:
        """Appends text to an existing workspace file preserving its encoding and newline style."""
        target = Path(path)
        if "\x00" in content:
            raise BinaryFileError("Cannot append NUL bytes into a text file.")
        resolved = self._resolve_target(target, "write")
        raw_prev, _ = self._read_raw_handle(resolved)
        encoding, _bom, newline, prev_text = _detect_encoding_and_newline(raw_prev)
        self._push_undo(resolved, raw_prev)

        combined = prev_text + _normalize_newlines(content, newline)
        raw_out = _encode_text(combined, encoding)
        mtime = self._write_raw_handle(resolved, raw_out)
        return EditResult(
            path=str(resolved),
            replacements=1,
            bytes_written=len(raw_out),
            sha256=hashlib.sha256(raw_out).hexdigest(),
            mtime=mtime,
            encoding=encoding,
            newline=newline,
        )

    def edit_file(
        self,
        path: str | Path,
        old_string: str,
        new_string: str,
        expected_mtime: Optional[float] = None,
        expected_sha256: Optional[str] = None,
        replace_all: bool = False,
    ) -> EditResult:
        """Atomically replaces exact text in a workspace file via sandboxed handle."""
        if not old_string:
            raise ValueError("old_string must be non-empty.")
        if "\x00" in new_string:
            raise BinaryFileError("Cannot insert NUL bytes into a text file.")

        target = Path(path)
        resolved = self._resolve_target(target, "write")
        raw_prev, cur_mtime = self._read_raw_handle(resolved)
        cur_sha = hashlib.sha256(raw_prev).hexdigest()

        if expected_mtime is not None and abs(cur_mtime - expected_mtime) > 1e-3:
            raise StaleFileError(f"File '{resolved}' modified since last read (mtime mismatch).")
        if expected_sha256 is not None and cur_sha != expected_sha256:
            raise StaleFileError(f"File '{resolved}' modified since last read (sha256 mismatch).")

        encoding, _bom, newline, prev_text = _detect_encoding_and_newline(raw_prev)

        # Normalize search/replace strings to file's line ending style
        old_norm = _normalize_newlines(old_string, newline)
        new_norm = _normalize_newlines(new_string, newline)

        count = prev_text.count(old_norm)
        if count == 0:
            raise ValueError(f"Target old_string not found in '{resolved}'.")
        if count > 1 and not replace_all:
            raise ValueError(f"Target old_string matched {count} times in '{resolved}'; set replace_all=True or provide more context.")

        self._push_undo(resolved, raw_prev)
        updated_text = prev_text.replace(old_norm, new_norm) if replace_all else prev_text.replace(old_norm, new_norm, 1)
        raw_out = _encode_text(updated_text, encoding)
        mtime = self._write_raw_handle(resolved, raw_out)
        return EditResult(
            path=str(resolved),
            replacements=count if replace_all else 1,
            bytes_written=len(raw_out),
            sha256=hashlib.sha256(raw_out).hexdigest(),
            mtime=mtime,
            encoding=encoding,
            newline=newline,
        )

    def undo_last_edit(self, path: str | Path) -> bool:
        """Restores the most recent pre-edit snapshot for a file."""
        resolved = self._resolve_target(path, "write")
        key = str(resolved).lower()
        with self._undo_lock:
            stack = self._undo_stack.get(key)
            if not stack:
                return False
            prev_raw = stack.pop()
        self._write_raw_handle(resolved, prev_raw)
        return True

    async def aread_file(self, path: str | Path) -> FileSnapshot:
        async with self._get_async_lock(Path(path)):
            return await asyncio.to_thread(self.read_file, path)

    async def awrite_file(self, path: str | Path, content: str, encoding: str = "utf-8", newline: str = "\n") -> EditResult:
        async with self._get_async_lock(Path(path)):
            return await asyncio.to_thread(self.write_file, path, content, encoding, newline)

    async def aappend_file(self, path: str | Path, content: str) -> EditResult:
        async with self._get_async_lock(Path(path)):
            return await asyncio.to_thread(self.append_file, path, content)

    async def aedit_file(
        self,
        path: str | Path,
        old_string: str,
        new_string: str,
        expected_mtime: Optional[float] = None,
        expected_sha256: Optional[str] = None,
        replace_all: bool = False,
    ) -> EditResult:
        async with self._get_async_lock(Path(path)):
            return await asyncio.to_thread(
                self.edit_file,
                path,
                old_string,
                new_string,
                expected_mtime,
                expected_sha256,
                replace_all,
            )
