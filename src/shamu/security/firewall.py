"""Execution Security Firewall: Central authorization gateway orchestrating path validation, tiered approval, process sandboxing, and tamper-evident audit logging."""

from __future__ import annotations

import time
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set
from pydantic import BaseModel

from shamu.protocols import PermissionDeniedError, ToolExecutionError
from shamu.security.approval_manager import ApprovalManager
from shamu.security.audit_ledger import AuditIntegrityError, AuditLedger
from shamu.security.path_guard import PathSecurityViolationError, WindowsPathGuard
from shamu.security.process_guard import WindowsProcessGuard
from shamu.security.tool_registry import (
    PermissionTier as RegistryPermissionTier,
    PolicyOutcome,
    ToolCapability,
    ToolRegistry,
)


class PermissionTier(str, Enum):
    """Permission tiers for policy evaluation (backwards-compatible with legacy and new schemas)."""
    TIER_1_AUTO = "TIER_1_AUTO"                    # Safe / Read-Only -> Auto executed
    TIER_2_AUDITED = "TIER_2_AUDITED"              # Low-Risk Reversible -> Executed and logged
    TIER_3_CONFIRMATION = "TIER_3_CONFIRMATION"    # High-Risk / Consequential -> User modal confirmation mandatory
    PROHIBITED = "PROHIBITED"                      # Outright forbidden actions


class PermissionDecision(BaseModel):
    """Result of legacy security policy evaluation."""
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
    "delete_file",
    "remove_directory",
    "kill_process",
    "install_package",
    "modify_system_setting",
}


