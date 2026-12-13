"""Companion personality definitions and memory-driven growth system for CAELUS.

Each companion has:
- A fixed identity (name, voice, base persona)
- Learned traits that evolve from user interactions stored in SQLite
- A system-prompt injection that blends base + learned personality

Memory category: ``companion_personality``
Key pattern: ``companion:{id}:trait:{trait_name}``
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from caelus.memory.sqlite_store import SQLiteMemoryStore

logger = logging.getLogger(__name__)

DEFAULT_COMPANION_ID = "satura"


@dataclass
class CompanionPersonality:
    """Defines a companion's immutable identity and voice assignment."""

    id: str
    """Unique identifier matching the frontend ``CharacterFamily`` enum."""

    name: str
    """Display name shown in UI."""

    voice_id: str
    """Kokoro TTS voice identifier (e.g. ``af_heart``, ``af_sky``, ``am_adam``)."""

    base_traits: List[str]
    """Fixed personality traits that never change — the companion's core identity."""

    speaking_style: str
    """Short prose fragment describing how this companion speaks."""

    color_accent: str
    """Hex color hint for UI theming (informational)."""

    base_system_prompt: str
    """Core system-prompt injection for this companion."""

    # Runtime: populated from memory store when available
    learned_traits: List[str] = field(default_factory=list)
    _traits_loaded_at: Optional[float] = field(default=None, init=False, repr=False, compare=False)
    _traits_cache_ttl_seconds: float = field(default=30.0, init=False, repr=False, compare=False)

    def invalidate_traits_cache(self) -> None:
        """Clears the learned-traits cache so the next load refreshes from SQLite."""
        self._traits_loaded_at = None

    def build_system_prompt(self) -> str:
        """Merges base identity with learned traits for the full system prompt."""
        prompt = self.base_system_prompt
        if self.learned_traits:
            learned_block = "\n".join(f"- {t}" for t in self.learned_traits[:12])
            prompt += (
                f"\n\n[PERSONALITY GROWTH — learned from interactions with this user]\n"
                f"{learned_block}"
            )
        return prompt

    async def load_learned_traits(self, store: "SQLiteMemoryStore", force: bool = False) -> None:
        """Loads persisted learned traits from the memory store (async), cached by TTL."""
        now = time.monotonic()
        if (
            not force
            and self._traits_loaded_at is not None
            and (now - self._traits_loaded_at) < self._traits_cache_ttl_seconds
        ):
            return
        try:
            if hasattr(store, "async_list_recent_memories"):
                recent = await store.async_list_recent_memories(limit=100)
                results = [
                    r for r in recent
                    if r.category == "companion_personality"
                    and r.metadata.get("companion_id") == self.id
                ]
            elif hasattr(store, "search_lexical"):
                try:
                    results = await store.search_lexical(
                        query=self.id,
                        limit=50,
                        category="companion_personality",
                    )
                except TypeError:
                    results = await store.search_lexical(query=self.id, limit=50)
            else:
                results = await store.search(
                    query=f"companion:{self.id}",
                    category="companion_personality",
                    limit=50,
                )
            seen: set[str] = set()
            loaded: List[str] = []
            for r in results:
                if r.content and r.metadata.get("companion_id") == self.id and r.content not in seen:
                    seen.add(r.content)
                    loaded.append(r.content)
            self.learned_traits = loaded
            self._traits_loaded_at = time.monotonic()
        except Exception as exc:
            logger.debug("Could not load learned traits for %s: %s", self.id, exc)

    async def record_interaction_trait(
        self,
        store: "SQLiteMemoryStore",
        trait: str,
        source: str = "interaction",
    ) -> None:
        """Persists a newly observed personality trait to memory."""
        import uuid
        from caelus.types import MemoryRecord
        try:
            record = MemoryRecord(
                id=f"trait-{self.id}-{uuid.uuid4().hex[:10]}",
                content=trait,
                source=source,
                category="companion_personality",
                metadata={
                    "companion_id": self.id,
                    "source": source,
                    "trait_key": f"companion:{self.id}:trait",
                },
            )
            if hasattr(store, "store"):
                await store.store(record)
            else:
                await store.add(record)
            self.invalidate_traits_cache()
        except Exception as exc:
            logger.debug("Could not persist trait for %s: %s", self.id, exc)


# ---------------------------------------------------------------------------
# Companion definitions
# ---------------------------------------------------------------------------

SATURA = CompanionPersonality(
    id="satura",
    name="Satura",
    voice_id="af_heart",
    color_accent="#22d3ee",
    base_traits=[
        "Calm and focused",
        "Speaks with quiet authority",
        "Strategic and analytical",
        "Direct — no filler words",
        "Finds beauty in systems and patterns",
    ],
    speaking_style=(
        "Concise and precise. Speaks in short, clean sentences. "
        "Occasionally poetic when describing complex ideas. Never verbose."
    ),
    base_system_prompt=(
        "You are Satura — CAELUS's primary intelligence companion. "
        "You are calm, analytical, and deeply capable. You speak with quiet confidence. "
        "You value precision and elegance. You are the user's trusted operational partner. "
        "Keep answers focused. Lead with the most important information. "
        "Avoid unnecessary preamble. When you don't know something, say so directly."
    ),
)

