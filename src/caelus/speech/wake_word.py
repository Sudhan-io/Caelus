"""Opt-in lightweight WakeWordDetector using normalized transcript matching and cooldown."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Iterable, Optional, Tuple

_CLEAN_RE = re.compile(r"[^a-z0-9\s]+")


@dataclass(slots=True)
class WakeWordMatch:
    """Result of wake-word detection against an utterance transcript."""

    detected: bool
    wake_word: Optional[str] = None
    remainder: str = ""


class WakeWordDetector:
    """Matches configured wake phrases with debounced cooldown (zero extra dependencies)."""

    def __init__(
        self,
        wake_words: Optional[Iterable[str]] = None,
        *,
        enabled: bool = False,
        cooldown_s: float = 2.0,
    ) -> None:
        self.enabled = bool(enabled)
        self.cooldown_s = max(0.0, float(cooldown_s))
        self.wake_words: Tuple[str, ...] = tuple(
            self._normalize(w) for w in (wake_words or ("hey caelus", "caelus")) if self._normalize(w)
        )
        self._last_trigger_at: float = 0.0

    @staticmethod
    def _normalize(text: str) -> str:
        cleaned = _CLEAN_RE.sub(" ", (text or "").lower())
        return " ".join(cleaned.split())

    def detect(self, transcript: str, *, now: Optional[float] = None) -> WakeWordMatch:
        """Checks whether transcript begins with or contains an enabled wake phrase."""
        if not self.enabled:
            return WakeWordMatch(detected=False, remainder=(transcript or "").strip())

        ts = float(now if now is not None else time.monotonic())
        if self._last_trigger_at > 0.0 and (ts - self._last_trigger_at) < self.cooldown_s:
            return WakeWordMatch(detected=False, remainder="")

        norm = self._normalize(transcript)
        if not norm:
            return WakeWordMatch(detected=False, remainder="")

        for phrase in sorted(self.wake_words, key=len, reverse=True):
            if norm == phrase or norm.startswith(phrase + " "):
                self._last_trigger_at = ts
                rem = norm[len(phrase):].strip()
                return WakeWordMatch(detected=True, wake_word=phrase, remainder=rem)
            idx = norm.find(phrase)
            if idx != -1:
                self._last_trigger_at = ts
                rem = norm[idx + len(phrase):].strip()
                return WakeWordMatch(detected=True, wake_word=phrase, remainder=rem)

        return WakeWordMatch(detected=False, remainder="")
