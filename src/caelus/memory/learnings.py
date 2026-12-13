"""Reflexion learnings ledger backed by SQLite memory.db and secret-scrubbed .learnings/ markdown."""

from __future__ import annotations

import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.log_scrubber import scrub_secrets_from_string

logger = logging.getLogger(__name__)

VALID_LEARNING_KINDS = ("error", "correction", "feature_gap")


@dataclass(slots=True)
class LearningEntry:
    """Structured Reflexion entry capturing failures, corrections, and capability gaps."""

    id: str
    kind: str
    summary: str
    source_tool: str = ""
    error_text: str = ""
    resolution: str = ""
    skill_id: str = ""
    promoted_to_skill: bool = False
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "summary": self.summary,
            "source_tool": self.source_tool,
            "error_text": self.error_text,
            "resolution": self.resolution,
            "skill_id": self.skill_id,
            "promoted_to_skill": self.promoted_to_skill,
            "created_at": self.created_at,
        }


class LearningsLedger:
    """Persists Reflexion learnings in SQLite `learnings` and mirrors scrubbed logs to data_dir/.learnings."""

    def __init__(
        self,
        memory_store: SQLiteMemoryStore,
        data_dir: Optional[Path] = None,
    ) -> None:
        self.memory_store = memory_store
        self.learnings_dir: Optional[Path] = (Path(data_dir) / ".learnings") if data_dir is not None else None
        self._md_lock = threading.Lock()

    def record_learning(
        self,
        *,
        kind: str,
        summary: str,
        source_tool: str = "",
        error_text: str = "",
        resolution: str = "",
        skill_id: str = "",
        promoted_to_skill: bool = False,
    ) -> LearningEntry:
        norm_kind = kind if kind in VALID_LEARNING_KINDS else "error"
        lid = f"learn-{uuid.uuid4().hex[:10]}"
        now = time.time()
        clean_summary = scrub_secrets_from_string((summary or "").strip())[:500]
        clean_tool = scrub_secrets_from_string((source_tool or "").strip())[:120]
        clean_error = scrub_secrets_from_string((error_text or "").strip())[:1000]
        clean_res = scrub_secrets_from_string((resolution or "").strip())[:1000]
        clean_skill = str(skill_id or "").strip()

        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO learnings (
                        id, kind, summary, source_tool, error_text, resolution, skill_id, promoted_to_skill, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        lid,
                        norm_kind,
                        clean_summary,
                        clean_tool,
                        clean_error,
                        clean_res,
                        clean_skill,
                        1 if promoted_to_skill else 0,
                        now,
                    ),
                )
                conn.commit()
            finally:
                cur.close()

        entry = LearningEntry(
            id=lid,
            kind=norm_kind,
            summary=clean_summary,
            source_tool=clean_tool,
            error_text=clean_error,
            resolution=clean_res,
            skill_id=clean_skill,
            promoted_to_skill=bool(promoted_to_skill),
            created_at=now,
        )
        self._append_markdown(entry)
        return entry

    def _append_markdown(self, entry: LearningEntry) -> None:
        if self.learnings_dir is None:
            return
        try:
            with self._md_lock:
                self.learnings_dir.mkdir(parents=True, exist_ok=True)
                filename = "ERRORS.md" if entry.kind == "error" else "LEARNINGS.md"
                target = self.learnings_dir / filename
                block = (
                    f"\n## [{entry.kind.upper()}] {entry.id}\n"
                    f"- **Summary:** {entry.summary}\n"
                    + (f"- **Tool:** `{entry.source_tool}`\n" if entry.source_tool else "")
                    + (f"- **Error:** {entry.error_text}\n" if entry.error_text else "")
                    + (f"- **Resolution:** {entry.resolution}\n" if entry.resolution else "")
                )
                with target.open("a", encoding="utf-8", newline="\n") as handle:
                    handle.write(block)
        except Exception as exc:
            logger.debug("Failed to mirror learning to markdown: %s", exc)

    def list_learnings(self, kind: Optional[str] = None, limit: int = 50) -> List[LearningEntry]:
        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                if kind:
                    cur.execute(
                        "SELECT * FROM learnings WHERE kind = ? ORDER BY created_at DESC LIMIT ?;",
                        (kind, int(limit)),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM learnings ORDER BY created_at DESC LIMIT ?;",
                        (int(limit),),
                    )
                rows = cur.fetchall()
            finally:
                cur.close()
        return [
            LearningEntry(
                id=r["id"],
                kind=r["kind"],
                summary=r["summary"],
                source_tool=r["source_tool"] or "",
                error_text=r["error_text"] or "",
                resolution=r["resolution"] or "",
                skill_id=r["skill_id"] or "",
                promoted_to_skill=bool(r["promoted_to_skill"]),
                created_at=float(r["created_at"]),
            )
            for r in rows
        ]

    def mark_promoted(self, learning_id: str, skill_id: str) -> None:
        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                cur.execute(
                    "UPDATE learnings SET promoted_to_skill = 1, skill_id = ? WHERE id = ?;",
                    (skill_id, learning_id),
                )
                conn.commit()
            finally:
                cur.close()

    def export_trajectories(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Exports secret-scrubbed Reflexion learning trajectories."""
        return [e.to_dict() for e in self.list_learnings(limit=limit)]