class ExecutionFirewall:
    """Central Security Firewall orchestrating capability validation, path authorization, tiered human approval, process sandboxing, and HMAC audit chaining."""

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        registry: Optional[ToolRegistry] = None,
        path_guard: Optional[WindowsPathGuard] = None,
        process_guard: Optional[WindowsProcessGuard] = None,
        approval_manager: Optional[ApprovalManager] = None,
        audit_ledger: Optional[AuditLedger] = None,
        enable_two_phase_audit: bool = True,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.registry = registry or ToolRegistry.create_default()
        self.path_guard = path_guard or WindowsPathGuard(workspace_root=self.workspace_root)
        self.process_guard = process_guard or WindowsProcessGuard(workspace_root=self.workspace_root)
        self.approval_manager = approval_manager or ApprovalManager()
        self.enable_two_phase_audit = enable_two_phase_audit

        if audit_ledger is None:
            audit_dir = self.workspace_root / ".shamu" / "audit"
            cp_dir = self.workspace_root / ".shamu" / "checkpoints"
            audit_dir.mkdir(parents=True, exist_ok=True)
            cp_dir.mkdir(parents=True, exist_ok=True)
            self.audit_ledger = AuditLedger(
                log_path=audit_dir / "audit.jsonl",
                checkpoint_path=cp_dir / "checkpoints.db",
            )
        else:
            self.audit_ledger = audit_ledger

        self._custom_executors: Dict[str, Callable[[Dict[str, Any]], Any]] = {}

    def register_custom_executor(self, tool_name: str, fn: Callable[[Dict[str, Any]], Any]) -> None:
        """Register a custom execution callable for a tool."""
        self._custom_executors[tool_name] = fn

    def get_tool_definitions(self):
        """Returns authorized ToolDefinitions from the underlying registry."""
        return self.registry.get_tool_definitions()

    def _is_within_workspace(self, path_str: str) -> bool:
        """Checks if a path resides within the workspace root."""
        return self.path_guard.is_safe_path(path_str, mode="read")

    def evaluate_tool_call(self, tool_name: str, arguments: Dict[str, Any]) -> PermissionDecision:
        """Evaluates tool name and arguments against security policies (backward compatibility)."""
        # 1. Prohibited tool check
        if tool_name.startswith("__") or tool_name in ("format_disk", "reg_delete", "disable_firewall", "elevate_uac"):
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

    async def execute_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: str = "default",
        turn_id: str = "turn-0",
    ) -> Any:
        """Central execution gateway enforcing authorization, path safety, interactive approvals, sandboxing, and HMAC audit chaining."""
        # 1. Check fail-closed audit ledger state
        if self.audit_ledger.is_locked:
            raise AuditIntegrityError("Execution firewall is locked: audit ledger integrity violation detected.")

        # 2. Capability Lookup & Prohibited Check
        cap = self.registry.get(tool_name)
        if cap is None:
            self.audit_ledger.append_event(
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
                arguments=arguments,
                tier="UNKNOWN",
                decision="DENY",
                outcome="DENIED",
                error=f"Unregistered tool: {tool_name}",
            )
            raise PermissionDeniedError(f"Tool '{tool_name}' is not registered.")

        if cap.is_prohibited or cap.tier == RegistryPermissionTier.PROHIBITED:
            self.audit_ledger.append_event(
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
                arguments=arguments,
                tier=cap.tier,
                decision="DENY",
                outcome="DENIED",
                error=f"Permanently prohibited tool: {tool_name}",
            )
            raise PermissionDeniedError(f"Action '{tool_name}' is permanently prohibited by security policy.")

        # Validate arguments schema
        valid, err_msg = self.registry.validate_call(tool_name, arguments)
        if not valid:
            self.audit_ledger.append_event(
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
                arguments=arguments,
                tier=cap.tier,
                decision="DENY",
                outcome="DENIED",
                error=f"Schema validation error: {err_msg}",
            )
            raise PermissionDeniedError(f"Argument validation failed for tool '{tool_name}': {err_msg}")

        # 3. Path Security Authorization
        mode = "read" if cap.tier == RegistryPermissionTier.TIER_1_READ_ONLY else "write"
        path_keys = cap.path_arg_names or (["path"] if "path" in arguments else [])
        raw_paths = {k: str(arguments[k]) for k in path_keys if k in arguments and arguments[k] is not None}
        for k in path_keys:
            if k in arguments and arguments[k] is not None:
                try:
                    auth_path = self.path_guard.authorize_path(str(arguments[k]), mode=mode)
                    arguments[k] = str(auth_path)
                except PathSecurityViolationError as exc:
                    self.audit_ledger.append_event(
                        session_id=session_id,
                        turn_id=turn_id,
                        tool_name=tool_name,
                        arguments=arguments,
                        tier=cap.tier,
                        decision="DENY",
                        outcome="DENIED",
                        error=str(exc),
                    )
                    raise PermissionDeniedError(
                        f"Target path is outside approved workspace: {exc}"
                    ) from exc

        # 4. Tiered Approval Engine
        approval_id: Optional[str] = None
        decision = "ALLOW"
        if cap.tier in (RegistryPermissionTier.TIER_2_MUTATION, RegistryPermissionTier.TIER_3_HIGH_IMPACT):
            decision = "REQUIRE_APPROVAL"
            try:
                token = await self.approval_manager.request_approval(
                    tool_name=tool_name,
                    arguments=arguments,
                    tier=cap.tier,
                    reason=cap.description,
                    requires_double_confirmation=cap.requires_double_confirmation,
                )
                self.approval_manager.verify_and_redeem_token(token, tool_name, arguments)
                approval_id = token.request_id
            except Exception as exc:
                self.audit_ledger.append_event(
                    session_id=session_id,
                    turn_id=turn_id,
                    tool_name=tool_name,
                    arguments=arguments,
                    tier=cap.tier,
                    decision=decision,
                    outcome="DENIED",
                    error=str(exc),
                )
                raise

        # 5. Dispatch Protected Execution (Two-Phase Write-Ahead Logging: Phase 1 Intent)
        if self.enable_two_phase_audit:
            self.audit_ledger.append_event(
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
                arguments=arguments,
                tier=cap.tier,
                decision=decision,
                approval_id=approval_id,
                outcome="PENDING",
                action_type="EXECUTE_INTENT",
            )

        t0 = time.perf_counter()
        outcome = "SUCCESS"
        error_msg = None
        result: Any = None

        try:
            # Re-authorize path immediately prior to file operations (post-approval in Step 5) to eliminate TOCTOU directory junction race conditions
            for k in path_keys:
                if k in arguments and arguments[k] is not None:
                    targets_to_check = []
                    if k in raw_paths:
                        targets_to_check.append(raw_paths[k])
                    if str(arguments[k]) not in targets_to_check:
                        targets_to_check.append(str(arguments[k]))
                    for p_to_check in targets_to_check:
                        try:
                            auth_path = self.path_guard.authorize_path(str(p_to_check), mode=mode)
                            arguments[k] = str(auth_path)
                        except PathSecurityViolationError as exc:
                            raise PermissionDeniedError(
                                f"Target path is outside approved workspace: {exc}"
                            ) from exc

            if tool_name in self._custom_executors:
                res = self._custom_executors[tool_name](arguments)
                if hasattr(res, "__await__"):
                    result = await res
                else:
                    result = res
            elif tool_name == "read_file":
                p = Path(arguments["path"])
                if p.stat().st_size > 10 * 1024 * 1024:
                    raise ToolExecutionError(tool_name, "File size exceeds 10 MB limit.")
                result = p.read_text(encoding="utf-8", errors="replace")
            elif tool_name == "write_file":
                p = Path(arguments["path"])
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(arguments["content"], encoding="utf-8")
                result = f"File written successfully: {p}"
            elif tool_name == "append_file":
                p = Path(arguments["path"])
                p.parent.mkdir(parents=True, exist_ok=True)
                with open(p, "a", encoding="utf-8") as f:
                    f.write(arguments["content"])
                result = f"Appended successfully to: {p}"
            elif tool_name == "list_directory":
                target_dir = Path(arguments.get("path", "."))
                items = [f.name for f in target_dir.iterdir()][:1000]
                result = items
            elif tool_name == "get_system_metrics":
                import psutil
                result = {
                    "cpu_percent": psutil.cpu_percent(),
                    "ram_percent": psutil.virtual_memory().percent,
                }
            elif tool_name == "powershell_exec":
                cmd_str = arguments["command"]
                result = await self.process_guard.run_powershell(cmd_str)
            elif tool_name == "delete_file":
                p = Path(arguments["path"])
                if p.exists():
                    p.unlink()
                    result = f"Deleted file: {p}"
                else:
                    result = f"File not found: {p}"
            else:
                result = f"Tool '{tool_name}' executed."
        except Exception as exc:
            outcome = "FAILURE"
            error_msg = str(exc)
            raise
        finally:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            self.audit_ledger.append_event(
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
                arguments=arguments,
                tier=cap.tier,
                decision=decision,
                approval_id=approval_id,
                outcome=outcome,
                duration_ms=duration_ms,
                error=error_msg,
                action_type="EXECUTE_COMPLETE" if self.enable_two_phase_audit else "tool_execution",
            )

        return result


# Backwards compatibility alias
SecurityFirewall = ExecutionFirewall
