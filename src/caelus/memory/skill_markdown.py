"""Markdown-backed SKILL.md registry following the agentskills.io lazy-loading pattern."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)
_SAFE_NAME_RE = re.compile(r"[^a-zA-Z0-9_-]+")


@dataclass
class SkillMarkdownEntry:
    name: str
    description: str
    triggers: List[str] = field(default_factory=list)
    permission_tier: str = "read_only"
    body: str = ""
    path: Optional[Path] = None


def _parse_frontmatter(raw: str) -> tuple[Dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(raw or "")
    if not match:
        return {}, (raw or "").strip()
    yaml_block, body = match.group(1), match.group(2).strip()
    meta: Dict[str, Any] = {}
    current_list_key: Optional[str] = None
    for line in yaml_block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key:
            item = stripped[2:].strip().strip("'\"")
            meta.setdefault(current_list_key, []).append(item)
            continue
        current_list_key = None
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        key = key.strip()
        val = val.strip()
        if not val:
            meta[key] = []
            current_list_key = key
        elif val.startswith("[") and val.endswith("]"):
            items = [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]
            meta[key] = items
        else:
            meta[key] = val.strip("'\"")
    return meta, body


def _atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class SkillMarkdownRegistry:
    """Discovers and lazily loads SKILL.md procedures under cfg.data_dir / 'skills'."""

    def __init__(self, skills_dir: Path) -> None:
        self.skills_dir = Path(skills_dir)

    def ensure_dir(self) -> None:
        self.skills_dir.mkdir(parents=True, exist_ok=True)

    def list_skills(self) -> List[SkillMarkdownEntry]:
        if not self.skills_dir.exists():
            return []
        entries: List[SkillMarkdownEntry] = []
        for skill_file in sorted(self.skills_dir.glob("*/SKILL.md")):
            entry = self._load_file(skill_file)
            if entry is not None:
                entries.append(entry)
        return entries

    def _load_file(self, path: Path) -> Optional[SkillMarkdownEntry]:
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError:
            return None
        meta, body = _parse_frontmatter(raw)
        name = str(meta.get("name") or path.parent.name).strip()
        description = str(meta.get("description") or "").strip()
        raw_triggers = meta.get("triggers") or []
        if isinstance(raw_triggers, str):
            triggers = [t.strip() for t in raw_triggers.split(",") if t.strip()]
        else:
            triggers = [str(t).strip() for t in raw_triggers if str(t).strip()]
        permission_tier = str(meta.get("permission_tier") or "read_only").strip()
        return SkillMarkdownEntry(
            name=name,
            description=description,
            triggers=triggers,
            permission_tier=permission_tier,
            body=body,
            path=path,
        )

    def get_skill(self, name: str) -> Optional[SkillMarkdownEntry]:
        target = (name or "").strip().lower()
        for entry in self.list_skills():
            if entry.name.lower() == target:
                return entry
        return None

    def match_skills(self, query: str, limit: int = 1) -> List[SkillMarkdownEntry]:
        q = (query or "").strip().lower()
        if not q:
            return []
        scored: List[tuple[int, SkillMarkdownEntry]] = []
        for entry in self.list_skills():
            score = 0
            if entry.name.lower() in q:
                score += 5
            for trig in entry.triggers:
                t = trig.lower()
                if t and t in q:
                    score += 3
            if score > 0:
                scored.append((score, entry))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [pair[1] for pair in scored[: max(1, limit)]]

    def build_index_prompt(self, max_skills: int = 25) -> str:
        """Return compact lazy-loading index of available SKILL.md entries."""
        entries = self.list_skills()[:max_skills]
        if not entries:
            return ""
        lines = ["[Available Procedural Skills (index only; full steps load on match)]"]
        for e in entries:
            desc = e.description or "No description"
            lines.append(f"- {e.name}: {desc}")
        return "\n".join(lines)

    def build_matched_prompt(self, query: str, limit: int = 1) -> str:
        """Load full markdown body only for skills matching the active user query."""
        matched = self.match_skills(query, limit=limit)
        if not matched:
            return ""
        blocks = []
        for e in matched:
            blocks.append(
                f"### Skill: {e.name} (tier={e.permission_tier})\n"
                f"{e.body}"
            )
        return "\n\n".join(blocks)

    def save_skill(
        self,
        name: str,
        description: str,
        body: str,
        *,
        triggers: Optional[List[str]] = None,
        permission_tier: str = "read_only",
    ) -> Path:
        safe_name = _SAFE_NAME_RE.sub("-", (name or "unnamed-skill").strip().lower()).strip("-") or "skill"
        target_path = self.skills_dir / safe_name / "SKILL.md"
        trig_list = [str(t).strip() for t in (triggers or []) if str(t).strip()]
        frontmatter_lines = [
            "---",
            f"name: {safe_name}",
            f"description: {description.strip()}",
            f"permission_tier: {permission_tier.strip() or 'read_only'}",
        ]
        if trig_list:
            frontmatter_lines.append("triggers:")
            for t in trig_list:
                frontmatter_lines.append(f"  - {t}")
        else:
            frontmatter_lines.append("triggers: []")
        frontmatter_lines.append("---")
        content = "\n".join(frontmatter_lines) + "\n\n" + (body or "").strip() + "\n"
        _atomic_write(target_path, content)
        return target_path

    def export_from_procedural(self, skill: Dict[str, Any]) -> Path:
        """Export a ProceduralSkill dict into a human-readable SKILL.md file."""
        name = str(skill.get("name") or skill.get("id") or "unnamed-skill")
        # A stored objective is one trigger, even when it contains commas or line breaks.
        pattern = " ".join(str(skill.get("trigger_pattern") or "").splitlines()).strip()
        desc = str(skill.get("description") or pattern or f"Induced procedure for {name}")
        steps = skill.get("steps") or []
        if isinstance(steps, list) and steps:
            body = "\n".join(f"{idx + 1}. {s}" for idx, s in enumerate(steps))
        else:
            body = str(skill.get("instructions") or desc)
        triggers = skill.get("triggers", [pattern] if pattern else []) or []
        if isinstance(triggers, str):
            triggers = [t.strip() for t in triggers.split(",") if t.strip()]
        tier = str(skill.get("permission_tier") or "read_only")
        return self.save_skill(name, desc, body, triggers=triggers, permission_tier=tier)
