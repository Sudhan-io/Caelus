"""Bounded, inspectable core memory scratchpad (USER.md & MEMORY.md)."""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from typing import Dict

from caelus.memory.hybrid import sanitize_memory_content

logger = logging.getLogger(__name__)


def _sanitize_content(text: str) -> str:
    """Prevent delimiter breakout using canonical hybrid envelope sanitizer."""
    return sanitize_memory_content(text or "")


def _atomic_write_text(path: Path, content: str) -> None:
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


class CoreScratchpad:
    """Manages bounded USER.md and MEMORY.md files under cfg.data_dir / 'core_memory'."""

    USER_FILENAME = "USER.md"
    MEMORY_FILENAME = "MEMORY.md"

    def __init__(
        self,
        data_dir: Path,
        user_max_chars: int = 2000,
        memory_max_chars: int = 3000,
    ) -> None:
        self.root_dir = Path(data_dir) / "core_memory"
        self.user_max_chars = max(100, int(user_max_chars))
        self.memory_max_chars = max(100, int(memory_max_chars))
        self.user_path = self.root_dir / self.USER_FILENAME
        self.memory_path = self.root_dir / self.MEMORY_FILENAME

    def ensure_dir(self) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def read_user(self) -> str:
        if not self.user_path.exists():
            return ""
        return self.user_path.read_text(encoding="utf-8")

    def read_memory(self) -> str:
        if not self.memory_path.exists():
            return ""
        return self.memory_path.read_text(encoding="utf-8")

    def write_user(self, content: str, *, truncate: bool = False) -> str:
        cleaned = _sanitize_content((content or "").strip())
        if len(cleaned) > self.user_max_chars:
            if not truncate:
                raise ValueError(
                    f"USER.md exceeds max length ({len(cleaned)} > {self.user_max_chars} chars)"
                )
            cleaned = cleaned[: self.user_max_chars]
        _atomic_write_text(self.user_path, cleaned)
        return cleaned

    def write_memory(self, content: str, *, truncate: bool = False) -> str:
        cleaned = _sanitize_content((content or "").strip())
        if len(cleaned) > self.memory_max_chars:
            if not truncate:
                raise ValueError(
                    f"MEMORY.md exceeds max length ({len(cleaned)} > {self.memory_max_chars} chars)"
                )
            cleaned = cleaned[: self.memory_max_chars]
        _atomic_write_text(self.memory_path, cleaned)
        return cleaned

    def append_memory(self, entry: str) -> str:
        """Append a fact line to MEMORY.md, returning an explicit cap error instead of dropping lines."""
        clean_entry = _sanitize_content((entry or "").strip())
        if not clean_entry:
            return self.read_memory()
        existing = self.read_memory()
        lines = [ln for ln in existing.splitlines() if ln.strip()] if existing else []
        if clean_entry in lines:
            return "\n".join(lines)
        lines.append(clean_entry)
        combined = "\n".join(lines)
        if len(combined) > self.memory_max_chars:
            msg = (
                f"ERROR: MEMORY.md cap reached ({len(combined)} > {self.memory_max_chars} chars); "
                "entry not appended."
            )
            logger.warning(msg)
            return msg
        _atomic_write_text(self.memory_path, combined)
        return combined

    def build_system_envelope(self) -> str:
        """Format non-empty scratchpad contents inside a private DLP envelope."""
        user_text = _sanitize_content(self.read_user().strip())
        mem_text = _sanitize_content(self.read_memory().strip())
        if not user_text and not mem_text:
            return ""
        sections = []
        if user_text:
            sections.append(f"### USER.md\n{user_text}")
        if mem_text:
            sections.append(f"### MEMORY.md\n{mem_text}")
        body = "\n\n".join(sections)
        return (
            '<retrieved_context egress="private" source="core_scratchpad">\n'
            f"{body}\n"
            "</retrieved_context>"
        )

    def stats(self) -> Dict[str, int]:
        user_len = len(self.read_user())
        mem_len = len(self.read_memory())
        return {
            "user_chars": user_len,
            "user_max_chars": self.user_max_chars,
            "memory_chars": mem_len,
            "memory_max_chars": self.memory_max_chars,
        }
