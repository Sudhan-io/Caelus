"""Denial circuit breaker halting autonomous tool retries after repeated denials."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Dict


@dataclass(frozen=True)
class DenialStatus:
    """Current denial counters and circuit-breaker state for a session."""
    session_id: str
    consecutive_denials: int
    total_denials: int
    tripped: bool
    reason: str = ""


class DenialTracker:
    """Halts autonomous tool retries at 3 consecutive or 20 total explicit user denials per session."""

    def __init__(
        self,
        max_consecutive: int = 3,
        max_total: int = 20,
        cooldown_seconds: float = 600.0,
    ) -> None:
        self.max_consecutive = max(1, int(max_consecutive))
        self.max_total = max(1, int(max_total))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._consecutive: Dict[str, int] = {}
        self._total: Dict[str, int] = {}
        self._tripped_at: Dict[str, float] = {}
        self._lock = threading.Lock()

    def _expire_if_elapsed(self, sid: str) -> None:
        """Clears tripped state automatically once cooldown_seconds has elapsed. Caller holds _lock."""
        if self.cooldown_seconds <= 0.0:
            return
        tripped_ts = self._tripped_at.get(sid)
        if tripped_ts is not None and (time.monotonic() - tripped_ts) >= self.cooldown_seconds:
            self._consecutive.pop(sid, None)
            self._total.pop(sid, None)
            self._tripped_at.pop(sid, None)

    def record_denial(self, session_id: str, tool_name: str = "", reason: str = "") -> DenialStatus:
        """Records an explicit user-denied tool attempt and returns updated circuit-breaker status."""
        sid = session_id or "default"
        with self._lock:
            self._expire_if_elapsed(sid)
            consec = self._consecutive.get(sid, 0) + 1
            total = self._total.get(sid, 0) + 1
            self._consecutive[sid] = consec
            self._total[sid] = total
            tripped = consec >= self.max_consecutive or total >= self.max_total
            if tripped and sid not in self._tripped_at:
                self._tripped_at[sid] = time.monotonic()
            msg = ""
            if consec >= self.max_consecutive:
                msg = f"Circuit breaker tripped: {consec} consecutive denials (last: {tool_name or 'unknown'})."
            elif total >= self.max_total:
                msg = f"Circuit breaker tripped: {total} total denials in session '{sid}'."
            return DenialStatus(
                session_id=sid,
                consecutive_denials=consec,
                total_denials=total,
                tripped=tripped,
                reason=msg or reason,
            )

    def record_allow(self, session_id: str) -> None:
        """Resets consecutive denial counter on an approved/allowed execution."""
        sid = session_id or "default"
        with self._lock:
            self._consecutive[sid] = 0

    def is_tripped(self, session_id: str) -> bool:
        """Returns True if the denial circuit breaker is tripped for this session."""
        sid = session_id or "default"
        with self._lock:
            self._expire_if_elapsed(sid)
            return (
                self._consecutive.get(sid, 0) >= self.max_consecutive
                or self._total.get(sid, 0) >= self.max_total
            )

    def get_status(self, session_id: str) -> DenialStatus:
        """Returns current denial counters without modifying state."""
        sid = session_id or "default"
        with self._lock:
            self._expire_if_elapsed(sid)
            consec = self._consecutive.get(sid, 0)
            total = self._total.get(sid, 0)
            tripped = consec >= self.max_consecutive or total >= self.max_total
            return DenialStatus(
                session_id=sid,
                consecutive_denials=consec,
                total_denials=total,
                tripped=tripped,
            )

    def reset(self, session_id: str) -> None:
        """Clears denial counters for a session (e.g. after user acknowledgement)."""
        sid = session_id or "default"
        with self._lock:
            self._consecutive.pop(sid, None)
            self._total.pop(sid, None)
            self._tripped_at.pop(sid, None)
