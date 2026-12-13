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

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "trigger_pattern": self.trigger_pattern,
            "steps": list(self.steps),
            "success_count": self.success_count,
            "last_used_at": self.last_used_at,
            "verified": self.verified,
            "created_at": self.created_at,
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
    ) -> ProceduralSkill:
        sid = str(skill_id or f"skill-{uuid.uuid4().hex[:10]}")
        now = time.time()
        with self.memory_store._lock:
            cur = self.memory_store._conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO procedural_skills (
                        id, trigger_pattern, steps_json, success_count, last_used_at, verified, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        trigger_pattern = excluded.trigger_pattern,
                        steps_json = excluded.steps_json,
                        success_count = excluded.success_count,
                        last_used_at = excluded.last_used_at,
                        verified = excluded.verified;
                    """,
                    (
                        sid,
                        str(trigger_pattern).strip(),
                        json.dumps(steps),
                        int(success_count),
                        now,
                        1 if verified else 0,
                        now,
                    ),
                )
                self.memory_store._conn.commit()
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
        )

    def get_skill(self, skill_id: str) -> Optional[ProceduralSkill]:
        with self.memory_store._lock:
            cur = self.memory_store._conn.cursor()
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
            cur = self.memory_store._conn.cursor()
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
        return ProceduralSkill(
            id=row["id"],
            trigger_pattern=row["trigger_pattern"],
            steps=json.loads(row["steps_json"] or "[]"),
            success_count=int(row["success_count"] or 0),
            last_used_at=float(row["last_used_at"]) if row["last_used_at"] is not None else None,
            verified=bool(row["verified"]),
            created_at=float(row["created_at"]),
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
            return self.save_skill(
                skill_id=existing.id,
                trigger_pattern=existing.trigger_pattern,
                steps=tool_steps,
                verified=True,
                success_count=existing.success_count + 1,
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

    async def replay_skill(
        self,
        skill_id: str,
        *,
        firewall: ExecutionFirewall,
        session_id: str = "procedural-replay",
    ) -> List[Dict[str, Any]]:
        """Replays an induced skill strictly through ExecutionFirewall (fresh Tier 2/3 auth per step)."""
        skill = self.get_skill(skill_id)
        if skill is None:
            raise ValueError(f"Unknown procedural skill: '{skill_id}'")

        results: List[Dict[str, Any]] = []
        for idx, step in enumerate(skill.steps):
            tool_name = str(step.get("tool_name") or "").strip()
            arguments = dict(step.get("arguments") or {})
            if not tool_name:
                continue
            output = await firewall.execute_tool(
                tool_name,
                arguments,
                session_id=session_id,
            )
            results.append({
                "step_index": idx,
                "title": step.get("title") or tool_name,
                "tool_name": tool_name,
                "output": output,
            })

        # Update reinforcement counters only after all steps succeed
        now = time.time()
        with self.memory_store._lock:
            cur = self.memory_store._conn.cursor()
            try:
                cur.execute(
                    "UPDATE procedural_skills SET success_count = success_count + 1, last_used_at = ? WHERE id = ?;",
                    (now, skill_id),
                )
                self.memory_store._conn.commit()
            finally:
                cur.close()

        return results
