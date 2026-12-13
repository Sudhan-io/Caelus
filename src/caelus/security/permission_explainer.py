"""Deterministic-first permission explanation generator (<1ms, non-downgradeable)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict

from caelus.security.audit_ledger import sanitize_audit_arguments
from caelus.types import PermissionTier


@dataclass(frozen=True)
class PermissionExplanation:
    """Structured explanation for interactive approval prompts."""
    risk_level: str  # "low" | "medium" | "high" | "critical"
    risk: str
    explanation: str


_TIER_RISK_MAP = {
    PermissionTier.TIER_1_READ_ONLY: ("low", "Read-only local inspection"),
    PermissionTier.TIER_1_AUTO: ("low", "Read-only local inspection"),
    PermissionTier.TIER_2_MUTATION: ("medium", "Reversible workspace file or note mutation"),
    PermissionTier.TIER_2_AUDITED: ("medium", "Reversible workspace mutation"),
    PermissionTier.TIER_3_HIGH_IMPACT: ("high", "System command, process control, or out-of-workspace effect"),
    PermissionTier.TIER_3_CONFIRMATION: ("high", "High-impact action requiring explicit confirmation"),
    PermissionTier.PROHIBITED: ("critical", "Permanently prohibited action"),
}


def explain_permission_sync(
    tool_name: str,
    arguments: Dict[str, Any],
    tier: PermissionTier,
    reason: str = "",
) -> PermissionExplanation:
    """Computes deterministic risk_level and explanation in <1ms using redacted args."""
    risk_level, risk_summary = _TIER_RISK_MAP.get(tier, ("high", "Privileged operation"))
    safe_args = sanitize_audit_arguments(arguments or {}, tool_name=tool_name)

    target_hint = ""
    for key in ("url", "path", "file_path", "target", "relative_path", "command", "pid", "app_name", "mark_id", "keys", "x"):
        if key in safe_args and safe_args[key] is not None:
            val = str(safe_args[key])
            if len(val) > 120:
                val = val[:117] + "..."
            target_hint = f" ({key}={val})"
            break

    base_reason = reason.strip() if reason else risk_summary
    explanation = f"Tool '{tool_name}'{target_hint}: {base_reason}"
    return PermissionExplanation(
        risk_level=risk_level,
        risk=risk_summary,
        explanation=explanation,
    )
