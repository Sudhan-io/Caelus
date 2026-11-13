"""Execution Security Firewall: Central authorization gateway orchestrating path validation, tiered approval, process sandboxing, and tamper-evident audit logging."""

from __future__ import annotations

import asyncio
import os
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


class ProcessProtectionError(PermissionDeniedError, ToolExecutionError):
    """Raised when an attempt is made to kill a protected system or current process."""

    def __init__(
        self,
        pid: int,
        process_name: Optional[str] = None,
        reason: Optional[str] = None,
    ):
        self.pid = pid
        self.process_name = process_name
        self.reason = reason

        details = f"Cannot terminate protected system or current process (PID: {pid}"
        if process_name:
            details += f", name: {process_name}"
        details += ")."
        if reason:
            details += f" Reason: {reason}"

        ToolExecutionError.__init__(
            self,
            "kill_process",
            details,
        )
        PermissionDeniedError.__init__(
            self,
            details,
        )


CRITICAL_SYSTEM_PROCESSES: Set[str] = {
    # System Architecture & Kernel Session Managers
    "system",
    "system idle process",
    "registry",
    "smss.exe",
    "csrss.exe",
    "wininit.exe",
    "services.exe",
    "lsass.exe",
    "winlogon.exe",
    "dwm.exe",
    # Service Host & Font Driver
    "svchost.exe",
    "fontdrvhost.exe",
    # Shell & Security Isolation
    "sihost.exe",
    "lsaiso.exe",
    "securityhealthservice.exe",
    # Memory Compression
    "memory compression",
}


def is_critical_process_name(name: Optional[str]) -> bool:
    """Checks whether a process name matches any protected critical Windows system binary."""
    if not name or not isinstance(name, str):
        return False
    clean = name.strip().lower()
    if clean in CRITICAL_SYSTEM_PROCESSES:
        return True
    if clean.endswith(".exe"):
        if clean[:-4] in CRITICAL_SYSTEM_PROCESSES:
            return True
    else:
        if f"{clean}.exe" in CRITICAL_SYSTEM_PROCESSES:
            return True
    return False


def validate_process_target(pid: int) -> None:
    """Validates that a PID does not correspond to a protected system process or the current process.

    Enforces fail-closed semantics: if process identity cannot be verified
    or access is denied, ProcessProtectionError is raised.
    """
    if pid <= 4 or pid == os.getpid():
        raise ProcessProtectionError(
            pid,
            reason="Cannot terminate core system (PID <= 4) or current process.",
        )

    import psutil

    try:
        proc = psutil.Process(pid)
    except psutil.NoSuchProcess:
        # Non-existent process is handled at execution time (returns not found)
        return
    except psutil.AccessDenied as exc:
        raise ProcessProtectionError(
            pid,
            reason=f"Access denied inspecting process identity (fail-closed): {exc}",
        ) from exc
    except Exception as exc:
        raise ProcessProtectionError(
            pid,
            reason=f"Unable to inspect process (fail-closed): {exc}",
        ) from exc

    try:
        if not proc.is_running():
            return
        name = proc.name()
    except psutil.NoSuchProcess:
        return
    except psutil.AccessDenied as exc:
        raise ProcessProtectionError(
            pid,
            reason=f"Access denied inspecting process name (fail-closed): {exc}",
        ) from exc
    except Exception as exc:
        raise ProcessProtectionError(
            pid,
            reason=f"Failed to inspect process name (fail-closed): {exc}",
        ) from exc

    if not name or not isinstance(name, str):
        raise ProcessProtectionError(
            pid,
            reason="Process identity could not be verified: empty process name (fail-closed).",
        )

    if is_critical_process_name(name):
        raise ProcessProtectionError(
            pid,
            process_name=name,
            reason=f"Process '{name}' is a protected Windows critical system process.",
        )

    try:
        exe_path = proc.exe()
        if exe_path and is_critical_process_name(Path(exe_path).name):
            raise ProcessProtectionError(
                pid,
                process_name=Path(exe_path).name,
                reason=f"Process binary '{Path(exe_path).name}' is a protected Windows critical system process.",
            )
    except psutil.NoSuchProcess:
        return
    except (psutil.AccessDenied, Exception):
        pass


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
    "search_local_history",
}

TIER_2_TOOLS: Set[str] = {
    "write_file",
    "append_file",
    "focus_application",
}