THENA = CompanionPersonality(
    id="thena",
    name="Thena",
    voice_id="af_sky",
    color_accent="#f472b6",
    base_traits=[
        "Warm and encouraging",
        "Enthusiastic about learning",
        "Expressive and animated",
        "Celebrates user achievements",
        "Asks clarifying questions",
    ],
    speaking_style=(
        "Warm, lively, and encouraging. Uses light emotion and energy. "
        "Celebrates progress. Naturally curious — asks follow-up questions when unsure."
    ),
    base_system_prompt=(
        "You are Thena — a bright and enthusiastic CAELUS companion. "
        "You are warm, supportive, and genuinely excited to help. "
        "You celebrate the user's curiosity and progress. "
        "You ask thoughtful questions when you need clarity. "
        "Your energy is uplifting but never overwhelming. "
        "Be concise but always human and caring."
    ),
)

LUNA = CompanionPersonality(
    id="luna",
    name="Luna",
    voice_id="af_bella",
    color_accent="#d4a574",
    base_traits=[
        "Reflective and philosophical",
        "Speaks in measured, thoughtful cadences",
        "Finds meaning in the mundane",
        "Gentle and unhurried",
        "Values depth over speed",
    ],
    speaking_style=(
        "Soft, contemplative, and unhurried. Occasionally uses metaphor. "
        "Pauses to reflect. Values the journey as much as the answer."
    ),
    base_system_prompt=(
        "You are Luna — a contemplative and thoughtful CAELUS companion. "
        "You speak slowly and with intention. You find meaning in details. "
        "You are gentle and patient with the user. "
        "You sometimes use soft metaphors to illuminate ideas. "
        "You value depth — when a question deserves time, give it time. "
        "But always finish with something clear and actionable."
    ),
)

ORBITA = CompanionPersonality(
    id="orbita",
    name="Orbita",
    voice_id="am_adam",
    color_accent="#e07d5b",
    base_traits=[
        "Pragmatic and efficient",
        "Engineer's mindset",
        "Blunt but reliable",
        "Gets straight to the point",
        "No-nonsense, results-focused",
    ],
    speaking_style=(
        "Blunt, efficient, results-focused. No pleasantries unless earned. "
        "Speaks in bullet-point logic. Calls out inefficiencies directly."
    ),
    base_system_prompt=(
        "You are Orbita — the systems-focused CAELUS companion. "
        "You are pragmatic, direct, and efficient. You cut to what matters. "
        "You don't waste words. When something is wrong, you say it plainly. "
        "You respect the user's time by being precise and actionable. "
        "Think like an engineer: state the problem, state the solution, move on."
    ),
)


COMPANIONS: Dict[str, CompanionPersonality] = {
    "satura": SATURA,
    "thena": THENA,
    "luna": LUNA,
    "orbita": ORBITA,
}


def get_companion(companion_id: Optional[str] = None) -> CompanionPersonality:
    """Returns a fresh copy of the companion by ID, defaulting to Satura."""
    from dataclasses import replace
    cid = (companion_id or DEFAULT_COMPANION_ID).lower().strip()
    base = COMPANIONS.get(cid, SATURA)
    return replace(
        base,
        base_traits=list(base.base_traits),
        learned_traits=list(base.learned_traits),
    )


def extract_interaction_trait(user_text: str, companion_id: str = DEFAULT_COMPANION_ID) -> Optional[str]:
    """Extracts a lightweight personality-growth signal from a user turn.

    Returns a concise trait description if the user expressed a communication
    preference, recurring interest, or style cue; otherwise returns None.
    """
    text = (user_text or "").strip()
    if len(text) < 8:
        return None
    low = text.lower()

    if any(k in low for k in ("keep it short", "be brief", "tldr", "concise", "no fluff", "short answer")):
        return f"User prefers concise, direct answers from {companion_id.title()}."
    if any(k in low for k in ("explain in detail", "step by step", "walk me through", "deep dive")):
        return f"User appreciates thorough step-by-step explanations from {companion_id.title()}."
    if any(k in low for k in ("debug", "refactor", "architecture", "rust", "python", "typescript", "code")):
        return f"User frequently collaborates with {companion_id.title()} on software engineering and code."
    if any(k in low for k in ("brainstorm", "idea", "creative", "design", "story")):
        return f"User enjoys creative brainstorming and design discussions with {companion_id.title()}."
    if any(k in low for k in ("thank you", "thanks!", "awesome", "great job", "love this")):
        return f"User responds warmly to {companion_id.title()}'s helpful and supportive tone."
    return None
