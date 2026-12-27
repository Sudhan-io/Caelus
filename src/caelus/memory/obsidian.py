"""Local-first Obsidian Markdown vault connector and Knowledge Graph extractor."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import hashlib
import logging
import os
from pathlib import Path
import re
import tempfile
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from caelus.config import ObsidianConfig
from caelus.security.path_guard import WindowsPathGuard
from caelus.types import MemoryRecord

logger = logging.getLogger(__name__)

_WIKILINK_RE = re.compile(r"(?<!!)\[\[([^\]|#\n]+?)(?:#[^\]|\n]+)?(?:\|[^\]\n]+)?\]\]")
_INLINE_TAG_RE = re.compile(r"(?:^|\s)#([A-Za-z][A-Za-z0-9_/-]{0,63})(?=\s|$|[.,;:!?)\]])")
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")


def _is_reparse_or_link(p: Path) -> bool:
    """Return True if path is a symlink or Windows NTFS junction."""
    if p.is_symlink():
        return True
    is_junc = getattr(os.path, "isjunction", None)
    if callable(is_junc):
        try:
            return bool(is_junc(p))
        except OSError:
            return True
    return False


@dataclass
class ParsedNote:
    """Structured representation of an Obsidian Markdown note."""

    title: str
    body: str
    frontmatter: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    wikilinks: List[str] = field(default_factory=list)


def canonical_node_id(name: str) -> str:
    """Normalize a note title, link target, or tag into a canonical Knowledge Graph ID."""
    return " ".join(name.strip().split()).lower()


def _parse_frontmatter(raw_text: str) -> Tuple[Dict[str, Any], str]:
    """Parse minimal YAML frontmatter block (`--- ... ---`) without external dependencies."""
    if not raw_text.startswith("---"):
        return {}, raw_text

    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw_text

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() in ("---", "..."):
            end_idx = idx
            break
    if end_idx is None:
        return {}, raw_text

    fm: Dict[str, Any] = {}
    current_list_key: Optional[str] = None
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            item = stripped[2:].strip().strip("'\"")
            if item:
                fm.setdefault(current_list_key, []).append(item)
            continue

        current_list_key = None
        if ":" not in line:
            continue
        key, _, val = line.partition(":")
        k = key.strip()
        v = val.strip()
        if not k:
            continue
        if v == "":
            fm[k] = []
            current_list_key = k
        elif v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            items = [x.strip().strip("'\"") for x in inner.split(",") if x.strip()]
            fm[k] = items
        else:
            fm[k] = v.strip("'\"")

    body = "\n".join(lines[end_idx + 1 :]).lstrip("\r\n")
    return fm, body


def parse_markdown_note(raw_text: str, fallback_title: str) -> ParsedNote:
    """Extract frontmatter, clean body, normalized tags, and [[wikilinks]] from Markdown."""
    fm, body = _parse_frontmatter(raw_text)
    title = str(fm.get("title") or fallback_title).strip() or fallback_title

    # Strip fenced and inline code blocks before extracting links/tags
    prose = _FENCED_CODE_RE.sub(" ", body)
    prose = _INLINE_CODE_RE.sub(" ", prose)

    seen_links: Set[str] = set()
    wikilinks: List[str] = []
    for m in _WIKILINK_RE.finditer(prose):
        raw_target = re.sub(r"\.md$", "", m.group(1).strip(), flags=re.IGNORECASE)
        target = canonical_node_id(raw_target)
        if target and target not in seen_links:
            seen_links.add(target)
            wikilinks.append(target)

    seen_tags: Set[str] = set()
    tags: List[str] = []
    fm_tags = fm.get("tags")
    if isinstance(fm_tags, list):
        for t in fm_tags:
            norm = canonical_node_id(str(t).lstrip("#"))
            if norm and norm not in seen_tags:
                seen_tags.add(norm)
                tags.append(norm)
    elif isinstance(fm_tags, str) and fm_tags.strip():
        for t in fm_tags.split(","):
            norm = canonical_node_id(t.lstrip("#"))
            if norm and norm not in seen_tags:
                seen_tags.add(norm)
                tags.append(norm)

    for m in _INLINE_TAG_RE.finditer(prose):
        norm = canonical_node_id(m.group(1))
        if norm and norm not in seen_tags:
            seen_tags.add(norm)
            tags.append(norm)

    return ParsedNote(
        title=title,
        body=body,
        frontmatter=fm,
        tags=tags,
        wikilinks=wikilinks,
    )


_WIKILINK_DISPLAY_RE = re.compile(r"!?\[\[([^\]|#\n]+?)(?:#[^\]|\n]+)?(?:\|([^\]\n]+))?\]\]")
_MD_LINK_RE = re.compile(r"!?\[([^\]\n]*)\]\([^)\n]*\)")
_HEADING_LINE_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
_HR_LINE_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_BLOCKQUOTE_RE = re.compile(r"^\s*>\s?")
_LIST_MARKER_RE = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?")
_EMPHASIS_RES = (
    re.compile(r"\*\*([^*\n]+)\*\*"),
    re.compile(r"__([^_\n]+)__"),
    re.compile(r"~~([^~\n]+)~~"),
    re.compile(r"\*([^\s*][^*\n]*?)\*"),
    re.compile(r"(?<![A-Za-z0-9_])_([^_\n]+)_(?![A-Za-z0-9_])"),
)


def clean_markdown_excerpt(body: str, title: str = "") -> str:
    """Return a readable plain-text excerpt of a note body for memory previews.

    Drops any leading YAML frontmatter, a first heading that merely repeats
    ``title``, heading/list/blockquote markers, emphasis and code fences, and
    renders ``[[wikilinks]]`` / ``[links](url)`` as their display text, so
    Saved Memories cards never show raw ``#``, ``**`` or ``[[...]]`` syntax.
    Code block contents are kept verbatim.
    """
    _, text = _parse_frontmatter(body or "")
    out: List[str] = []
    in_fence = False
    seen_content = False
    for raw_line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw_line.rstrip()
        if line.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            out.append(line)
            seen_content = seen_content or bool(line.strip())
            continue
        if _HR_LINE_RE.match(line):
            continue
        heading = _HEADING_LINE_RE.match(line)
        if heading:
            heading_text = heading.group(1).strip()
            if not seen_content and title and heading_text.lower() == title.strip().lower():
                continue
            line = heading_text
        else:
            line = _BLOCKQUOTE_RE.sub("", line)
            line = _LIST_MARKER_RE.sub(r"\1", line)
        line = _WIKILINK_DISPLAY_RE.sub(lambda m: (m.group(2) or m.group(1)).strip(), line)
        line = _MD_LINK_RE.sub(lambda m: m.group(1).strip(), line)
        for pattern in _EMPHASIS_RES:
            line = pattern.sub(r"\1", line)
        line = _INLINE_CODE_RE.sub(lambda m: m.group(0)[1:-1], line)
        out.append(line)
        seen_content = seen_content or bool(line.strip())
    excerpt = "\n".join(out).strip()
    return re.sub(r"\n{3,}", "\n\n", excerpt)


class ObsidianVault:
    """Security-contained connector for reading, indexing, and writing an Obsidian Markdown vault."""

    def __init__(
        self,
        vault_path: Path,
        config: Optional[ObsidianConfig] = None,
    ) -> None:
        self.config = config or ObsidianConfig(enabled=True, vault_path=vault_path)
        self.vault_path = Path(vault_path).expanduser().resolve()
        self.path_guard = WindowsPathGuard(workspace_root=self.vault_path)
        self._excluded = {f.strip().lower() for f in (self.config.exclude_folders or []) if f.strip()}
        self._excluded.update({".obsidian", ".git", ".trash"})
        self._caelus_dir_name = getattr(self.config, "safe_caelus_folder", "_caelus")
        self._caelus_unresolved = self.vault_path / self._caelus_dir_name
        self._caelus_root = self._caelus_unresolved.resolve()
        self._write_lock = threading.Lock()

    def is_available(self) -> bool:
        """Return True if the configured vault directory exists."""
        return self.vault_path.is_dir() and not _is_reparse_or_link(self.vault_path)

    def _is_excluded_rel(self, rel_path: Path) -> bool:
        parts_lower = [p.lower() for p in rel_path.parts[:-1]]
        if any(p in self._excluded for p in parts_lower):
            return True
        # Never re-ingest autoDream-exported memory notes into obsidian_note
        if len(parts_lower) >= 2 and parts_lower[0] == self._caelus_dir_name.lower() and parts_lower[1] == "memories":
            return True
        return False

    def list_markdown_files(self) -> List[Path]:
        """List all safe, non-excluded Markdown files inside the vault."""
        if not self.is_available():
            return []

        results: List[Path] = []
        max_bytes = max(1024, int(self.config.max_note_bytes))
        for root, dirs, files in os.walk(self.vault_path, followlinks=False):
            root_path = Path(root)
            kept_dirs = []
            for d in dirs:
                if d.lower() in self._excluded:
                    continue
                cand_dir = root_path / d
                if _is_reparse_or_link(cand_dir):
                    continue
                if root_path == self.vault_path and d.lower() == self._caelus_dir_name.lower():
                    # Allow user-created notes in _caelus/, but prune _caelus/memories
                    pass
                elif root_path.name.lower() == self._caelus_dir_name.lower() and d.lower() == "memories":
                    continue
                kept_dirs.append(d)
            dirs[:] = kept_dirs

            for fname in files:
                if not fname.lower().endswith(".md"):
                    continue
                fpath = root_path / fname
                if _is_reparse_or_link(fpath):
                    continue
                try:
                    rel = fpath.relative_to(self.vault_path)
                    if self._is_excluded_rel(rel):
                        continue
                    validated = self.path_guard.authorize_path(str(fpath), mode="read")
                    if validated.stat().st_size > max_bytes:
                        continue
                    results.append(validated)
                except Exception:
                    continue
        return sorted(results)

    def _read_vault_snapshot(self) -> List[Tuple[Path, str, float, str]]:
        """Read all eligible vault files off the event loop."""
        files = self.list_markdown_files()
        snapshot: List[Tuple[Path, str, float, str]] = []
        for fpath in files:
            rel_posix = fpath.relative_to(self.vault_path).as_posix()
            try:
                raw_text = fpath.read_text(encoding="utf-8", errors="replace")
                mtime = fpath.stat().st_mtime
                snapshot.append((fpath, rel_posix, mtime, raw_text))
            except OSError as exc:
                logger.debug("Failed reading Obsidian note %s: %s", rel_posix, exc)
        return snapshot

    async def sync_vault_to_store(self, store: Any) -> Dict[str, int]:
        """Incrementally index Markdown notes and [[wikilink]]/tag edges into SQLiteMemoryStore."""
        if not self.is_available() or store is None:
            return {"scanned": 0, "updated": 0, "skipped": 0}

        snapshot = await asyncio.to_thread(self._read_vault_snapshot)
        updated = 0
        skipped = 0
        active_mem_ids: Set[str] = set()
        active_node_ids: Set[str] = set()

        # Detect duplicate stems so distinct folders do not collide in kg_nodes
        stem_counts: Dict[str, int] = {}
        for fpath, _, _, _ in snapshot:
            st = canonical_node_id(fpath.stem)
            if st:
                stem_counts[st] = stem_counts.get(st, 0) + 1

        for fpath, rel_posix, mtime, raw_text in snapshot:
            stem_id = canonical_node_id(fpath.stem)
            if not stem_id:
                continue
            node_id = stem_id if stem_counts.get(stem_id, 0) <= 1 else canonical_node_id(rel_posix[:-3])
            rel_hash = hashlib.sha256(rel_posix.encode("utf-8", errors="replace")).hexdigest()[:16]
            mem_id = f"obs-{rel_hash}"

            tomb_ledger = getattr(store, "tombstone_ledger", None)
            if tomb_ledger is not None and tomb_ledger.is_tombstoned(mem_id, raw_text):
                skipped += 1
                continue

            active_node_ids.add(node_id)
            active_mem_ids.add(mem_id)

            digest = hashlib.sha256(raw_text.encode("utf-8", errors="replace")).hexdigest()
            existing = None
            if hasattr(store, "get_kg_node_sync"):
                existing = store.get_kg_node_sync(node_id)
            if existing and existing.get("content_hash") == digest and existing.get("vault_rel_path") == rel_posix:
                skipped += 1
                continue

            parsed = parse_markdown_note(raw_text, fallback_title=fpath.stem)
            summary_body = clean_markdown_excerpt(parsed.body, title=parsed.title)
            if len(summary_body) > 4000:
                summary_body = summary_body[:3997] + "..."

            record = MemoryRecord(
                id=mem_id,
                content=f"{parsed.title}\n{summary_body}" if summary_body else parsed.title,
                source="obsidian_vault",
                category="obsidian_note",
                metadata={
                    "vault_rel_path": rel_posix,
                    "kg_node_id": node_id,
                    "title": parsed.title,
                    "tags": parsed.tags,
                    "wikilinks": parsed.wikilinks,
                },
                created_at=mtime,
                trust_tier="local_verified",
            )
            tomb_ledger = getattr(store, "tombstone_ledger", None)
            if tomb_ledger is not None and tomb_ledger.is_tombstoned(mem_id, record.content):
                active_node_ids.discard(node_id)
                active_mem_ids.discard(mem_id)
                skipped += 1
                continue
            await store.store(record)

            # Replace edges BEFORE persisting content_hash so any edge failure triggers retry on next sync
            if hasattr(store, "replace_kg_edges_for_source"):
                edges: List[Tuple[str, str, float]] = []
                for link in parsed.wikilinks:
                    edges.append((link, "wikilink", 1.0))
                for tag in parsed.tags:
                    edges.append((f"#{tag}", "tagged", 0.7))
                await store.replace_kg_edges_for_source(
                    source_id=node_id,
                    edges=edges,
                    vault_rel_path=rel_posix,
                )

            if hasattr(store, "upsert_kg_node"):
                await store.upsert_kg_node(
                    node_id=node_id,
                    title=parsed.title,
                    node_type="note",
                    vault_rel_path=rel_posix,
                    tags=parsed.tags,
                    frontmatter=parsed.frontmatter,
                    content_hash=digest,
                )

            if hasattr(store, "register_kg_alias"):
                raw_aliases = parsed.frontmatter.get("aliases")
                if raw_aliases is None:
                    raw_aliases = parsed.frontmatter.get("alias")
                alias_items: List[str] = []
                if isinstance(raw_aliases, list):
                    alias_items = [str(a) for a in raw_aliases]
                elif isinstance(raw_aliases, str) and raw_aliases.strip():
                    alias_items = [a.strip() for a in raw_aliases.split(",")]
                for alias_str in alias_items:
                    alias_id = canonical_node_id(alias_str)
                    if alias_id and alias_id != node_id:
                        await store.register_kg_alias(alias_id, node_id, confidence=1.0)

            updated += 1

        if hasattr(store, "prune_stale_obsidian_notes"):
            try:
                await store.prune_stale_obsidian_notes(active_mem_ids, active_node_ids)
            except Exception as prune_err:
                logger.debug("Failed pruning stale obsidian notes: %s", prune_err)

        return {"scanned": len(snapshot), "updated": updated, "skipped": skipped}

    def write_note(
        self,
        relative_path: str,
        content: str,
        append: bool = False,
        allow_outside_caelus_dir: bool = False,
    ) -> Path:
        """Safely write or append a Markdown note inside the vault (strictly scoped to _caelus/ by default)."""
        if "\x00" in relative_path:
            raise ValueError("Note path contains prohibited NUL byte.")

        clean_rel = relative_path.strip().lstrip("/\\")
        if not clean_rel:
            raise ValueError("Note relative_path must not be empty.")
        if ":" in clean_rel or Path(clean_rel).drive:
            raise ValueError("Drive letters and ':' are prohibited in Obsidian note paths.")
        if not clean_rel.lower().endswith(".md"):
            clean_rel = f"{clean_rel}.md"

        raw_parts = Path(clean_rel).parts
        if any(p == ".." for p in raw_parts):
            raise ValueError("Path traversal '..' is prohibited in Obsidian note paths.")
        if any(p.lower() in {".obsidian", ".git", ".trash"} for p in raw_parts):
            raise ValueError("Writes to protected vault metadata directories are prohibited.")

        with self._write_lock:
            if not allow_outside_caelus_dir:
                if self._caelus_unresolved.exists() and _is_reparse_or_link(self._caelus_unresolved):
                    raise ValueError("CAELUS vault subfolder cannot be a symlink or junction.")
                resolved_caelus = self._caelus_unresolved.resolve()
                if not WindowsPathGuard.is_contained_within(resolved_caelus, self.vault_path):
                    raise ValueError("CAELUS vault subfolder resolves outside the Obsidian vault.")
                if raw_parts and raw_parts[0].lower() == self._caelus_dir_name.lower():
                    sub_parts = raw_parts[1:]
                else:
                    sub_parts = raw_parts
                if not sub_parts:
                    raise ValueError("Note relative_path must specify a file inside the CAELUS subfolder.")
                sub_rel = Path(*sub_parts)
                self._caelus_unresolved.mkdir(parents=True, exist_ok=True)
                target = self.path_guard.authorize_path(str(self._caelus_unresolved / sub_rel), mode="write")
                if not WindowsPathGuard.is_contained_within(target, resolved_caelus):
                    raise ValueError("Resolved target escapes the CAELUS vault subfolder.")
            else:
                target = self.path_guard.authorize_path(str(self.vault_path / clean_rel), mode="write")

            target.parent.mkdir(parents=True, exist_ok=True)

            if append and target.exists():
                existing = target.read_text(encoding="utf-8", errors="replace")
                final_text = f"{existing.rstrip()}\n\n{content}" if existing.strip() else content
            else:
                final_text = content

            fd, tmp_name = tempfile.mkstemp(
                dir=str(target.parent),
                prefix=f".{target.name}.",
                suffix=".tmp",
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(final_text)
                os.replace(tmp_name, target)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return target

    def export_memory_to_vault(self, record: MemoryRecord) -> Optional[Path]:
        """Export a curated MemoryRecord into `<vault>/_caelus/memories/<category>/<id>.md`."""
        if not self.is_available():
            return None
        if record.category in ("conversation_history", "obsidian_note"):
            return None
        if getattr(record, "trust_tier", "local_verified") != "local_verified":
            return None

        safe_cat = re.sub(r"[^A-Za-z0-9_-]+", "_", record.category or "general").strip("_") or "general"
        safe_id = re.sub(r"[^A-Za-z0-9_-]+", "_", record.id or "mem").strip("_") or "mem"
        rel_path = f"{self._caelus_dir_name}/memories/{safe_cat}/{safe_id}.md"

        fm_id = re.sub(r"[\r\n]+", " ", str(record.id or "")).strip()
        fm_cat = re.sub(r"[\r\n]+", " ", str(record.category or "")).strip()
        fm_src = re.sub(r"[\r\n]+", " ", str(record.source or "")).strip()
        md = (
            "---\n"
            f"id: {fm_id}\n"
            f"category: {fm_cat}\n"
            f"source: {fm_src}\n"
            f"created_at: {record.created_at}\n"
            "tags:\n"
            "  - caelus-memory\n"
            "---\n\n"
            f"# {fm_cat}: {fm_id}\n\n"
            f"{record.content.strip()}\n"
        )
        return self.write_note(rel_path, md, append=False, allow_outside_caelus_dir=False)
