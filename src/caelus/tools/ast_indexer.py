"""AST & Structural Symbol Indexer (PR-COD-01) for Caelus.

Provides fast, read-only symbol search and file outlining across Python,
TypeScript/JavaScript, and Rust codebases while skipping secrets, build
artifacts, and symlinked directories.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

_SKIP_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".caelus",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "target",
    "dist",
    "build",
    ".pytest_cache",
    ".mypy_cache",
    ".ssh",
    ".aws",
    ".gnupg",
    ".azure",
    ".gcp",
    ".kube",
    ".docker",
    ".vault",
    ".secrets",
    ".credentials",
    ".pki",
})

_SECRET_BASENAME_PATTERNS = (".env", ".pem", ".key", "secrets", "credentials")

_CODE_EXTS = frozenset({".py", ".ts", ".tsx", ".js", ".jsx", ".rs"})

_TS_RS_PATTERNS = [
    ("function", re.compile(r"^\s*(?:export\s+)?(?:async\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("class", re.compile(r"^\s*(?:export\s+)?(?:abstract\s+)?class\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("interface", re.compile(r"^\s*(?:export\s+)?interface\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("type", re.compile(r"^\s*(?:export\s+)?type\s+([A-Za-z_][A-Za-z0-9_]*)\s*=")),
    ("fn", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("struct", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("enum", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?enum\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("trait", re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?trait\s+([A-Za-z_][A-Za-z0-9_]*)")),
]


def _is_secret_name(name: str) -> bool:
    low = name.lower()
    return any(tok in low for tok in _SECRET_BASENAME_PATTERNS)


def extract_file_symbols(file_path: Path) -> List[Dict[str, Any]]:
    """Extracts symbols from a single source file (Python AST or TS/JS/Rust regex)."""
    if not file_path.is_file() or file_path.is_symlink():
        return []
    ext = file_path.suffix.lower()
    if ext not in _CODE_EXTS:
        return []

    try:
        text = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    symbols: List[Dict[str, Any]] = []
    if ext == ".py":
        try:
            tree = ast.parse(text, filename=str(file_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ClassDef):
                    symbols.append({
                        "name": node.name,
                        "kind": "class",
                        "line": node.lineno,
                        "end_line": getattr(node, "end_lineno", node.lineno),
                    })
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append({
                        "name": node.name,
                        "kind": "async_def" if isinstance(node, ast.AsyncFunctionDef) else "def",
                        "line": node.lineno,
                        "end_line": getattr(node, "end_lineno", node.lineno),
                    })
            symbols.sort(key=lambda s: int(s["line"]))
            return symbols
        except SyntaxError:
            pass

    for lineno, line in enumerate(text.splitlines(), start=1):
        for kind, pat in _TS_RS_PATTERNS:
            m = pat.match(line)
            if m:
                symbols.append({
                    "name": m.group(1),
                    "kind": kind,
                    "line": lineno,
                    "end_line": lineno,
                })
                break
    return symbols


def get_file_outline(file_path: Path, workspace_root: Optional[Path] = None) -> Dict[str, Any]:
    """Returns a structured symbol outline for a single authorized file."""
    if file_path.is_symlink() or _is_secret_name(file_path.name):
        from caelus.protocols import PermissionDeniedError
        raise PermissionDeniedError(f"Access to outline '{file_path.name}' is prohibited.")
    syms = extract_file_symbols(file_path)
    rel = str(file_path)
    if workspace_root is not None:
        try:
            rel = str(file_path.resolve().relative_to(workspace_root.resolve()))
        except Exception:
            rel = str(file_path)
    return {
        "file": rel,
        "symbol_count": len(syms),
        "symbols": syms,
    }


def find_symbols(
    workspace_root: Path,
    query: str,
    target_path: Optional[Path] = None,
    max_results: int = 50,
) -> List[Dict[str, Any]]:
    """Searches for symbols matching `query` across `workspace_root` (no symlinks)."""
    q_low = (query or "").strip().lower()
    raw_root = target_path or workspace_root
    if raw_root.is_symlink():
        return []
    root = raw_root.resolve()
    ws_resolved = workspace_root.resolve()
    cap = max(1, min(int(max_results), 200))
    hits: List[Dict[str, Any]] = []

    if root.is_file():
        if root.is_symlink():
            return []
        for sym in extract_file_symbols(root):
            if not q_low or q_low in sym["name"].lower():
                try:
                    rel = str(root.relative_to(ws_resolved))
                except Exception:
                    rel = str(root)
                hits.append({"file": rel, **sym})
                if len(hits) >= cap:
                    break
        return hits

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dp = Path(dirpath)
        # Filter skipped & symlinked directories in-place
        dirnames[:] = [
            d
            for d in dirnames
            if d not in _SKIP_DIRS
            and not _is_secret_name(d)
            and not (dp / d).is_symlink()
        ]
        for fname in filenames:
            if _is_secret_name(fname):
                continue
            fpath = dp / fname
            if fpath.is_symlink() or fpath.suffix.lower() not in _CODE_EXTS:
                continue
            for sym in extract_file_symbols(fpath):
                if not q_low or q_low in sym["name"].lower():
                    try:
                        rel = str(fpath.relative_to(ws_resolved))
                    except Exception:
                        rel = str(fpath)
                    hits.append({"file": rel, **sym})
                    if len(hits) >= cap:
                        return hits
    return hits
