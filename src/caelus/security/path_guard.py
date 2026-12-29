"""Windows filesystem security guard enforcing handle-based canonicalization, boundary containment, and secret protection."""

import logging
import os
import re
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple, Union

import ctypes
from ctypes import wintypes

from caelus.protocols import CaelusError
from caelus.win32_types import configure_kernel32

logger = logging.getLogger(__name__)

# Win32 Constants and Structures
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
DELETE = 0x00010000
SYNCHRONIZE = 0x00100000
FILE_APPEND_DATA = 0x0004
FILE_SHARE_READ = 0x00000001
FILE_SHARE_WRITE = 0x00000002
FILE_SHARE_DELETE = 0x00000004
CREATE_NEW = 1
CREATE_ALWAYS = 2
OPEN_EXISTING = 3
OPEN_ALWAYS = 4
TRUNCATE_EXISTING = 5
FILE_ATTRIBUTE_NORMAL = 0x00000080
FILE_ATTRIBUTE_DIRECTORY = 0x00000010
FILE_ATTRIBUTE_REPARSE_POINT = 0x00000400
FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
FILE_DISPOSITION_INFO_CLASS = 4
ERROR_ALREADY_EXISTS = 183
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
FILE_NAME_NORMALIZED = 0x0
VOLUME_NAME_DOS = 0x0


class FILE_DISPOSITION_INFO(ctypes.Structure):
    _fields_ = [("DeleteFile", wintypes.BOOLEAN)]


class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", wintypes.FILETIME),
        ("ftLastAccessTime", wintypes.FILETIME),
        ("ftLastWriteTime", wintypes.FILETIME),
        ("dwVolumeSerialNumber", wintypes.DWORD),
        ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD),
        ("nNumberOfLinks", wintypes.DWORD),
        ("nFileIndexHigh", wintypes.DWORD),
        ("nFileIndexLow", wintypes.DWORD),
    ]

IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003
IO_REPARSE_TAG_SYMLINK = 0xA000000C


class WIN32_FIND_DATAW(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", wintypes.FILETIME),
        ("ftLastAccessTime", wintypes.FILETIME),
        ("ftLastWriteTime", wintypes.FILETIME),
        ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD),
        ("dwReserved0", wintypes.DWORD),  # Reparse tag if dwFileAttributes has FILE_ATTRIBUTE_REPARSE_POINT
        ("dwReserved1", wintypes.DWORD),
        ("cFileName", wintypes.WCHAR * 260),
        ("cAlternateFileName", wintypes.WCHAR * 14),
    ]


if sys.platform == "win32":
    kernel32 = configure_kernel32(ctypes.WinDLL("kernel32", use_last_error=True))
else:
    kernel32 = None

# Windows reserved DOS device names (case-insensitive, with or without extension)
DOS_DEVICE_RE = re.compile(r"^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|CLOCK\$|COM[0-9]|LPT[0-9])(\..*)?$", re.IGNORECASE)

# Protected directory names (matched case-insensitively against components)
PROTECTED_DIRECTORY_NAMES = frozenset({
    ".caelus",
    ".secrets",
    ".credentials",
    ".pki",
    ".git",
    ".ssh",
    ".gnupg",
    ".gpg",
    ".aws",
    ".azure",
    ".gcp",
    ".kube",
    ".docker",
    ".vault",
})

# Protected exact file names (matched case-insensitively)
PROTECTED_EXACT_FILENAMES = frozenset({
    ".env",
    "master.key",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
    "credentials",
    "credentials.json",
    "credentials.ini",
    "credentials.xml",
    "service_account.json",
    "service-account.json",
    "audit.db",
    "audit.key",
    "audit_ledger.db",
    "audit_secrets",
    "audit_secrets.json",
    "memory_deletions.db",
    "memory_deletions.db-wal",
    "memory_deletions.db-shm",
    "tombstone.key",
    "secrets.json",
    "secrets.yaml",
    "secrets.yml",
    "secrets.ini",
    "secrets.toml",
    "htpasswd",
})

# Protected sensitive file extensions (matched case-insensitively)
PROTECTED_EXTENSIONS = frozenset({
    ".key",
    ".pem",
    ".pkcs12",
    ".pfx",
    ".p12",
    ".kdbx",
    ".keystore",
    ".jks",
})

