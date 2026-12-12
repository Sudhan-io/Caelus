"""Explicit rule-precedence evaluator & shadowed security rule detector."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence


# Higher value = higher precedence
RULE_PRECEDENCE: Dict[str, int] = {
    "prohibited": 40,
    "dangerous_pattern": 40,
    "path_guard": 40,
    "deny": 30,
    "ask": 20,
    "allow": 10,
}


@dataclass(frozen=True)
class RuleEntry:
    """A security rule targeting a tool or pattern."""
    rule_id: str
    tool_pattern: str
    action: str  # "prohibited" | "dangerous_pattern" | "path_guard" | "deny" | "ask" | "allow"
    source: str = "policy"


@dataclass(frozen=True)
class ShadowedRule:
    """Represents a lower-precedence rule overridden by a higher-precedence rule."""
    rule: RuleEntry
    shadowed_by: RuleEntry
    reason: str

    def to_dict(self) -> Dict[str, str]:
        return {
            "rule_id": self.rule.rule_id,
            "tool_pattern": self.rule.tool_pattern,
            "action": self.rule.action,
            "shadowed_by_id": self.shadowed_by.rule_id,
            "shadowed_by_action": self.shadowed_by.action,
            "reason": self.reason,
        }


def detect_shadowed_rules(rules: Sequence[RuleEntry]) -> List[ShadowedRule]:
    """Detects rules shadowed by higher-precedence or earlier equal-precedence rules."""
    grouped: Dict[str, List[RuleEntry]] = {}
    for rule in rules:
        key = rule.tool_pattern.strip().lower()
        grouped.setdefault(key, []).append(rule)

    findings: List[ShadowedRule] = []
    for _pattern, entries in grouped.items():
        if len(entries) < 2:
            continue
        ordered = sorted(
            entries,
            key=lambda r: RULE_PRECEDENCE.get(r.action.lower(), 0),
            reverse=True,
        )
        winner = ordered[0]
        winner_prec = RULE_PRECEDENCE.get(winner.action.lower(), 0)
        for loser in ordered[1:]:
            loser_prec = RULE_PRECEDENCE.get(loser.action.lower(), 0)
            if winner_prec > loser_prec:
                reason = (
                    f"Rule '{loser.rule_id}' ({loser.action}) is shadowed by "
                    f"higher-precedence rule '{winner.rule_id}' ({winner.action})."
                )
            else:
                reason = (
                    f"Rule '{loser.rule_id}' ({loser.action}) is duplicated/shadowed by "
                    f"'{winner.rule_id}' ({winner.action})."
                )
            findings.append(ShadowedRule(rule=loser, shadowed_by=winner, reason=reason))
    return findings
