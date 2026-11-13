"""Windows filesystem security guard enforcing handle-based canonicalization and boundary containment."""

import os
import re
from pathlib import Path
from typing import List, Optional

from shamu.protocols import ShamuError

# Windows reserved DOS device names (case-insensitive, with or without extension)
DOS_DEVICE_RE = re.compile(r"^(CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|CLOCK\$|COM[0-9]|LPT[0-9])(\..*)?$", re.IGNORECASE)


class PathSecurityViolationError(ShamuError):
    """Raised when a path fails canonical containment, uses reserved names, or attempts traversal."""
    pass


class WindowsPathGuard:
    """Centralized filesystem path authorizer designed for Windows NTFS/ReFS security semantics."""

    def __init__(self, workspace_root: Optional[Path] = None, allowed_roots: Optional[List[Path]] = None) -> None:
        raw_ws = (workspace_root or Path.cwd()).resolve()
        self.workspace_root = Path(self._clean_extended_prefix(os.path.realpath(raw_ws)))

        if allowed_roots:
            self.allowed_roots = [
                Path(self._clean_extended_prefix(os.path.realpath(r)))
                for r in allowed_roots
            ]
        else:
            self.allowed_roots = [self.workspace_root]

    @staticmethod
    def _clean_extended_prefix(path_str: str) -> str:
        """Strips the Win32 \\?\\ extended prefix if present."""
        if path_str.startswith(r"\\?\UNC\\"):
            return r"\\" + path_str[8:]
        if path_str.startswith(r"\\?\\"):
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

    def canonicalize(self, path_str: str) -> Path:
        """Resolves target path to its true canonical physical destination, dereferencing symlinks and junctions."""
        self._validate_syntax(path_str)

        raw_path = Path(path_str)
        if not raw_path.is_absolute():
            candidate = self.workspace_root / raw_path
        else:
            candidate = raw_path

        # If the file or directory exists on disk, os.path.realpath calls GetFinalPathNameByHandleW
        # which dereferences all intermediate symlinks, junctions, and short 8.3 aliases.
        if candidate.exists():
            resolved_str = os.path.realpath(str(candidate))
            canonical = Path(self._clean_extended_prefix(resolved_str))
        else:
            # For nonexistent target paths (e.g. creating a new file or directory),
            # walk up to find the nearest existing ancestor, canonicalize that ancestor,
            # and verify the relative non-existent tail.
            curr = candidate
            missing_parts = []
            while not curr.exists() and curr != curr.parent:
                missing_parts.append(curr.name)
                curr = curr.parent

            if not curr.exists():
                raise PathSecurityViolationError(f"Unverifiable path: ancestor directory does not exist for '{path_str}'.")

            canonical_ancestor = Path(self._clean_extended_prefix(os.path.realpath(str(curr))))
            for part in reversed(missing_parts):
                canonical_ancestor = canonical_ancestor / part
            canonical = canonical_ancestor

        return canonical

    def authorize_path(self, path_str: str, mode: str = "read") -> Path:
        """Authorizes and returns canonical Path if contained strictly within allowed roots.

        Raises:
            PathSecurityViolationError: If path attempts traversal or escapes permitted roots.
        """
        canonical = self.canonicalize(path_str)
        canon_norm = os.path.normcase(str(canonical))

        for root in self.allowed_roots:
            root_norm = os.path.normcase(str(root))
            # Must either match the root exactly or be a direct descendant beneath root
            if canon_norm == root_norm or canon_norm.startswith(root_norm + os.sep):
                return canonical

        raise PathSecurityViolationError(
            f"Target path '{path_str}' resolves outside approved workspace ({self.workspace_root})."
        )

    def is_safe_path(self, path_str: str, mode: str = "read") -> bool:
        """Returns True if path passes canonical authorization, False otherwise."""
        try:
            self.authorize_path(path_str, mode=mode)
            return True
        except (PathSecurityViolationError, Exception):
            return False

