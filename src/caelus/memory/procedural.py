"""ProceduralSkillStore: workflow induction and ExecutionFirewall-gated skill replay."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.firewall import ExecutionFirewall
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.tasks.models import TaskPlan, TaskStatus

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[a-z0-9_]+")


@dataclass(slots=True)
class ProceduralSkill:
    """Induced reusable workflow backed by SQLite `procedural_skills`."""

    id: str
    trigger_pattern: str
    steps: List[Dict[str, Any]] = field(default_factory=list)
    success_count: int = 0
    last_used_at: Optional[float] = None
    verified: bool = False
    created_at: float = field(default_factory=time.time)
    failure_count: int = 0
    last_error: str = ""
    version: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "trigger_pattern": self.trigger_pattern,
            "steps": list(self.steps),
            "success_count": self.success_count,
            "last_used_at": self.last_used_at,
            "verified": self.verified,
            "created_at": self.created_at,
            "failure_count": self.failure_count,
            "last_error": self.last_error,
            "version": self.version,
        }


class ProceduralSkillStore:
    """Persists induced multi-step skills in memory.db and replays them strictly through ExecutionFirewall."""

    def __init__(self, memory_store: SQLiteMemoryStore) -> None:
        self.memory_store = memory_store

    def save_skill(
        self,
        *,
        trigger_pattern: str,
        steps: List[Dict[str, Any]],
        verified: bool = False,
        success_count: int = 1,
        skill_id: Optional[str] = None,
        failure_count: int = 0,
        last_error: str = "",
        version: int = 1,
    ) -> ProceduralSkill:
        sid = str(skill_id or f"skill-{uuid.uuid4().hex[:10]}")
        now = time.time()
        clean_err = scrub_secrets_from_string((last_error or "").strip())[:500]
        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO procedural_skills (
                        id, trigger_pattern, steps_json, success_count, last_used_at, verified, created_at,
                        failure_count, last_error, version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        trigger_pattern = excluded.trigger_pattern,
                        steps_json = excluded.steps_json,
                        success_count = excluded.success_count,
                        last_used_at = excluded.last_used_at,
                        verified = excluded.verified,
                        failure_count = excluded.failure_count,
                        last_error = excluded.last_error,
                        version = excluded.version;
                    """,
                    (
                        sid,
                        str(trigger_pattern).strip(),
                        json.dumps(steps),
                        int(success_count),
                        now,
                        1 if verified else 0,
                        now,
                        int(failure_count),
                        clean_err,
                        max(1, int(version)),
                    ),
                )
                conn.commit()
            finally:
                cur.close()
        return self.get_skill(sid) or ProceduralSkill(
            id=sid,
            trigger_pattern=trigger_pattern,
            steps=steps,
            success_count=success_count,
            last_used_at=now,
            verified=verified,
            created_at=now,
            failure_count=int(failure_count),
            last_error=clean_err,
            version=max(1, int(version)),
        )

    def get_skill(self, skill_id: str) -> Optional[ProceduralSkill]:
        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                cur.execute("SELECT * FROM procedural_skills WHERE id = ?;", (skill_id,))
                row = cur.fetchone()
            finally:
                cur.close()
        if not row:
            return None
        return self._row_to_skill(row)

    def list_skills(self, limit: int = 50) -> List[ProceduralSkill]:
        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT * FROM procedural_skills ORDER BY success_count DESC, created_at DESC LIMIT ?;",
                    (int(limit),),
                )
                rows = cur.fetchall()
            finally:
                cur.close()
        return [self._row_to_skill(r) for r in rows]

    @staticmethod
    def _row_to_skill(row: Any) -> ProceduralSkill:
        keys = row.keys() if hasattr(row, "keys") else ()
        return ProceduralSkill(
            id=row["id"],
            trigger_pattern=row["trigger_pattern"],
            steps=json.loads(row["steps_json"] or "[]"),
            success_count=int(row["success_count"] or 0),
            last_used_at=float(row["last_used_at"]) if row["last_used_at"] is not None else None,
            verified=bool(row["verified"]),
            created_at=float(row["created_at"]),
            failure_count=int(row["failure_count"] or 0) if "failure_count" in keys else 0,
            last_error=str(row["last_error"] or "") if "last_error" in keys else "",
            version=int(row["version"] or 1) if "version" in keys else 1,
        )

    def induce_from_plan(self, plan: TaskPlan) -> Optional[ProceduralSkill]:
        """Induces a reusable procedural skill from a completed successful TaskPlan."""
        if not plan.is_successful():
            return None
        tool_steps = [
            {
                "title": s.title,
                "tool_name": s.tool_name,
                "arguments": dict(s.arguments or {}),
            }
            for s in plan.steps
            if s.status == TaskStatus.COMPLETED and s.tool_name
        ]
        if not tool_steps:
            return None

        existing = self.find_matching_skill(plan.objective, min_overlap=0.9)
        if existing is not None:
            next_version = existing.version + (1 if existing.steps != tool_steps else 0)
            return self.save_skill(
                skill_id=existing.id,
                trigger_pattern=existing.trigger_pattern,
                steps=tool_steps,
                verified=True,
                success_count=existing.success_count + 1,
                failure_count=existing.failure_count,
                last_error=existing.last_error,
                version=next_version,
            )

        return self.save_skill(
            trigger_pattern=plan.objective,
            steps=tool_steps,
            verified=True,
            success_count=1,
        )

    def find_matching_skill(
        self,
        objective: str,
        *,
        min_overlap: float = 0.5,
    ) -> Optional[ProceduralSkill]:
        """Finds the highest-scoring matching skill using normalized token overlap."""
        q_tokens = set(_WORD_RE.findall((objective or "").lower()))
        if not q_tokens:
            return None
        best_skill: Optional[ProceduralSkill] = None
        best_score = 0.0
        for skill in self.list_skills(limit=100):
            s_tokens = set(_WORD_RE.findall(skill.trigger_pattern.lower()))
            if not s_tokens:
                continue
            overlap = len(q_tokens & s_tokens) / max(1, len(q_tokens | s_tokens))
            if overlap >= min_overlap and overlap > best_score:
                best_score = overlap
                best_skill = skill
        return best_skill

    def record_failure(self, skill_id: str, error_text: str) -> Optional[ProceduralSkill]:
        """Increments failure_count and stores scrubbed last_error for a failed skill replay."""
        clean_err = scrub_secrets_from_string((error_text or "").strip())[:500]
        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    UPDATE procedural_skills
                    SET failure_count = failure_count + 1,
                        last_error = ?,
                        last_used_at = ?
                    WHERE id = ?;
                    """,
                    (clean_err, time.time(), skill_id),
                )
                conn.commit()
            finally:
                cur.close()
        return self.get_skill(skill_id)

    async def repair_skill(
        self,
        skill_id: str,
        repaired_steps: List[Dict[str, Any]],
        *,
        firewall: ExecutionFirewall,
        session_id: str = "skill-repair",
    ) -> ProceduralSkill:
        """Executes repaired steps through ExecutionFirewall and promotes version+1 only if all succeed."""
        existing = self.get_skill(skill_id)
        if existing is None:
            raise ValueError(f"Unknown procedural skill: '{skill_id}'")
        if not repaired_steps:
            raise ValueError("repaired_steps must not be empty")

        for step in repaired_steps:
            tool_name = str(step.get("tool_name") or "").strip()
            arguments = dict(step.get("arguments") or {})
            if not tool_name:
                continue
            try:
                await firewall.execute_tool(tool_name, arguments, session_id=session_id)
            except Exception as exc:
                self.record_failure(skill_id, str(exc))
                raise

        return self.save_skill(
            skill_id=existing.id,
            trigger_pattern=existing.trigger_pattern,
            steps=repaired_steps,
            verified=True,
            success_count=existing.success_count + 1,
            failure_count=existing.failure_count,
            last_error="",
            version=existing.version + 1,
        )

    def export_trajectories(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Exports secret-scrubbed procedural skill trajectories."""
        out: List[Dict[str, Any]] = []
        for s in self.list_skills(limit=limit):
            d = s.to_dict()
            d["trigger_pattern"] = scrub_secrets_from_string(str(d.get("trigger_pattern") or ""))
            d["last_error"] = scrub_secrets_from_string(str(d.get("last_error") or ""))
            out.append(d)
        return out

    async def replay_skill(
        self,
        skill_id: str,
        *,
        firewall: ExecutionFirewall,
        session_id: str = "procedural-replay",
        role_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Replays an induced skill strictly through ExecutionFirewall (fresh Tier 2/3 auth per step)."""
        skill = self.get_skill(skill_id)
        if skill is None:
            raise ValueError(f"Unknown procedural skill: '{skill_id}'")

        results: List[Dict[str, Any]] = []
        try:
            for idx, step in enumerate(skill.steps):
                tool_name = str(step.get("tool_name") or "").strip()
                arguments = dict(step.get("arguments") or {})
                if not tool_name:
                    continue
                exec_kw: Dict[str, Any] = {"session_id": session_id}
                if role_id is not None:
                    exec_kw["role_id"] = role_id
                output = await firewall.execute_tool(
                    tool_name,
                    arguments,
                    **exec_kw,
                )
                results.append({
                    "step_index": idx,
                    "title": step.get("title") or tool_name,
                    "tool_name": tool_name,
                    "output": output,
                })
        except Exception as exc:
            self.record_failure(skill_id, str(exc))
            raise

        # Update reinforcement counters only after all steps succeed
        now = time.time()
        with self.memory_store._lock:
            conn = self.memory_store._conn
            if conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = conn.cursor()
            try:
                cur.execute(
                    "UPDATE procedural_skills SET success_count = success_count + 1, last_used_at = ?, last_error = '' WHERE id = ?;",
                    (now, skill_id),
                )
                conn.commit()
            finally:
                cur.close()

        return results
