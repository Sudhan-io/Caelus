"""3-Tier Security Firewall for automated tool validation and permission gating."""

from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional, Set
from pydantic import BaseModel, Field


class PermissionTier(str, Enum):
    TIER_1_AUTO = "TIER_1_AUTO"                    # Safe / Read-Only -> Auto executed
    TIER_2_AUDITED = "TIER_2_AUDITED"              # Low-Risk Reversible -> Executed and logged
    TIER_3_CONFIRMATION = "TIER_3_CONFIRMATION"    # High-Risk / Consequential -> User modal confirmation mandatory
    PROHIBITED = "PROHIBITED"                      # Outright forbidden actions


class PermissionDecision(BaseModel):
    """Result of security policy evaluation."""
    allowed: bool
    tier: PermissionTier
    requires_confirmation: bool
    reason: str


TIER_1_TOOLS: Set[str] = {
    "read_file",
    "list_directory",
    "get_system_metrics",
    "web_search",
    "search_local_history",
}

TIER_2_TOOLS: Set[str] = {
    "write_file",
    "append_file",
    "focus_application",
    "open_url",
    "append_profile_note",
}

TIER_3_TOOLS: Set[str] = {
    "powershell_exec",
    "cmd_exec",
    "delete_file",
    "remove_directory",
    "kill_process",
    "install_package",
    "modify_system_setting",
}


class SecurityFirewall:
    """Evaluates proposed agent tool invocations against static least-privilege security tiers."""

    def __init__(self, workspace_root: Optional[Path] = None):
        self.workspace_root = (workspace_root or Path.cwd()).resolve()

    def _is_within_workspace(self, path_str: str) -> bool:
        """Verifies if path resolves inside approved workspace root."""
        try:
            target = Path(path_str).resolve()
            return self.workspace_root in target.parents or target == self.workspace_root
        except Exception:
            return False

    def evaluate_tool_call(self, tool_name: str, arguments: Dict[str, Any]) -> PermissionDecision:
        """Evaluates tool name and arguments against security policies."""
        # 1. Prohibited tool check
        if tool_name.startswith("__") or tool_name in ("format_disk", "reg_delete"):
            return PermissionDecision(
                allowed=False,
                tier=PermissionTier.PROHIBITED,
                requires_confirmation=False,
                reason=f"Action '{tool_name}' is permanently prohibited by security policy.",
            )

        # 2. Check path containment for filesystem tools
        if "path" in arguments:
            path_val = str(arguments["path"])
            if not self._is_within_workspace(path_val):
                return PermissionDecision(
                    allowed=True,
                    tier=PermissionTier.TIER_3_CONFIRMATION,
                    requires_confirmation=True,
                    reason=f"Target path '{path_val}' is outside approved workspace ({self.workspace_root}).",
                )

        # 3. Static tier evaluation
        if tool_name in TIER_1_TOOLS:
            return PermissionDecision(
                allowed=True,
                tier=PermissionTier.TIER_1_AUTO,
                requires_confirmation=False,
                reason="Safe read-only operation.",
            )

        if tool_name in TIER_2_TOOLS:
            return PermissionDecision(
                allowed=True,
                tier=PermissionTier.TIER_2_AUDITED,
                requires_confirmation=False,
                reason="Low-risk reversible workspace operation.",
            )

        # 4. High-risk or unknown tools default to Tier 3
        return PermissionDecision(
            allowed=True,
            tier=PermissionTier.TIER_3_CONFIRMATION,
            requires_confirmation=True,
            reason=f"Action '{tool_name}' carries high-risk or external system impact.",
        )

