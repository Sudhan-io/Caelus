"""Obsidian vault health audits: broken links, orphan notes, duplicate titles, and staleness."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional, Set

from pydantic import BaseModel, Field

from caelus.memory.obsidian import ObsidianVault, canonical_node_id, parse_markdown_note


class VaultAuditReport(BaseModel):
    """Structured health report for an Obsidian Markdown vault."""

    total_notes: int = 0
    broken_links: List[Dict[str, str]] = Field(default_factory=list)
    orphan_notes: List[str] = Field(default_factory=list)
    duplicate_titles: Dict[str, List[str]] = Field(default_factory=dict)
    stale_notes: List[Dict[str, Any]] = Field(default_factory=list)


class VaultAuditor:
    """Read-only quality & structural auditor for an Obsidian vault."""

    def __init__(
        self,
        vault: ObsidianVault,
        store: Optional[Any] = None,
        stale_days: float = 180.0,
    ) -> None:
        self.vault = vault
        self.store = store
        self.stale_days = max(1.0, float(stale_days))

    def audit_sync(self) -> VaultAuditReport:
        """Scans eligible vault notes and reports structural/quality issues."""
        if not self.vault.is_available():
            return VaultAuditReport()

        files = self.vault.list_markdown_files()
        if not files:
            return VaultAuditReport()

        now = time.time()
        stale_cutoff_sec = self.stale_days * 86400.0

        known_targets: Set[str] = set()
        title_to_paths: Dict[str, List[str]] = {}
        notes_data: List[Dict[str, Any]] = []

        for fpath in files:
            rel_posix = fpath.relative_to(self.vault.vault_path).as_posix()
            try:
                raw_text = fpath.read_text(encoding="utf-8", errors="replace")
                mtime = fpath.stat().st_mtime
            except OSError:
                continue

            parsed = parse_markdown_note(raw_text, fallback_title=fpath.stem)
            stem_id = canonical_node_id(fpath.stem)
            rel_id = canonical_node_id(rel_posix[:-3] if rel_posix.lower().endswith(".md") else rel_posix)
            title_id = canonical_node_id(parsed.title)

            for tid in (stem_id, rel_id, title_id):
                if tid:
                    known_targets.add(tid)
            title_to_paths.setdefault(title_id or stem_id, []).append(rel_posix)

            notes_data.append(
                {
                    "rel_path": rel_posix,
                    "stem_id": stem_id,
                    "rel_id": rel_id,
                    "title_id": title_id,
                    "wikilinks": parsed.wikilinks,
                    "mtime": mtime,
                }
            )

        incoming_targets: Set[str] = set()
        broken_links: List[Dict[str, str]] = []
        stale_notes: List[Dict[str, Any]] = []

        for note in notes_data:
            for target in note["wikilinks"]:
                resolved = target
                if self.store is not None and hasattr(self.store, "resolve_kg_alias_sync"):
                    resolved = self.store.resolve_kg_alias_sync(target)
                if target in known_targets or resolved in known_targets:
                    incoming_targets.add(target)
                    incoming_targets.add(resolved)
                else:
                    broken_links.append(
                        {"source_path": note["rel_path"], "target_link": target}
                    )

            age_sec = max(0.0, now - float(note["mtime"]))
            if age_sec >= stale_cutoff_sec:
                stale_notes.append(
                    {
                        "rel_path": note["rel_path"],
                        "age_days": round(age_sec / 86400.0, 1),
                    }
                )

        orphan_notes: List[str] = []
        for note in notes_data:
            has_outgoing = len(note["wikilinks"]) > 0
            has_incoming = (
                note["stem_id"] in incoming_targets
                or note["rel_id"] in incoming_targets
                or note["title_id"] in incoming_targets
            )
            if not has_outgoing and not has_incoming:
                orphan_notes.append(note["rel_path"])

        duplicate_titles = {
            title: paths
            for title, paths in title_to_paths.items()
            if len(paths) > 1
        }

        return VaultAuditReport(
            total_notes=len(notes_data),
            broken_links=broken_links,
            orphan_notes=orphan_notes,
            duplicate_titles=duplicate_titles,
            stale_notes=stale_notes,
        )

    async def audit(self) -> VaultAuditReport:
        """Asynchronous wrapper for vault auditing."""
        return await asyncio.to_thread(self.audit_sync)