# Protected filename prefixes (matched case-insensitively)
PROTECTED_PREFIXES = (
    ".env.",
    "secrets.",
    "id_rsa",
    "id_ed25519",
    "id_ecdsa",
    "id_dsa",
)


class PathSecurityViolationError(CaelusError):
    """Raised when a path fails canonical containment, uses reserved names, attempts traversal, or targets secrets."""
    pass


class WindowsPathGuard:
    """Centralized filesystem path authorizer designed for Windows NTFS/ReFS security semantics."""

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        allowed_roots: Optional[List[Path]] = None,
        protected_dirs: Optional[Iterable[str]] = None,
        protected_files: Optional[Iterable[str]] = None,
        protected_extensions: Optional[Iterable[str]] = None,
        protected_prefixes: Optional[Iterable[str]] = None,
    ) -> None:
        raw_ws = (workspace_root or Path.cwd()).resolve()
        self.workspace_root = Path(self._clean_extended_prefix(os.path.realpath(raw_ws)))

        if allowed_roots:
            self.allowed_roots = [
                Path(self._clean_extended_prefix(os.path.realpath(r)))
                for r in allowed_roots
            ]
        else:
            self.allowed_roots = [self.workspace_root]

        self.protected_dirs: Set[str] = (
            {d.lower() for d in protected_dirs}
            if protected_dirs is not None
            else set(PROTECTED_DIRECTORY_NAMES)
        )
        self.protected_files: Set[str] = (
            {f.lower() for f in protected_files}
            if protected_files is not None
            else set(PROTECTED_EXACT_FILENAMES)
        )
        self.protected_extensions: Set[str] = (
            {e.lower() for e in protected_extensions}
            if protected_extensions is not None
            else set(PROTECTED_EXTENSIONS)
        )
        self.protected_prefixes: Tuple[str, ...] = (
            tuple(p.lower() for p in protected_prefixes)
            if protected_prefixes is not None
            else PROTECTED_PREFIXES
        )

    @staticmethod
    def _clean_extended_prefix(path_str: str) -> str:
        """Strips the Win32 \\?\\ extended prefix if present."""
        if path_str.startswith("\\\\?\\UNC\\"):
            return "\\\\" + path_str[8:]
        if path_str.startswith("\\\\?\\"):
            return path_str[4:]
        return path_str

    def _validate_syntax(self, path_str: str) -> None:
        """Validates raw string format against null bytes, UNC paths, DOS devices, and alternate streams."""
        if not path_str or not path_str.strip():
            raise PathSecurityViolationError("Path is empty or whitespace.")

        if "\x00" in path_str:
            raise PathSecurityViolationError("Path contains prohibited null byte.")

        # UNC paths (\\server\share) and raw device namespaces (\\.\, \\?\)
        if path_str.startswith(("\\\\", "//")):
            raise PathSecurityViolationError("UNC or raw device namespaces are strictly prohibited.")

        # Alternate Data Streams (ADS): colon anywhere other than single-letter drive specifier (C:)
        clean = path_str
        if len(clean) >= 2 and clean[1] == ":" and clean[0].isalpha():
            clean = clean[2:]
        if ":" in clean:
            raise PathSecurityViolationError(f"Path contains prohibited Alternate Data Stream specifier: '{path_str}'.")

        # Reserved DOS device names and component format validation
        # Normalize separators and inspect each component
        norm_parts = re.split(r"[\\/]+", path_str)
        for part in norm_parts:
            if not part:
                continue

            # Trailing dots or spaces in path components (NTFS silent truncation evasion)
            if part not in (".", "..") and (part.endswith(".") or part.endswith(" ")):
                raise PathSecurityViolationError(f"Path component has prohibited trailing dot or space: '{part}'.")

            if DOS_DEVICE_RE.match(part):
                raise PathSecurityViolationError(f"Path targets reserved DOS device name: '{part}'.")

    def _reject_dangling_or_escaping_reparse_ancestors(self, path: Path, original_str: str) -> None:
        """Fail closed if path or any lexically existing ancestor is a dangling or escaping reparse point."""
        curr = Path(os.path.normpath(str(path)))
        while True:
            curr_str = str(curr)
            if os.path.lexists(curr_str):
                is_reparse, tag = self._is_reparse_point(curr_str)
                if is_reparse:
                    if not os.path.exists(curr_str):
                        tag_str = hex(tag) if tag is not None else "unknown"
                        raise PathSecurityViolationError(
                            f"Path '{original_str}' traverses a dangling symlink or broken reparse point "
                            f"at '{curr_str}' (tag: {tag_str})."
                        )
                    resolved_str = self._clean_extended_prefix(os.path.realpath(curr_str))
                    if not any(self.is_contained_within(resolved_str, root) for root in self.allowed_roots):
                        raise PathSecurityViolationError(
                            f"Target path '{original_str}' resolves outside approved workspace ({self.workspace_root})."
                        )
            if curr == curr.parent:
                break
            curr = curr.parent

    def canonicalize(self, path_str: str) -> Path:
        """Resolves target path to its true canonical physical destination, dereferencing symlinks and junctions."""
        self._validate_syntax(path_str)

        raw_path = Path(path_str)
        if not raw_path.is_absolute():
            ws_name = self.workspace_root.name
            parts = raw_path.parts
            if ws_name and len(parts) > 1 and parts[0].lower() == ws_name.lower():
                nested = self.workspace_root / raw_path
                if not os.path.lexists(str(nested)):
                    raw_path = Path(*parts[1:])
            candidate = self.workspace_root / raw_path
        else:
            candidate = raw_path

        # If the file or directory exists on disk, os.path.realpath calls GetFinalPathNameByHandleW
        # which dereferences all intermediate symlinks, junctions, and short 8.3 aliases.
        if candidate.exists():
            resolved_str = os.path.realpath(str(candidate))
            canonical = Path(self._clean_extended_prefix(resolved_str))
        else:
            # For nonexistent target paths (or dangling symlinks / broken junctions),
            # stop at the first lexically existing component rather than skipping past a broken link.
            curr = candidate
            missing_parts = []
            while not os.path.lexists(str(curr)) and curr != curr.parent:
                missing_parts.append(curr.name)
                curr = curr.parent

            if not os.path.lexists(str(curr)):
                raise PathSecurityViolationError(f"Unverifiable path: ancestor directory does not exist for '{path_str}'.")

            self._reject_dangling_or_escaping_reparse_ancestors(curr, path_str)

            if not os.path.exists(str(curr)):
                raise PathSecurityViolationError(f"Unverifiable path: ancestor directory does not exist for '{path_str}'.")

            canonical_ancestor = Path(self._clean_extended_prefix(os.path.realpath(str(curr))))
            for part in reversed(missing_parts):
                canonical_ancestor = canonical_ancestor / part
            canonical = canonical_ancestor

        return canonical

    def check_sensitive_path(
        self,
        target: Path,
        original_str: Optional[str] = None,
        relative_to: Optional[Path] = None,
    ) -> Optional[str]:
        """Inspects canonical path and original string for protected directories and sensitive secrets.

        Returns:
            A descriptive violation string if the path targets sensitive secrets/directories, or None if safe.
        """
        # 1. Inspect directory components in original_str (defense-in-depth against pre-canonical evasion)
        if original_str:
            norm_parts = re.split(r"[\\/]+", original_str.strip())
            for part in norm_parts:
                part_clean = part.strip().lower()
                if part_clean in self.protected_dirs:
                    return f"input path targets protected directory '{part}'"

        # 2. Inspect path components in canonical path
        # If relative_to is provided, check components relative to the allowed root;
        # otherwise check all components.
        parts_to_check = target.parts
        if relative_to is not None:
            try:
                parts_to_check = target.relative_to(relative_to).parts
            except ValueError:
                parts_to_check = target.parts

        for part in parts_to_check:
            part_clean = part.strip().lower()
            if part_clean in self.protected_dirs:
                return f"targets protected directory '{part}'"

        # 3. Inspect target file name
        target_name = target.name.strip().lower()

        # Exact match
        if target_name in self.protected_files:
            return f"targets sensitive file '{target.name}'"

        # SSH private keys (e.g. id_rsa, id_ed25519, stolen_id_rsa, id_rsa_prod)
        if any(ssh_term in target_name for ssh_term in ("id_rsa", "id_ed25519", "id_ecdsa", "id_dsa")):
            return f"targets SSH private key secret ('{target.name}')"

        # Prefixes
        for prefix in self.protected_prefixes:
            if target_name.startswith(prefix):
                return f"targets sensitive file pattern '{prefix}*' ('{target.name}')"

        # Suffix / extension checks
        if target_name.endswith(".env"):
            return f"targets environment configuration secret ('{target.name}')"

        suffix = target.suffix.lower()
        if suffix in self.protected_extensions:
            return f"targets sensitive cryptographic or secret key file (extension '{suffix}')"

        # Specific credential data files: e.g. aws_credentials.ini, service_account.json, audit_secrets.json
        data_exts = (".json", ".ini", ".xml", ".yaml", ".yml", ".toml", ".txt", ".conf", ".cfg", "")
        if target_name.endswith(data_exts):
            if any(term in target_name for term in ("credential", "service_account", "service-account")):
                return f"targets credential configuration file ('{target.name}')"
            if "audit" in target_name and any(term in target_name for term in ("secret", "key", ".db", "token")):
                return f"targets audit secret file ('{target.name}')"
            if "master" in target_name and "key" in target_name:
                return f"targets master key secret ('{target.name}')"

        # 4. Check original_str basename if provided (defense-in-depth)
        if original_str:
            raw_base = Path(original_str.strip()).name.strip().lower()
            if raw_base in self.protected_files:
                return f"targets sensitive file '{raw_base}'"
            for prefix in self.protected_prefixes:
                if raw_base.startswith(prefix):
                    return f"targets sensitive file pattern '{prefix}*' ('{raw_base}')"
            if raw_base.endswith(".env"):
                return f"targets environment configuration secret ('{raw_base}')"
            if Path(original_str).suffix.lower() in self.protected_extensions:
                return f"targets sensitive cryptographic or secret key file (extension '{Path(original_str).suffix}')"

        return None

    def authorize_path(self, path_str: str, mode: str = "read") -> Path:
        """Authorizes and returns canonical Path if contained strictly within allowed roots
        and does not target protected directories or sensitive application secrets.

        Raises:
            PathSecurityViolationError: If path attempts traversal, escapes permitted roots,
                                        or targets protected directories/sensitive files.
        """
        canonical = self.canonicalize(path_str)
        canon_norm = os.path.normcase(str(canonical))

        # 1. Workspace Boundary Containment Verification
        is_contained = False
        matching_root = None
        for root in self.allowed_roots:
            root_norm = os.path.normcase(str(root))
            # Must either match the root exactly or be a direct descendant beneath root
            if canon_norm == root_norm or canon_norm.startswith(root_norm + os.sep):
                is_contained = True
                matching_root = root
                break

        if not is_contained:
            raise PathSecurityViolationError(
                f"Target path '{path_str}' resolves outside approved workspace ({self.workspace_root})."
            )

        # 2. Defense-in-depth: Protected Directory & Sensitive Secret Protection
        violation = self.check_sensitive_path(canonical, original_str=path_str, relative_to=matching_root)
        if violation:
            raise PathSecurityViolationError(
                f"Access to protected path '{path_str}' is strictly prohibited: {violation}."
            )

        return canonical

    def is_safe_path(self, path_str: str, mode: str = "read") -> bool:
        """Returns True if path passes canonical authorization, False otherwise."""
        try:
            self.authorize_path(path_str, mode=mode)
            return True
        except (PathSecurityViolationError, Exception):
            return False

    @staticmethod
    def is_contained_within(target: str | Path, root: str | Path) -> bool:
        """Verifies component-aware boundary matching with explicit directory separator boundary checking.

        Prevents prefix collision attacks such as C:\\workspace_evil matching C:\\workspace.
        Expands 8.3 short aliases to canonical names via realpath.
        """
        target_norm = os.path.normcase(os.path.realpath(str(target)))
        root_norm = os.path.normcase(os.path.realpath(str(root)))
        return target_norm == root_norm or target_norm.startswith(root_norm + os.sep)

    @staticmethod
    def _get_full_path_name(path_str: str) -> str:
        """Resolves path string using Win32 GetFullPathNameW or os.path.abspath."""
        if kernel32 is not None:
            buf = ctypes.create_unicode_buffer(32768)
            file_part = wintypes.LPWSTR()
            res = kernel32.GetFullPathNameW(path_str, 32768, buf, ctypes.byref(file_part))
            if res != 0:
                return buf.value
        return os.path.abspath(path_str)

    @staticmethod
    def _is_valid_handle(handle: Optional[int]) -> bool:
        return handle not in (None, 0, -1, INVALID_HANDLE_VALUE, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFF)

    @classmethod
    def _is_reparse_point(cls, path_str: str) -> Tuple[bool, Optional[int]]:
        """Returns (is_symlink_or_reparse, reparse_tag) without following the leaf."""
        norm_path = os.path.normpath(path_str)
        tag: Optional[int] = None
        try:
            is_link = os.path.islink(norm_path)
        except OSError:
            is_link = False

        if kernel32 is not None:
            attrs = kernel32.GetFileAttributesW(norm_path)
            has_attr = attrs != INVALID_FILE_ATTRIBUTES and bool(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
            if is_link or has_attr:
                wfd = WIN32_FIND_DATAW()
                h_find = kernel32.FindFirstFileW(norm_path, ctypes.byref(wfd))
                if cls._is_valid_handle(h_find):
                    if wfd.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
                        tag = int(wfd.dwReserved0)
                    kernel32.FindClose(h_find)
                return True, tag
            return False, None

        if is_link:
            return True, None
        try:
            st = os.lstat(norm_path)
            if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                return True, getattr(st, "st_reparse_tag", None)
        except OSError:
            pass
        return False, None

    @staticmethod
    def _is_untrusted_reparse(path_str: str, tag: Optional[int]) -> bool:
        """Returns True for symlinks, mount points, unreadable tags, or dangling reparse points."""
        if tag is None or tag in (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK):
            return True
        try:
            if os.path.islink(path_str):
                return True
        except OSError:
            return True
        return not os.path.exists(path_str)

    @classmethod
    def _check_ancestor_reparse_points(cls, directory_path: str) -> None:
        """Inspects directory and all lexically existing ancestors for untrusted or dangling reparse points."""
        curr = os.path.normpath(os.path.abspath(directory_path))
        while curr:
            if os.path.lexists(curr):
                is_reparse, reparse_tag = cls._is_reparse_point(curr)
                if is_reparse and cls._is_untrusted_reparse(curr, reparse_tag):
                    tag_str = hex(reparse_tag) if reparse_tag is not None else "unknown"
                    raise PathSecurityViolationError(
                        f"Parent directory component '{curr}' contains an untrusted reparse point "
                        f"(tag: {tag_str})."
                    )
            parent = os.path.dirname(curr)
            if parent == curr:
                break
            curr = parent

    @classmethod
    def _cleanup_new_file(
        cls,
        full_path: str,
        file_info: Optional[BY_HANDLE_FILE_INFORMATION] = None,
    ) -> None:
        """Deletes a newly created regular file only if it is neither a reparse point nor a hardlink."""
        if not os.path.lexists(full_path):
            return
        is_reparse, _ = cls._is_reparse_point(full_path)
        if is_reparse:
            return
        if file_info is not None:
            if file_info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT or file_info.nNumberOfLinks > 1:
                return
        else:
            try:
                st = os.lstat(full_path)
                if st.st_nlink > 1 or (getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT):
                    return
            except OSError:
                return
        try:
            kernel32.DeleteFileW(full_path)
        except Exception:
            pass

    def create_sandboxed_file_handle(self, target_path: str | Path, access_mode: str = "r") -> int:
        """Opens or creates a file within the authorized workspace using a handle-first verification protocol.

        Protocol sequence:
        1. Component-Aware Parent Verification:
           Validates the canonical parent directory using GetFullPathNameW. Verifies that the path
           matches an authorized workspace root with explicit directory separator '\\' boundary checking
           (preventing sibling prefix attacks like 'C:\\workspace_evil' matching 'C:\\workspace').
           Rejects parent directories containing untrusted reparse points
           (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK).
        2. Handle Creation:
           Opens/creates the target using Win32 CreateFileW with standard file attributes.
           FILE_FLAG_BACKUP_SEMANTICS is used exclusively for directory operations.
        3. Post-Open Verification:
           Calls GetFinalPathNameByHandleW(hTarget, FILE_NAME_NORMALIZED | VOLUME_NAME_DOS) to retrieve
           the true physical on-disk path of the open handle.
        4. Fail-Closed Enforcement:
           If the normalized physical path fails component-aware boundary matching against the authorized
           workspace roots or targets sensitive protected secrets/directories, the handle is immediately
           closed, any uncommitted newly created file is deleted, an audit alert is logged, and
           PathSecurityViolationError is raised.

        Documented Limitations:
           GetFinalPathNameByHandleW mitigates junction and symlink redirection for direct file calls;
           it does not eliminate all TOCTOU vulnerabilities (e.g. ancestor directory manipulation by other
           same-user processes, or external CLI tools operating on raw path strings).

        Returns:
            An integer Win32 HANDLE to the opened file. The caller is responsible for closing the handle
            via close_handle() or kernel32.CloseHandle().

        Raises:
            PathSecurityViolationError: If boundary checks, reparse point detection, or post-open
                                        verification fails.
            OSError: If Win32 CreateFileW fails due to OS-level I/O errors.
        """
        target_str = str(target_path)
        self._validate_syntax(target_str)

        raw_path = Path(target_str)
        if not raw_path.is_absolute():
            candidate = str(self.workspace_root / raw_path)
        else:
            candidate = target_str

        full_path = self._get_full_path_name(candidate)
        parent_dir = os.path.dirname(full_path)

        # 1. Component-Aware Parent Verification
        parent_authorized = False
        matching_root = None
        for root in self.allowed_roots:
            if self.is_contained_within(parent_dir, root):
                parent_authorized = True
                matching_root = root
                break

        if not parent_authorized:
            raise PathSecurityViolationError(
                f"Parent directory '{parent_dir}' of target '{target_str}' is outside authorized workspace ({self.workspace_root})."
            )

        # Check for untrusted or dangling reparse points in parent, ancestors, and leaf
        self._check_ancestor_reparse_points(parent_dir)
        if os.path.lexists(full_path):
            is_leaf_reparse, leaf_tag = self._is_reparse_point(full_path)
            if is_leaf_reparse and self._is_untrusted_reparse(full_path, leaf_tag):
                tag_str = hex(leaf_tag) if leaf_tag is not None else "unknown"
                raise PathSecurityViolationError(
                    f"Target path '{target_str}' is an untrusted symlink or reparse point (tag: {tag_str})."
                )

        # Pre-open check for sensitive targets
        violation = self.check_sensitive_path(Path(full_path), original_str=target_str, relative_to=matching_root)
        if violation:
            raise PathSecurityViolationError(
                f"Access to protected path '{target_str}' is strictly prohibited: {violation}."
            )

        # Parse access mode; write-truncating modes use OPEN_ALWAYS and truncate only after handle verification.
        mode_str = access_mode.lower().strip()
        is_mutating = True
        should_truncate = False
        if mode_str in ("r", "read", "rb"):
            desired_access = GENERIC_READ
            creation_disposition = OPEN_EXISTING
            share_mode = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE
            is_mutating = False
        elif mode_str in ("w", "write", "wb", "wt"):
            desired_access = GENERIC_WRITE
            creation_disposition = OPEN_ALWAYS
            share_mode = FILE_SHARE_READ | FILE_SHARE_WRITE
            should_truncate = True
        elif mode_str in ("a", "append", "ab", "at"):
            desired_access = GENERIC_WRITE | FILE_APPEND_DATA
            creation_disposition = OPEN_ALWAYS
            share_mode = FILE_SHARE_READ | FILE_SHARE_WRITE
        elif mode_str in ("r+", "rb+", "r+b"):
            desired_access = GENERIC_READ | GENERIC_WRITE
            creation_disposition = OPEN_EXISTING
            share_mode = FILE_SHARE_READ | FILE_SHARE_WRITE
        elif mode_str in ("w+", "wb+", "w+b", "wt+", "w+t"):
            desired_access = GENERIC_READ | GENERIC_WRITE
            creation_disposition = OPEN_ALWAYS
            share_mode = FILE_SHARE_READ | FILE_SHARE_WRITE
            should_truncate = True
        elif mode_str in ("a+", "ab+", "a+b", "rw"):
            desired_access = GENERIC_READ | GENERIC_WRITE
            creation_disposition = OPEN_ALWAYS
            share_mode = FILE_SHARE_READ | FILE_SHARE_WRITE
        else:
            raise ValueError(f"Unsupported access mode: '{access_mode}'.")

        if kernel32 is None:
            raise RuntimeError("WindowsPathGuard handle-first operations require Windows (kernel32).")

        # Record lexical existence prior to CreateFileW so dangling links are never misclassified as new.
        existed_before = os.path.lexists(full_path)

        # 2. Handle Creation (open reparse points directly so CreateFileW never follows a swapped leaf link)
        is_directory = os.path.isdir(full_path)
        flags = (FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT) if is_directory else FILE_FLAG_OPEN_REPARSE_POINT

        hTarget = kernel32.CreateFileW(
            full_path,
            desired_access,
            share_mode,
            None,
            creation_disposition,
            flags,
            None,
        )
        last_err = ctypes.get_last_error()

        if not self._is_valid_handle(hTarget):
            raise OSError(last_err, f"CreateFileW failed for '{full_path}' with Win32 error {last_err}.")

        created_new_file = (not existed_before) and (last_err != ERROR_ALREADY_EXISTS)

        # 3 & 4. Handle-first reparse/hardlink + physical path + boundary verification
        self._verify_opened_handle(
            hTarget,
            full_path,
            target_str,
            cleanup_new_file=created_new_file,
            reject_hardlinks=is_mutating,
        )

        # Truncate only after all handle verification checks succeed.
        if should_truncate:
            if not kernel32.SetEndOfFile(hTarget):
                trunc_err = ctypes.get_last_error()
                kernel32.CloseHandle(hTarget)
                raise OSError(trunc_err, f"SetEndOfFile failed for '{full_path}' with Win32 error {trunc_err}.")

        return int(hTarget)

    def _verify_opened_handle(
        self,
        hTarget: int,
        full_path: str,
        target_str: str,
        cleanup_new_file: bool = False,
        reject_hardlinks: bool = False,
    ) -> Path:
        """Verifies handle attributes, link count, and physical path; closes & raises on violation."""
        file_info = BY_HANDLE_FILE_INFORMATION()
        if not kernel32.GetFileInformationByHandle(hTarget, ctypes.byref(file_info)):
            err = ctypes.get_last_error()
            kernel32.CloseHandle(hTarget)
            if cleanup_new_file:
                self._cleanup_new_file(full_path, file_info=None)
            logger.error(f"[SECURITY ALERT] GetFileInformationByHandle failed for '{full_path}': Win32 error {err}")
            raise PathSecurityViolationError(
                f"Fail-closed: could not inspect handle information for '{full_path}' (Win32 error {err})."
            )

        if file_info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT:
            kernel32.CloseHandle(hTarget)
            logger.error(f"[SECURITY ALERT] Refused handle to reparse point '{full_path}'.")
            raise PathSecurityViolationError(
                f"Access to path '{target_str}' failed handle-first post-open verification: target is a reparse point."
            )

        if reject_hardlinks and file_info.nNumberOfLinks > 1:
            kernel32.CloseHandle(hTarget)
            logger.error(
                f"[SECURITY ALERT] Refused mutating handle to hardlinked file '{full_path}' "
                f"(nNumberOfLinks={file_info.nNumberOfLinks})."
            )
            raise PathSecurityViolationError(
                f"Access to path '{target_str}' failed handle-first post-open verification: "
                f"hardlinked files ({file_info.nNumberOfLinks} links) cannot be opened for mutation."
            )

        buf = ctypes.create_unicode_buffer(32768)
        res = kernel32.GetFinalPathNameByHandleW(
            hTarget,
            buf,
            32768,
            FILE_NAME_NORMALIZED | VOLUME_NAME_DOS,
        )

        if res == 0:
            err = ctypes.get_last_error()
            kernel32.CloseHandle(hTarget)
            if cleanup_new_file:
                self._cleanup_new_file(full_path, file_info=file_info)
            logger.error(f"[SECURITY ALERT] GetFinalPathNameByHandleW failed for '{full_path}': Win32 error {err}")
            raise PathSecurityViolationError(
                f"Fail-closed: could not verify physical path for handle '{full_path}' (Win32 error {err})."
            )

        physical_path_str = self._clean_extended_prefix(buf.value)
        physical_path = Path(physical_path_str)

        contained = False
        phys_matching_root = None
        for root in self.allowed_roots:
            if self.is_contained_within(physical_path, root):
                contained = True
                phys_matching_root = root
                break

        if not contained:
            post_violation = f"Physical path '{physical_path_str}' escapes authorized workspace ({self.workspace_root})"
        else:
            post_violation = self.check_sensitive_path(physical_path, relative_to=phys_matching_root)

        if post_violation:
            kernel32.CloseHandle(hTarget)
            if cleanup_new_file:
                self._cleanup_new_file(full_path, file_info=file_info)
            logger.error(f"[SECURITY ALERT] Handle-first security violation: {post_violation}")
            raise PathSecurityViolationError(
                f"Access to path '{target_str}' failed handle-first post-open verification: {post_violation}."
            )
        return physical_path

    def delete_sandboxed_file(self, target: Union[str, Path]) -> bool:
        """Deletes a file strictly handle-first using DELETE|SYNCHRONIZE + SetFileInformationByHandle.

        Never uses FILE_FLAG_DELETE_ON_CLOSE; rejects directories and marks FileDispositionInfo
        only after GetFinalPathNameByHandleW confirms boundary & sensitive-path safety.
        Returns True if deleted, False if target did not exist.
        """
        target_str = str(target)
        authorized = self.authorize_path(target, mode="write")

        if os.path.isdir(authorized):
            raise PathSecurityViolationError(
                f"Cannot delete directory '{target_str}' via handle-first file deletion."
            )

        if kernel32 is None:
            if authorized.exists():
                authorized.unlink()
                return True
            return False

        full_path = str(authorized)
        hTarget = kernel32.CreateFileW(
            full_path,
            DELETE | SYNCHRONIZE,
            FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
            None,
            OPEN_EXISTING,
            FILE_ATTRIBUTE_NORMAL,
            None,
        )

        if hTarget is None or hTarget == 0 or hTarget == -1 or hTarget == 0xFFFFFFFFFFFFFFFF or hTarget == 0xFFFFFFFF:
            err = ctypes.get_last_error()
            if err in (2, 3):  # ERROR_FILE_NOT_FOUND / ERROR_PATH_NOT_FOUND
                return False
            if err == 5 and os.path.isdir(authorized):
                raise PathSecurityViolationError(
                    f"Cannot delete directory '{target_str}' via handle-first file deletion."
                )
            raise OSError(err, f"CreateFileW(DELETE) failed for '{full_path}' with Win32 error {err}.")

        try:
            physical_path = self._verify_opened_handle(
                hTarget, full_path, target_str, cleanup_new_file=False
            )
        except Exception:
            raise

        if os.path.isdir(physical_path):
            kernel32.CloseHandle(hTarget)
            raise PathSecurityViolationError(
                f"Cannot delete directory '{target_str}' via handle-first file deletion."
            )

        disp = FILE_DISPOSITION_INFO(DeleteFile=True)
        ok = kernel32.SetFileInformationByHandle(
            hTarget,
            FILE_DISPOSITION_INFO_CLASS,
            ctypes.byref(disp),
            ctypes.sizeof(disp),
        )
        set_err = ctypes.get_last_error() if not ok else 0
        kernel32.CloseHandle(hTarget)
        if not ok:
            raise OSError(set_err, f"SetFileInformationByHandle(FileDispositionInfo) failed: Win32 error {set_err}")
        return True

    @staticmethod
    def close_handle(handle: int) -> bool:
        """Safely closes a Win32 file handle."""
        if kernel32 is not None and handle not in (0, -1, 0xFFFFFFFFFFFFFFFF, 0xFFFFFFFF):
            return bool(kernel32.CloseHandle(handle))
        return False