TIER_3_TOOLS: Set[str] = {
    "powershell_exec",
    "delete_file",
    "kill_process",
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
        memory_store: Optional[Any] = None,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.registry = registry or ToolRegistry.create_default()
        self.path_guard = path_guard or WindowsPathGuard(workspace_root=self.workspace_root)
        self.process_guard = process_guard or WindowsProcessGuard(workspace_root=self.workspace_root)
        self.approval_manager = approval_manager or ApprovalManager()
        self.enable_two_phase_audit = enable_two_phase_audit
        self.memory_store = memory_store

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

        # Process protection check for kill_process
        if tool_name == "kill_process" and "pid" in arguments:
            try:
                pid_val = int(arguments["pid"])
                validate_process_target(pid_val)
            except ProcessProtectionError as exc:
                return PermissionDecision(
                    allowed=False,
                    tier=PermissionTier.PROHIBITED,
                    requires_confirmation=False,
                    reason=str(exc),
                )
            except (ValueError, TypeError):
                pass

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

        # 3. Path & Process Security Authorization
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

        if tool_name == "kill_process" and "pid" in arguments:
            try:
                pid_val = int(arguments["pid"])
                await asyncio.to_thread(validate_process_target, pid_val)
            except ProcessProtectionError as exc:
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
                raise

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

            result = await self._dispatch_tool_execution(tool_name, arguments)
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

    @staticmethod
    def _focus_window(window_title: str) -> str:
        """Finds application window matching window_title (case-insensitive substring) and brings it to foreground."""
        import sys
        if sys.platform != "win32":
            return f"focus_application is only supported on Windows platforms (current: {sys.platform})."

        target_lower = window_title.lower()
        matched_hwnd = None
        matched_title = ""

        # 1. Try win32gui if available
        try:
            import win32gui
            def _enum_win32gui(hwnd, _):
                nonlocal matched_hwnd, matched_title
                if matched_hwnd is None and win32gui.IsWindowVisible(hwnd):
                    text = win32gui.GetWindowText(hwnd)
                    if text and target_lower in text.lower():
                        matched_hwnd = hwnd
                        matched_title = text
            win32gui.EnumWindows(_enum_win32gui, None)
            if matched_hwnd:
                win32gui.ShowWindow(matched_hwnd, 9)  # SW_RESTORE
                win32gui.SetForegroundWindow(matched_hwnd)
                return f"Application window '{matched_title}' focused successfully."
        except ImportError:
            pass

        # 2. Fallback to ctypes on Windows
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _enum_ctypes(hwnd, _):
                nonlocal matched_hwnd, matched_title
                if matched_hwnd is None and user32.IsWindowVisible(hwnd):
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length > 0:
                        buff = ctypes.create_unicode_buffer(length + 1)
                        user32.GetWindowTextW(hwnd, buff, length + 1)
                        if target_lower in buff.value.lower():
                            matched_hwnd = hwnd
                            matched_title = buff.value
                return True

            cb = WNDENUMPROC(_enum_ctypes)
            user32.EnumWindows(cb, 0)

            if matched_hwnd is None:
                try:
                    hdesk = user32.OpenDesktopW("Default", 0, False, 0x01FF)
                    if hdesk:
                        user32.EnumDesktopWindows(hdesk, cb, 0)
                        user32.CloseDesktop(hdesk)
                except Exception:
                    pass

            if matched_hwnd is not None:
                user32.ShowWindow(matched_hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(matched_hwnd)
                return f"Application window '{matched_title}' focused successfully."
        except Exception as exc:
            return f"Error focusing application window: {exc}"

        return f"No window found matching '{window_title}'."

    async def _dispatch_tool_execution(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        """Dispatches authorized tool execution, offloading synchronous blocking I/O to background threads."""
        if tool_name in self._custom_executors:
            res = self._custom_executors[tool_name](arguments)
            if hasattr(res, "__await__"):
                return await res
            return res

        if tool_name == "read_file":
            p = Path(arguments["path"])
            stat = await asyncio.to_thread(p.stat)
            if stat.st_size > 10 * 1024 * 1024:
                raise ToolExecutionError(tool_name, "File size exceeds 10 MB limit.")
            return await asyncio.to_thread(p.read_text, encoding="utf-8", errors="replace")

        if tool_name == "write_file":
            p = Path(arguments["path"])
            content = arguments["content"]

            def _write():
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")

            await asyncio.to_thread(_write)
            return f"File written successfully: {p}"

        if tool_name == "append_file":
            p = Path(arguments["path"])
            content = arguments["content"]

            def _append():
                p.parent.mkdir(parents=True, exist_ok=True)
                with open(p, "a", encoding="utf-8") as f:
                    f.write(content)

            await asyncio.to_thread(_append)
            return f"Appended successfully to: {p}"

        if tool_name == "list_directory":
            target_dir = Path(arguments.get("path", "."))

            def _list():
                return [f.name for f in target_dir.iterdir()][:1000]

            return await asyncio.to_thread(_list)

        if tool_name == "get_system_metrics":
            import psutil
            return {
                "cpu_percent": psutil.cpu_percent(),
                "ram_percent": psutil.virtual_memory().percent,
            }

        if tool_name == "search_local_history":
            query = arguments["query"]
            if self.memory_store is None:
                return "Local memory store is not configured or unavailable."

            if hasattr(self.memory_store, "search_lexical"):
                search_fn = self.memory_store.search_lexical
            elif hasattr(self.memory_store, "search"):
                search_fn = self.memory_store.search
            else:
                search_fn = None

            if search_fn is not None:
                res = search_fn(query)
                matches = await res if hasattr(res, "__await__") else res
                return matches
            return "Local memory store does not support search."

        if tool_name == "focus_application":
            window_title = arguments["window_title"]
            return await asyncio.to_thread(self._focus_window, window_title)

        if tool_name == "powershell_exec":
            cmd_str = arguments["command"]
            return await self.process_guard.run_powershell(cmd_str)

        if tool_name == "delete_file":
            p = Path(arguments["path"])

            def _delete():
                if p.exists():
                    p.unlink()
                    return True
                return False

            deleted = await asyncio.to_thread(_delete)
            if deleted:
                return f"Deleted file: {p}"
            return f"File not found: {p}"

        if tool_name == "kill_process":
            pid = int(arguments["pid"])
            if pid <= 4 or pid == os.getpid():
                raise ProcessProtectionError(
                    pid,
                    reason="Cannot terminate core system (PID <= 4) or current process.",
                )

            def _kill():
                import psutil
                try:
                    proc = psutil.Process(pid)
                except psutil.NoSuchProcess:
                    return f"Process {pid} not found (may have already terminated)."
                except psutil.AccessDenied as exc:
                    raise ProcessProtectionError(
                        pid,
                        reason=f"Access denied inspecting process identity (fail-closed): {exc}",
                    ) from exc
                except Exception as exc:
                    raise ProcessProtectionError(
                        pid,
                        reason=f"Unable to inspect process (fail-closed): {exc}",
                    ) from exc

                # Fail-closed process identity validation
                try:
                    if not proc.is_running():
                        return f"Process {pid} not found (may have already terminated)."
                    create_time = proc.create_time()
                    name = proc.name()
                except psutil.NoSuchProcess:
                    return f"Process {pid} not found (may have already terminated)."
                except psutil.AccessDenied as exc:
                    raise ProcessProtectionError(
                        pid,
                        reason=f"Access denied inspecting process name (fail-closed): {exc}",
                    ) from exc
                except Exception as exc:
                    raise ProcessProtectionError(
                        pid,
                        reason=f"Failed to inspect process name (fail-closed): {exc}",
                    ) from exc

                if not name or not isinstance(name, str):
                    raise ProcessProtectionError(
                        pid,
                        reason="Process identity could not be verified: empty process name (fail-closed).",
                    )

                if is_critical_process_name(name):
                    raise ProcessProtectionError(
                        pid,
                        process_name=name,
                        reason=f"Process '{name}' is a protected Windows critical system process.",
                    )

                try:
                    exe_path = proc.exe()
                    if exe_path and is_critical_process_name(Path(exe_path).name):
                        raise ProcessProtectionError(
                            pid,
                            process_name=Path(exe_path).name,
                            reason=f"Process binary '{Path(exe_path).name}' is a protected Windows critical system process.",
                        )
                except psutil.NoSuchProcess:
                    return f"Process {pid} not found (may have already terminated)."
                except (psutil.AccessDenied, Exception):
                    pass

                # Post-validation TOCTOU / PID-reuse check and termination
                try:
                    if not proc.is_running() or proc.create_time() != create_time:
                        return f"Process {pid} not found (may have already terminated)."

                    proc.terminate()
                    try:
                        proc.wait(timeout=3)
                    except psutil.TimeoutExpired:
                        if proc.is_running() and proc.create_time() == create_time:
                            proc.kill()
                            try:
                                proc.wait(timeout=3)
                            except (psutil.TimeoutExpired, psutil.NoSuchProcess):
                                pass
                    return f"Process {pid} terminated successfully."
                except psutil.NoSuchProcess:
                    return f"Process {pid} not found (may have already terminated)."
                except psutil.AccessDenied as exc:
                    raise ToolExecutionError(
                        "kill_process",
                        f"Access denied terminating process {pid}: {exc}",
                    ) from exc

            return await asyncio.to_thread(_kill)

        return f"Tool '{tool_name}' executed."


# Backwards compatibility alias
SecurityFirewall = ExecutionFirewall
