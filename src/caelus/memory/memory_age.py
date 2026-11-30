"""Memory freshness helpers, age formatting, and staleness caveat builders."""

from __future__ import annotations

import time
from typing import Optional

_STALENESS_THRESHOLD_DAYS = 1.0


def memory_age_days(created_at: Optional[float], now: Optional[float] = None) -> float:
    """Compute non-negative age of a memory timestamp in days."""
    if not created_at or created_at <= 0:
        return 0.0
    ref_now = time.time() if now is None else now
    return max(0.0, (ref_now - float(created_at)) / 86400.0)


def memory_age_label(created_at: Optional[float], now: Optional[float] = None) -> str:
    """Return a concise human-readable age label ('today', 'yesterday', or 'N days ago')."""
    days = memory_age_days(created_at, now=now)
    if days < 1.0:
        return "today"
    whole_days = int(days)
    if whole_days == 1:
        return "yesterday"
    return f"{whole_days} days ago"


def format_memory_staleness_caveat(created_at: Optional[float], now: Optional[float] = None) -> Optional[str]:
    """Return a <system-reminder> caveat when a memory record is older than 1 day."""
    days = memory_age_days(created_at, now=now)
    if days <= _STALENESS_THRESHOLD_DAYS:
        return None
    whole_days = int(days)
    unit = "day" if whole_days == 1 else "days"
    label = memory_age_label(created_at, now=now)
    return (
        f"<system-reminder>Memory note is from {label} (~{whole_days} {unit} old) and may no longer reflect "
        "current code, configuration, or system state; verify before asserting as current fact.</system-reminder>"
    )
