"""Execution Security Firewall: Central authorization gateway orchestrating path validation, tiered approval, process sandboxing, and tamper-evident audit logging."""

from __future__ import annotations

import asyncio
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Optional, Set, Tuple
from pydantic import BaseModel, Field

from caelus.protocols import PermissionDeniedError, ToolExecutionError
from caelus.types import PermissionTier, PolicyOutcome
from caelus.security.approval_manager import ApprovalDeniedError, ApprovalManager
from caelus.security.audit_ledger import AuditIntegrityError, AuditLedger
from caelus.security.dangerous_patterns import check_dangerous_command
from caelus.security.denial_tracker import DenialTracker
from caelus.security.path_guard import PathSecurityViolationError, WindowsPathGuard
from caelus.security.permission_explainer import explain_permission_sync
from caelus.security.process_guard import WindowsProcessGuard
from caelus.security.shadow_detector import RuleEntry, detect_shadowed_rules
from caelus.security.tool_registry import (
    ToolCapability,
    ToolRegistry,
)

RegistryPermissionTier = PermissionTier

_UIA_INPUT_TOOLS: FrozenSet[str] = frozenset({
    "uia_click_element",
    "uia_click_mark",
    "uia_type_field",
    "uia_scroll",
    "uia_drag",
    "uia_hotkey",
})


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
    "explorer.exe",
    "explorer",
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
    """Validates that a PID does not correspond to a protected system process,
    the current process, or the parent terminal process.

    Enforces fail-closed semantics: if process identity cannot be verified
    or access is denied, ProcessProtectionError is raised.
    """
    if pid <= 4 or pid == os.getpid() or (hasattr(os, "getppid") and pid == os.getppid()):
        raise ProcessProtectionError(
            pid,
            reason="Cannot terminate core system (PID <= 4), current process, or parent terminal.",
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


class PermissionDecision(BaseModel):
    """Result of legacy security policy evaluation."""
    allowed: bool
    tier: PermissionTier
    requires_confirmation: bool
    reason: str


class AuthorizedToolCall(BaseModel):
    """Specification of an authorized tool call ready for execution dispatch."""
    tool_name: str
    arguments: Dict[str, Any]
    capability: ToolCapability
    tier: PermissionTier
    decision: str = "ALLOW"
    approval_id: Optional[str] = None
    raw_paths: Dict[str, str] = Field(default_factory=dict)


TIER_1_TOOLS: Set[str] = {
    "read_file",
    "list_directory",
    "get_system_metrics",
    "search_local_history",
    "search_obsidian_vault",
    "query_knowledge_graph",
    "grep_search",
    "glob_files",
    "tool_search",
    "call_deferred_tool",
    "request_tools",
    "uia_inspect_window",
    "screen_som_annotate",
    "find_symbols",
    "get_file_outline",
    "browser_inspect",
    "browser_extract",
    "browser_close",
    "ocr_screen_region",
    "web_search",
    "run_swarm",
}

TIER_2_TOOLS: Set[str] = {
    "write_file",
    "append_file",
    "edit_file",
    "focus_application",
    "open_application",
    "write_obsidian_note",
    "screen_capture",
    "http_fetch",
    "clipboard_read",
    "clipboard_write",
    "apply_multi_file_patch",
    "browser_navigate",
    "browser_click",
    "browser_type",
}

TIER_3_TOOLS: Set[str] = {
    "powershell_exec",
    "delete_file",
    "kill_process",
    "uia_click_element",
    "uia_type_field",
    "uia_scroll",
    "uia_drag",
    "uia_hotkey",
    "uia_click_mark",
    "run_build_tests",
}


_BASE_ADDITIVE_TOOLS: FrozenSet[str] = frozenset({
    "read_file",
    "write_file",
    "list_directory",
    "glob_files",
    "request_tools",
})

_RESEARCH_BASE_TOOLS: FrozenSet[str] = frozenset({
    "read_file",
    "write_file",
    "request_tools",
})

_RESEARCH_SPECIFIC_TOOLS: FrozenSet[str] = frozenset({
    "search_obsidian_vault", "query_knowledge_graph", "search_local_history",
    "web_search", "http_fetch", "browser_navigate", "browser_inspect", "browser_extract",
    "write_obsidian_note", "run_swarm", "tool_search", "call_deferred_tool",
})

_INTENT_TOOL_SETS: Dict[str, FrozenSet[str]] = {
    "chat": frozenset({"web_search"}),
    "swarm": frozenset({
        "run_swarm", "list_directory", "read_file", "write_file",
        "grep_search", "glob_files", "web_search", "request_tools",
    }),
    "coding": _BASE_ADDITIVE_TOOLS | frozenset({
        "edit_file", "grep_search", "find_symbols", "get_file_outline",
        "run_build_tests", "powershell_exec", "web_search", "tool_search", "call_deferred_tool",
    }),
    "desktop": _BASE_ADDITIVE_TOOLS | frozenset({
        "uia_inspect_window", "screen_som_annotate", "uia_click_mark",
        "uia_click_element", "uia_type_field", "uia_scroll", "uia_hotkey",
        "clipboard_read", "clipboard_write", "focus_application", "open_application",
        "tool_search", "call_deferred_tool",
    }),
    "research": _RESEARCH_BASE_TOOLS | _RESEARCH_SPECIFIC_TOOLS,
    "research_files": _BASE_ADDITIVE_TOOLS | _RESEARCH_SPECIFIC_TOOLS,
    "default": _BASE_ADDITIVE_TOOLS | frozenset({
        "edit_file", "grep_search", "search_obsidian_vault", "query_knowledge_graph",
        "search_local_history", "powershell_exec", "run_build_tests",
        "web_search", "http_fetch", "tool_search", "call_deferred_tool",
    }),
}


_PLACEHOLDER_TARGETS: FrozenSet[str] = frozenset({"it", "this", "that", "them", "one", "something"})
_FILENAME_RE = re.compile(
    r"\b[a-z0-9_.-]+\.(?:txt|md|py|ts|tsx|js|jsx|json|yaml|yml|toml|rs|go|c|cpp|h|css|html|csv|log|sh|ps1)\b"
)


def _has_any_word(text: str, words: Tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(w)}\b", text) for w in words)


_SMALL_TALK_ACTION_WORDS: Tuple[str, ...] = (
    "open", "create", "write", "search", "run", "find",
    "send", "save", "delete", "read", "launch", "browse",
)

_SMALL_TALK_PHRASES: FrozenSet[str] = frozenset({
    "hi", "hi there", "hello", "hello there", "hey", "hey there", "yo", "sup",
    "good morning", "good afternoon", "good evening", "good night", "gm", "gn",
    "how are you", "how are you doing", "hows it going", "how is it going",
    "how was your day", "whats up", "what is up",
    "ok", "okay", "thanks", "thanks a lot", "thank you", "thank you so much",
    "bye", "goodbye", "see you", "cool", "nice", "awesome", "got it", "lol", "haha",
    "whats your name", "what is your name", "who are you", "your name",
    "tell me your name", "may i know your name",
})

_SIMPLE_MATH_SYM_RE = re.compile(
    r"^(?:what(?:'s|s| is)\s+)?-?\d+(?:\.\d+)?(?:\s*[+\-*/%^]\s*-?\d+(?:\.\d+)?)+$"
)
_SIMPLE_MATH_WORD_RE = re.compile(
    r"^(?:what(?:'s|s| is)\s+)?-?\d+(?:\.\d+)?(?:\s+(?:plus|minus|times|multiplied by|divided by|over|mod)\s+-?\d+(?:\.\d+)?)+$"
)


def is_strict_small_talk(query: str) -> bool:
    """Return True only when the WHOLE message is a greeting, thanks, simple sum, or identity question."""
    raw = (query or "").strip().lower()
    if not raw:
        return False
    if _has_any_word(raw, _SMALL_TALK_ACTION_WORDS):
        return False
    stripped_q = raw.rstrip("?.! ").strip()
    if _SIMPLE_MATH_SYM_RE.fullmatch(stripped_q):
        return True
    cleaned = re.sub(r"[^\w\s]", "", raw).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        return False
    if cleaned in _SMALL_TALK_PHRASES:
        return True
    return bool(_SIMPLE_MATH_WORD_RE.fullmatch(cleaned))


def classify_tool_intent(prompt: str, role_id: Optional[str] = None) -> str:
    """Deterministically picks a focused dynamic tool set for the current turn."""
    text = (prompt or "").strip().lower()
    if not text or is_strict_small_talk(text):
        return "chat"
    if re.search(r"\bswarm\b|\bparallel\s+agents?\b|\bmulti[- ]agent\b|\bin\s+parallel\b", text):
        return "swarm"
    if _has_any_word(text, ("click", "screenshot", "screen", "window", "clipboard", "hotkey", "scroll", "drag", "notepad", "type into", "calculator", "calc")):
        return "desktop"
    is_web_open = bool(
        re.search(r"https?://|\.(?:com|org|net|io)\b", text)
        or _has_any_word(text, ("browser", "website", "webpage", "web page", "url"))
    )
    m_open = re.search(r"\b(?:open|launch|start|close)\s+([a-z0-9_.-]+)", text)
    if not is_web_open and m_open and m_open.group(1) not in _PLACEHOLDER_TARGETS:
        return "desktop"
    has_filename = bool(_FILENAME_RE.search(text))
    has_path_or_folder = bool(
        has_filename
        or re.search(r"(?:[a-z]:\\|[\w.-]+[/\\][\w.-]+)", text)
        or _has_any_word(text, ("folder", "directory", "dir", "path"))
    )
    if not has_filename and _has_any_word(text, ("search the web", "web search", "search online", "look up", "latest news", "google")):
        return "research_files" if has_path_or_folder else "research"
    if has_filename or _has_any_word(text, ("code", "refactor", "pytest", "cargo", "git", "bug", "debug", "build", "edit", "file", "test", "script", "python")):
        return "coding"
    if _has_any_word(text, ("obsidian", "vault", "note", "notes", "research", "paper", "browse", "website", "url", "search", "wikipedia")):
        return "research_files" if has_path_or_folder else "research"
    if (role_id or "").lower() == "architect":
        return "coding"
    if (role_id or "").lower() == "scholar":
        return "research_files" if has_path_or_folder else "research"
    return "default"


class PolicyAuthorizer:
    """Central authorization engine separating security policy authorization from concrete execution."""

    def __init__(
        self,
        registry: Optional[ToolRegistry] = None,
        path_guard: Optional[WindowsPathGuard] = None,
        process_guard: Optional[WindowsProcessGuard] = None,
        approval_manager: Optional[ApprovalManager] = None,
        audit_ledger: Optional[AuditLedger] = None,
        workspace_root: Optional[Path] = None,
        firewall: Optional["ExecutionFirewall"] = None,
        config: Optional[Any] = None,
    ) -> None:
        self._firewall = firewall
        self._registry = registry
        self._path_guard = path_guard
        self._process_guard = process_guard
        self._approval_manager = approval_manager
        self._audit_ledger = audit_ledger
        self._workspace_root = workspace_root
        self._config = config
        self.denial_tracker = DenialTracker()
        self.session_allowed_tools: Dict[str, Set[str]] = {}
        self.session_roles: Dict[str, str] = {}
        self.session_tier_ceilings: Dict[str, PermissionTier] = {}
        self.session_allowed_ceilings: Dict[str, FrozenSet[str]] = {}
        self.session_user_messages: Dict[str, str] = {}
        self._custom_rules: list[RuleEntry] = []

    def set_turn_user_message(self, session_id: str, message: Optional[str]) -> None:
        """Records the active user message for context-sensitive permission gating."""
        if message:
            self.session_user_messages[session_id] = str(message)
        else:
            self.session_user_messages.pop(session_id, None)

    def set_session_role(self, session_id: str, role_id: Optional[str]) -> str:
        """Assigns a SpecialistRole policy to a session (raises ValueError if invalid)."""
        from caelus.companions.roles import normalize_role_id
        canonical = normalize_role_id(role_id)
        self.session_roles[session_id] = canonical
        return canonical

    def get_session_role(self, session_id: str) -> Optional[str]:
        """Returns the canonical SpecialistRole ID assigned to session_id, if any."""
        return self.session_roles.get(session_id)

    def set_session_ceiling(
        self,
        session_id: str,
        max_tier: Optional[PermissionTier] = None,
        allowed_tools: Optional[FrozenSet[str]] = None,
    ) -> None:
        """Restricts a session (e.g., delegated child subagent) to an inherited permission ceiling."""
        if max_tier is not None:
            self.session_tier_ceilings[session_id] = max_tier.canonical()
        if allowed_tools is not None:
            self.session_allowed_ceilings[session_id] = frozenset(allowed_tools)

    def clear_session_scope(self, session_id: str) -> None:
        """Removes ephemeral session RBAC, ceiling, and denial state after a child run completes."""
        self.session_roles.pop(session_id, None)
        self.session_tier_ceilings.pop(session_id, None)
        self.session_allowed_ceilings.pop(session_id, None)
        self.session_allowed_tools.pop(session_id, None)
        if hasattr(self.denial_tracker, "reset"):
            self.denial_tracker.reset(session_id)

    def check_role_policy(
        self,
        tool_name: str,
        session_id: str = "default",
        role_id: Optional[str] = None,
        capability_tier: Optional[PermissionTier] = None,
    ) -> Tuple[bool, str]:
        """Evaluates SpecialistRole RBAC + inherited delegation ceilings for tool_name."""
        effective_role = role_id if role_id is not None else self.session_roles.get(session_id)
        tier_ceiling = self.session_tier_ceilings.get(session_id)
        allowed_ceiling = self.session_allowed_ceilings.get(session_id)

        if effective_role is None and tier_ceiling is None and allowed_ceiling is None:
            return True, "No specialist role scope active."

        from caelus.companions.roles import get_specialist_role, tier_rank
        if effective_role is not None:
            role_policy = get_specialist_role(effective_role)
            return role_policy.allows_tool(
                tool_name,
                capability_tier=capability_tier,
                tier_ceiling=tier_ceiling,
                allowed_ceiling=allowed_ceiling,
            )

        if allowed_ceiling is not None and tool_name not in allowed_ceiling:
            return False, f"Tool '{tool_name}' is outside delegated tool ceiling."
        if tier_ceiling is not None and capability_tier is not None:
            if tier_rank(capability_tier) > tier_rank(tier_ceiling):
                return (
                    False,
                    f"Tool '{tool_name}' tier ({capability_tier.canonical().value}) "
                    f"exceeds inherited ceiling ({tier_ceiling.canonical().value}).",
                )
        return True, "Allowed by ceiling."

    def _effective_config(self) -> Any:
        if self._config is not None:
            return self._config
        if self._firewall is not None and getattr(self._firewall, "config", None) is not None:
            return self._firewall.config
        return None

    @staticmethod
    def session_scope_key(
        tool_name: str,
        arguments: Optional[Dict[str, Any]] = None,
        require_per_host: bool = True,
    ) -> str:
        if tool_name == "http_fetch" and require_per_host and isinstance(arguments, dict):
            url = str(arguments.get("url") or "").strip()
            if url:
                from urllib.parse import urlparse
                host = (urlparse(url).hostname or "").rstrip(".").lower()
                if host:
                    return f"http_fetch:{host}"
        return tool_name

    def inspect_shadowed_rules(self, extra_rules: Optional[list[RuleEntry]] = None) -> list[Dict[str, str]]:
        """Evaluates registered capabilities + user rules for shadowed policy entries."""
        rules: list[RuleEntry] = []
        for cap in self.registry.list_all():
            if cap.is_prohibited or cap.tier.canonical() == PermissionTier.PROHIBITED:
                rules.append(RuleEntry(rule_id=f"builtin:{cap.name}", tool_pattern=cap.name, action="prohibited", source="builtin"))
            elif cap.tier.canonical() == PermissionTier.TIER_1_READ_ONLY:
                rules.append(RuleEntry(rule_id=f"builtin:{cap.name}", tool_pattern=cap.name, action="allow", source="builtin"))
            else:
                rules.append(RuleEntry(rule_id=f"builtin:{cap.name}", tool_pattern=cap.name, action="ask", source="builtin"))
        if extra_rules:
            rules.extend(extra_rules)
        rules.extend(self._custom_rules)
        return [s.to_dict() for s in detect_shadowed_rules(rules)]

    @property
    def registry(self) -> ToolRegistry:
        if self._firewall is not None:
            return self._firewall.registry
        if self._registry is None:
            self._registry = ToolRegistry.create_default()
        return self._registry

    @property
    def path_guard(self) -> WindowsPathGuard:
        if self._firewall is not None:
            return self._firewall.path_guard
        if self._path_guard is None:
            self._path_guard = WindowsPathGuard(workspace_root=self.workspace_root)
        return self._path_guard

    @property
    def process_guard(self) -> WindowsProcessGuard:
        if self._firewall is not None:
            return self._firewall.process_guard
        if self._process_guard is None:
            self._process_guard = WindowsProcessGuard(workspace_root=self.workspace_root)
        return self._process_guard

    @property
    def approval_manager(self) -> ApprovalManager:
        if self._firewall is not None:
            return self._firewall.approval_manager
        if self._approval_manager is None:
            self._approval_manager = ApprovalManager()
        return self._approval_manager

    @property
    def audit_ledger(self) -> AuditLedger:
        if self._firewall is not None:
            return self._firewall.audit_ledger
        if self._audit_ledger is None:
            audit_dir = self.workspace_root / ".caelus" / "audit"
            cp_dir = self.workspace_root / ".caelus" / "checkpoints"
            audit_dir.mkdir(parents=True, exist_ok=True)
            cp_dir.mkdir(parents=True, exist_ok=True)
            self._audit_ledger = AuditLedger(
                log_path=audit_dir / "audit.jsonl",
                checkpoint_path=cp_dir / "checkpoints.db",
            )
        return self._audit_ledger

    @property
    def workspace_root(self) -> Path:
        if self._firewall is not None:
            return self._firewall.workspace_root
        if self._workspace_root is None:
            self._workspace_root = Path.cwd().resolve()
        return self._workspace_root

    def evaluate_policy(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: str = "default",
        role_id: Optional[str] = None,
    ) -> PermissionDecision:
        """Evaluates tool name and arguments against security policies (backward compatibility)."""
        if tool_name == "call_deferred_tool" and isinstance(arguments, dict) and "tool_name" in arguments:
            inner_name = str(arguments.get("tool_name") or "").strip()
            inner_args = arguments.get("arguments") if isinstance(arguments.get("arguments"), dict) else {}
            if not inner_name or inner_name in ("call_deferred_tool", "tool_search") or inner_name.startswith("__"):
                return PermissionDecision(
                    allowed=False,
                    tier=PermissionTier.PROHIBITED,
                    requires_confirmation=False,
                    reason=f"Invalid deferred target tool '{inner_name}'.",
                )
            return self.evaluate_policy(inner_name, dict(inner_args), session_id=session_id, role_id=role_id)

        # 1. Prohibited tool check
        if tool_name.startswith("__") or tool_name in ("format_disk", "reg_delete", "disable_firewall", "elevate_uac"):
            return PermissionDecision(
                allowed=False,
                tier=PermissionTier.PROHIBITED,
                requires_confirmation=False,
                reason=f"Action '{tool_name}' is permanently prohibited by security policy.",
            )

        cap = self.registry.get(tool_name)
        if cap and (cap.is_prohibited or cap.tier.canonical() == PermissionTier.PROHIBITED):
            return PermissionDecision(
                allowed=False,
                tier=PermissionTier.PROHIBITED,
                requires_confirmation=False,
                reason=f"Action '{tool_name}' is permanently prohibited by security policy.",
            )

        # 1b. SpecialistRole RBAC & inherited delegation ceiling check
        role_ok, role_reason = self.check_role_policy(
            tool_name=tool_name,
            session_id=session_id,
            role_id=role_id,
            capability_tier=cap.tier if cap is not None else None,
        )
        if not role_ok:
            return PermissionDecision(
                allowed=False,
                tier=cap.tier if cap is not None else PermissionTier.PROHIBITED,
                requires_confirmation=False,
                reason=role_reason,
            )

        # Process protection check for kill_process
        if tool_name == "apply_multi_file_patch" and "edits" in arguments:
            from caelus.tools.build_runner import validate_multi_file_edits
            try:
                validate_multi_file_edits(arguments["edits"], self.path_guard)
            except (PathSecurityViolationError, ValueError) as exc:
                return PermissionDecision(
                    allowed=False,
                    tier=PermissionTier.TIER_2_MUTATION,
                    requires_confirmation=False,
                    reason=f"Batch patch validation failed: {exc}",
                )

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
        path_keys = cap.path_arg_names if (cap and cap.path_arg_names) else (["path"] if "path" in arguments else [])
        for k in path_keys:
            if k in arguments and arguments[k] is not None:
                path_val = str(arguments[k])
                if not self.path_guard.is_safe_path(path_val, mode="read"):
                    return PermissionDecision(
                        allowed=True,
                        tier=PermissionTier.TIER_3_CONFIRMATION,
                        requires_confirmation=True,
                        reason=f"Target path '{path_val}' is outside approved workspace ({self.workspace_root}).",
                    )

        # 3. Static tier evaluation
        if cap is not None:
            c_tier = cap.tier.canonical()
            if c_tier == PermissionTier.TIER_1_READ_ONLY:
                return PermissionDecision(
                    allowed=True,
                    tier=PermissionTier.TIER_1_AUTO,
                    requires_confirmation=False,
                    reason="Safe read-only operation.",
                )
            if c_tier == PermissionTier.TIER_2_MUTATION:
                return PermissionDecision(
                    allowed=True,
                    tier=PermissionTier.TIER_2_AUDITED,
                    requires_confirmation=False,
                    reason="Low-risk reversible workspace operation.",
                )
            return PermissionDecision(
                allowed=True,
                tier=PermissionTier.TIER_3_CONFIRMATION,
                requires_confirmation=True,
                reason=f"Action '{tool_name}' carries high-risk or external system impact.",
            )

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

    async def authorize_tool_call(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: str = "default",
        turn_id: str = "turn-0",
        role_id: Optional[str] = None,
    ) -> AuthorizedToolCall:
        """Central authorization policy evaluation enforcing registry lookup, schema validation, path guard, process guard, and tiered human approval."""
        # 1. Fail-closed audit ledger state check
        if self.audit_ledger.is_locked:
            raise AuditIntegrityError("Execution firewall is locked: audit ledger integrity violation detected.")

        # 1b. Denial circuit breaker check
        if self.denial_tracker.is_tripped(session_id):
            cooldown_min = int(round(getattr(self.denial_tracker, "cooldown_seconds", 600.0) / 60.0))
            raise PermissionDeniedError(
                f"Tools are paused for session '{session_id}' after repeated explicit denials. "
                f"They will auto-resume after {cooldown_min} minutes, or reset them now via "
                "'reset_session_tools' / Reset tools / starting a new chat."
            )

        # 2. Hard-block permanently prohibited tools
        if tool_name.startswith("__") or tool_name in ("format_disk", "reg_delete", "disable_firewall", "elevate_uac"):
            self.audit_ledger.append_event(
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
                arguments=arguments,
                tier=PermissionTier.PROHIBITED,
                decision="DENY",
                outcome="DENIED",
                error=f"Permanently prohibited tool: {tool_name}",
            )
            raise PermissionDeniedError(f"Action '{tool_name}' is permanently prohibited by security policy.")

        # 3. Capability Lookup & Prohibited Check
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

        if cap.is_prohibited or cap.tier.canonical() == PermissionTier.PROHIBITED:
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

        # Unwrap call_deferred_tool after validating outer schema so inner tool gets full policy/approval/audit enforcement
        if tool_name == "call_deferred_tool":
            inner_name = str(arguments.get("tool_name") or "").strip()
            inner_args = arguments.get("arguments")
            if (
                not inner_name
                or inner_name.startswith("__")
                or inner_name in ("call_deferred_tool", "tool_search")
                or not isinstance(inner_args, dict)
            ):
                self.audit_ledger.append_event(
                    session_id=session_id,
                    turn_id=turn_id,
                    tool_name=tool_name,
                    arguments=arguments,
                    tier=PermissionTier.PROHIBITED,
                    decision="DENY",
                    outcome="DENIED",
                    error=f"Invalid deferred tool call target: '{inner_name}'",
                )
                raise PermissionDeniedError(f"Deferred tool call target '{inner_name}' is invalid or prohibited.")
            return await self.authorize_tool_call(
                tool_name=inner_name,
                arguments=dict(inner_args),
                session_id=session_id,
                turn_id=turn_id,
                role_id=role_id,
            )

        # SpecialistRole RBAC & inherited parent ceiling enforcement
        role_ok, role_reason = self.check_role_policy(
            tool_name=tool_name,
            session_id=session_id,
            role_id=role_id,
            capability_tier=cap.tier,
        )
        if not role_ok:
            self.audit_ledger.append_event(
                session_id=session_id,
                turn_id=turn_id,
                tool_name=tool_name,
                arguments=arguments,
                tier=cap.tier,
                decision="DENY",
                outcome="DENIED",
                error=role_reason,
            )
            raise PermissionDeniedError(role_reason)

        # Dangerous command / interpreter-escape check
        if cap.command_arg_name and cap.command_arg_name in arguments:
            cmd_str = str(arguments[cap.command_arg_name])
            cmd_match = check_dangerous_command(cmd_str)
            if cmd_match is not None:
                self.audit_ledger.append_event(
                    session_id=session_id,
                    turn_id=turn_id,
                    tool_name=tool_name,
                    arguments=arguments,
                    tier=PermissionTier.PROHIBITED,
                    decision="DENY",
                    outcome="DENIED",
                    error=f"Dangerous pattern '{cmd_match.pattern_name}': {cmd_match.reason}",
                )
                raise PermissionDeniedError(f"Blocked dangerous command ({cmd_match.pattern_name}): {cmd_match.reason}")

            if tool_name == "powershell_exec" and self.process_guard is not None and hasattr(self.process_guard, "validate_powershell_command"):
                try:
                    self.process_guard.validate_powershell_command(cmd_str, cwd=self.workspace_root)
                except (PermissionDeniedError, ValueError) as exc:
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
                    raise PermissionDeniedError(str(exc)) from exc

        # 3. Path & Process Security Authorization
        c_tier = cap.tier.canonical()
        mode = "read" if c_tier == PermissionTier.TIER_1_READ_ONLY else "write"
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

        if tool_name == "apply_multi_file_patch" and "edits" in arguments:
            from caelus.tools.build_runner import validate_multi_file_edits
            try:
                validated_edits = validate_multi_file_edits(arguments["edits"], self.path_guard)
                for idx, (auth_p, _, _) in enumerate(validated_edits):
                    raw_paths[f"edits[{idx}].path"] = str(arguments["edits"][idx].get("path", ""))
                    arguments["edits"][idx]["path"] = str(auth_p)
            except (PathSecurityViolationError, ValueError) as exc:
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
                raise PermissionDeniedError(f"Batch patch validation failed: {exc}") from exc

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

        # 3b. Fail-closed Quarantine Mode enforcement before Tier-2 approval or EXECUTE_INTENT
        if tool_name in {
            "search_local_history",
            "search_obsidian_vault",
            "query_knowledge_graph",
            "write_obsidian_note",
            "web_search",
            "run_swarm",
            "http_fetch",
            "browser_navigate",
            "browser_inspect",
            "browser_extract",
            "browser_click",
            "browser_type",
        }:
            fw = getattr(self, "_firewall", None)
            q_active = bool(
                getattr(self, "quarantine_mode", False)
                or (fw is not None and getattr(fw, "quarantine_mode", False))
                or (callable(getattr(self, "quarantine_check", None)) and self.quarantine_check())
                or (fw is not None and callable(getattr(fw, "quarantine_check", None)) and fw.quarantine_check())
            )
            if q_active:
                err_msg = f"Tool '{tool_name}' is disabled while Core Quarantine Mode is active."
                self.audit_ledger.append_event(
                    session_id=session_id,
                    turn_id=turn_id,
                    tool_name=tool_name,
                    arguments=arguments,
                    tier=cap.tier,
                    decision="DENY",
                    outcome="DENIED",
                    error=err_msg,
                )
                raise PermissionDeniedError(err_msg)

        # 3b. Early SSRF & domain allowlist check for http_fetch before prompting for approval
        cfg = self._effective_config()
        allowed_domains = getattr(cfg, "http_fetch_allowed_domains", None) if cfg is not None else None
        per_host_approval = bool(getattr(cfg, "http_fetch_require_per_host_approval", True)) if cfg is not None else True
        if tool_name == "http_fetch":
            from caelus.tools.http_fetch import validate_http_url
            validate_http_url(str(arguments.get("url") or ""), allowed_domains=allowed_domains)
        if tool_name == "browser_navigate":
            fw_bm = getattr(getattr(self._firewall, "executor", None), "_browser_manager", None) if self._firewall is not None else None
            if fw_bm is not None:
                fw_bm.validate_navigation_url(str(arguments.get("url") or ""))
            else:
                from caelus.tools.browser import BrowserSessionManager
                BrowserSessionManager(allowed_domains=allowed_domains).validate_navigation_url(
                    str(arguments.get("url") or "")
                )

        # Resolve SoM mark_id -> (x, y) before approval prompting (handles both direct and call_deferred_tool unwrapped calls)
        if (
            tool_name == "uia_click_mark"
            and "mark_id" in arguments
            and ("x" not in arguments or "y" not in arguments)
            and self._firewall is not None
        ):
            mark = self._firewall.executor.get_som_engine().resolve_mark(int(arguments["mark_id"]))
            arguments = {**arguments, "x": mark["x"], "y": mark["y"]}

        # 4. Tiered Approval Engine
        desktop_mode = (
            self._firewall.get_desktop_control_mode()
            if self._firewall is not None and hasattr(self._firewall, "get_desktop_control_mode")
            else "drive"
        )
        custom_approval_reason: Optional[str] = None
        force_prompt_approval = False
        if tool_name == "open_application":
            try:
                resolved_exe, _, is_allowlisted = ExecutionFirewall._resolve_application_executable(
                    app_name=str(arguments.get("app_name") or ""),
                    workspace_root=self._workspace_root or Path.cwd(),
                    path_guard=self._path_guard,
                )
                if not is_allowlisted:
                    pub = ExecutionFirewall._get_file_publisher(resolved_exe)
                    custom_approval_reason = (
                        f"Non-allowlisted GUI application '{arguments.get('app_name')}' "
                        f"resolved to '{resolved_exe}' (Publisher: {pub})."
                    )
                    force_prompt_approval = True
            except PermissionDeniedError:
                raise
            except ValueError:
                pass
        approval_id: Optional[str] = None
        decision = "ALLOW"
        if tool_name in _UIA_INPUT_TOOLS and desktop_mode in ("dry_run", "guide"):
            decision = "ALLOW_DRY_RUN" if desktop_mode == "dry_run" else "ALLOW_GUIDE"
        elif c_tier in (PermissionTier.TIER_2_MUTATION, PermissionTier.TIER_3_HIGH_IMPACT):
            allowed_for_session = self.session_allowed_tools.get(session_id, set())
            scope_key = self.session_scope_key(tool_name, arguments, require_per_host=per_host_approval)
            is_session_allowed = (
                not force_prompt_approval
                and (
                    (scope_key in allowed_for_session)
                    or (not per_host_approval and tool_name in allowed_for_session)
                )
            )
            if is_session_allowed and not cap.requires_double_confirmation and c_tier == PermissionTier.TIER_2_MUTATION:
                decision = "ALLOW_SESSION"
            else:
                decision = "REQUIRE_APPROVAL"
                exp = explain_permission_sync(
                    tool_name,
                    arguments,
                    cap.tier,
                    reason=custom_approval_reason or cap.description,
                )
                approval_reason = custom_approval_reason or exp.explanation
                try:
                    token = await self.approval_manager.request_approval(
                        tool_name=tool_name,
                        arguments=arguments,
                        tier=cap.tier,
                        reason=approval_reason,
                        requires_double_confirmation=(
                            c_tier == PermissionTier.TIER_3_HIGH_IMPACT
                            or cap.requires_double_confirmation
                        ),
                    )
                    self.approval_manager.verify_and_redeem_token(token, tool_name, arguments)
                    approval_id = token.request_id
                except Exception as exc:
                    if isinstance(exc, ApprovalDeniedError):
                        self.denial_tracker.record_denial(session_id, tool_name, str(exc))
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

        self.denial_tracker.record_allow(session_id)
        return AuthorizedToolCall(
            tool_name=tool_name,
            arguments=arguments,
            capability=cap,
            tier=cap.tier,
            decision=decision,
            approval_id=approval_id,
            raw_paths=raw_paths,
        )


class HistorySearchResult(list):
    """Container for search_local_history results that renders clean Markdown when str()'d,
    preventing raw Python dataclass/repr leakage into the LLM context while maintaining
    full list backwards-compatibility with existing tests."""

    def __str__(self) -> str:
        if not self:
            return "No relevant historical records found."
        lines = ["### Local History Search Results:"]
        for item in self:
            if hasattr(item, "content"):
                category = getattr(item, "category", "general")
                content = getattr(item, "content", "").strip()
            elif isinstance(item, dict):
                category = item.get("category", "general")
                content = item.get("content", "").strip()
            else:
                category = "general"
                content = str(item).strip()
            lines.append(f"- [{category}] {content}")
        return "\n".join(lines)


class ToolExecutor:
    """Dispatches concrete tool operations against the filesystem, OS processes, and memory store."""

    def __init__(
        self,
        process_guard: Optional[WindowsProcessGuard] = None,
        memory_store: Optional[Any] = None,
        custom_executors: Optional[Dict[str, Callable[[Dict[str, Any]], Any]]] = None,
        firewall: Optional["ExecutionFirewall"] = None,
        retriever: Optional[Any] = None,
        workspace_root: Optional[Path] = None,
        path_guard: Optional[WindowsPathGuard] = None,
    ) -> None:
        self._firewall = firewall
        self._process_guard = process_guard
        self._memory_store = memory_store
        self._retriever = retriever
        self._custom_executors = custom_executors if custom_executors is not None else {}
        self._workspace_root = workspace_root or getattr(process_guard, "workspace_root", None)
        self._path_guard = path_guard
        self._coding_tools = None

    @property
    def workspace_root(self) -> Path:
        if self._firewall is not None:
            return self._firewall.workspace_root
        if self._workspace_root is None:
            self._workspace_root = Path.cwd().resolve()
        return self._workspace_root

    @property
    def path_guard(self) -> WindowsPathGuard:
        if self._firewall is not None:
            return self._firewall.path_guard
        if self._path_guard is None:
            self._path_guard = WindowsPathGuard(workspace_root=self.workspace_root)
        return self._path_guard

    @property
    def coding_tools(self):
        if self._coding_tools is None:
            from caelus.tools.coding_tools import HandleFirstCodingTools
            self._coding_tools = HandleFirstCodingTools(self.path_guard)
        return self._coding_tools

    def get_browser_manager(self):
        if getattr(self, "_browser_manager", None) is None:
            from caelus.tools.browser import BrowserSessionManager
            cfg = self._firewall.authorizer._effective_config() if (self._firewall is not None and getattr(self._firewall, "authorizer", None) is not None) else None
            allowed_domains = getattr(cfg, "http_fetch_allowed_domains", None) if cfg is not None else None
            data_dir = Path(getattr(cfg, "data_dir", Path.home() / ".caelus")) if cfg is not None else (Path.home() / ".caelus")
            self._browser_manager = BrowserSessionManager(
                profile_dir=data_dir / "browser_profiles" / "default",
                allowed_domains=allowed_domains,
            )
        return self._browser_manager

    def get_ocr_engine(self):
        if getattr(self, "_ocr_engine", None) is None:
            from caelus.tools.ocr import WindowsOcrEngine
            self._ocr_engine = WindowsOcrEngine()
        return self._ocr_engine

    def get_som_engine(self):
        if getattr(self, "_som_engine", None) is None:
            from caelus.tools.som_grounding import SomGroundingEngine
            self._som_engine = SomGroundingEngine()
        return self._som_engine

    def get_mcp_host(self):
        if getattr(self, "_mcp_host", None) is None:
            from caelus.tools.mcp_client import McpHostManager
            registry = getattr(self._firewall, "registry", None) if self._firewall is not None else None
            self._mcp_host = McpHostManager(
                workspace_root=self.workspace_root,
                tool_registry=registry,
            )
        return self._mcp_host

    @property
    def process_guard(self) -> WindowsProcessGuard:
        if self._firewall is not None:
            return self._firewall.process_guard
        if self._process_guard is None:
            self._process_guard = WindowsProcessGuard(workspace_root=self.workspace_root)
        return self._process_guard

    @property
    def denial_tracker(self) -> DenialTracker:
        if self._firewall is not None:
            return self._firewall.denial_tracker
        return DenialTracker()

    @property
    def memory_store(self) -> Optional[Any]:
        if self._memory_store is not None:
            return self._memory_store
        if self._firewall is not None:
            return self._firewall.memory_store
        return None

    @memory_store.setter
    def memory_store(self, val: Optional[Any]) -> None:
        self._memory_store = val

    @property
    def retriever(self) -> Optional[Any]:
        if self._retriever is not None:
            return self._retriever
        if self._firewall is not None:
            return getattr(self._firewall, "retriever", None)
        return None

    @retriever.setter
    def retriever(self, val: Optional[Any]) -> None:
        self._retriever = val

    @property
    def custom_executors(self) -> Dict[str, Callable[[Dict[str, Any]], Any]]:
        if self._firewall is not None:
            return self._firewall._custom_executors
        return self._custom_executors

    def register_custom_executor(self, tool_name: str, fn: Callable[[Dict[str, Any]], Any]) -> None:
        self.custom_executors[tool_name] = fn

    def _get_desktop_mode(self) -> str:
        if self._firewall is not None and hasattr(self._firewall, "get_desktop_control_mode"):
            return self._firewall.get_desktop_control_mode()
        return "drive"

    def _get_excluded_apps(self) -> list[str]:
        if self._firewall is not None and hasattr(self._firewall, "get_excluded_apps"):
            return self._firewall.get_excluded_apps()
        return []

    @staticmethod
    def _call_with_optional_excluded_apps(
        fn: Callable[..., Any],
        *args: Any,
        excluded_apps: Optional[list[str]] = None,
        **kwargs: Any,
    ) -> Any:
        if excluded_apps:
            try:
                return fn(*args, excluded_apps=excluded_apps, **kwargs)
            except TypeError as exc:
                if "excluded_apps" in str(exc):
                    return fn(*args, **kwargs)
                raise
        return fn(*args, **kwargs)

    async def execute(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: str = "default",
        role_id: Optional[str] = None,
    ) -> Any:
        if tool_name in self.custom_executors:
            res = self.custom_executors[tool_name](arguments)
            if hasattr(res, "__await__"):
                return await res
            return res

        desktop_mode = self._get_desktop_mode()
        excluded_apps = self._get_excluded_apps()
        if tool_name in _UIA_INPUT_TOOLS and desktop_mode in ("dry_run", "guide"):
            import json
            from caelus.security.log_scrubber import scrub_secrets_from_string

            px: Optional[int] = None
            py: Optional[int] = None
            end_x: Optional[int] = None
            end_y: Optional[int] = None
            label = f"Execute {tool_name}"

            if tool_name == "uia_click_element":
                px, py = int(arguments["x"]), int(arguments["y"])
                btn = str(arguments.get("button", "left"))
                label = "Double-click here" if btn == "double" else ("Right-click here" if btn == "right" else "Click here")
            elif tool_name == "uia_click_mark":
                if "x" in arguments and "y" in arguments:
                    px, py = int(arguments["x"]), int(arguments["y"])
                else:
                    mark = self.get_som_engine().resolve_mark(int(arguments["mark_id"]))
                    px, py = int(mark["x"]), int(mark["y"])
                btn = str(arguments.get("button", "left"))
                label = "Double-click here" if btn == "double" else ("Right-click here" if btn == "right" else "Click here")
            elif tool_name == "uia_type_field":
                px, py = int(arguments["x"]), int(arguments["y"])
                safe_preview = scrub_secrets_from_string(str(arguments.get("text", "")))[:40]
                label = f"Type into this field ({safe_preview})" if safe_preview else "Type into this field"
            elif tool_name == "uia_scroll":
                px, py = int(arguments["x"]), int(arguments["y"])
                direction = str(arguments.get("direction", "down"))
                label = f"Scroll {direction} here"
            elif tool_name == "uia_drag":
                px, py = int(arguments["start_x"]), int(arguments["start_y"])
                end_x, end_y = int(arguments["end_x"]), int(arguments["end_y"])
                label = "Drag from here"
            elif tool_name == "uia_hotkey":
                keys = [str(k) for k in (arguments.get("keys") or [])]
                label = f"Press {'+'.join(keys)}" if keys else "Press shortcut"

            preview: Dict[str, Any] = {
                "mode": desktop_mode,
                "tool": tool_name,
                "x": px,
                "y": py,
                "end_x": end_x,
                "end_y": end_y,
                "label": label,
            }
            if desktop_mode == "guide" and self._firewall is not None and self._firewall.on_guide_annotation is not None:
                cb_res = self._firewall.on_guide_annotation(preview)
                if hasattr(cb_res, "__await__"):
                    await cb_res
            return json.dumps({"mode": desktop_mode, "executed": False, "preview": preview}, ensure_ascii=False)

        if tool_name == "read_file":
            p = self.path_guard.authorize_path(arguments["path"], mode="read")
            stat = await asyncio.to_thread(p.stat)
            if stat.st_size > 10 * 1024 * 1024:
                raise ToolExecutionError(tool_name, "File size exceeds 10 MB limit.")
            snap = await self.coding_tools.aread_file(p)
            return snap.content

        if tool_name == "write_file":
            res = await self.coding_tools.awrite_file(arguments["path"], arguments["content"])
            return f"File written successfully: {res.path} ({res.bytes_written} bytes, sha256={res.sha256[:12]})"

        if tool_name == "append_file":
            res = await self.coding_tools.aappend_file(arguments["path"], arguments["content"])
            return f"Appended successfully to: {res.path} ({res.bytes_written} bytes)"

        if tool_name == "edit_file":
            res = await self.coding_tools.aedit_file(
                path=arguments["path"],
                old_string=arguments["old_string"],
                new_string=arguments["new_string"],
                expected_mtime=arguments.get("expected_mtime"),
                expected_sha256=arguments.get("expected_sha256"),
                replace_all=bool(arguments.get("replace_all", False)),
            )
            return f"Edited {res.path}: {res.replacements} replacement(s), sha256={res.sha256[:12]}"

        if tool_name == "grep_search":
            from caelus.tools.ripgrep import rg_search
            return await rg_search(
                pattern=arguments["pattern"],
                workspace_root=self.workspace_root,
                path=arguments.get("path"),
                glob_filter=arguments.get("glob_filter") or arguments.get("glob"),
                case_insensitive=bool(arguments.get("case_insensitive", False)),
                fixed_strings=bool(arguments.get("fixed_strings", False)),
                max_results=int(arguments.get("max_results", 100)),
            )

        if tool_name == "glob_files":
            from caelus.tools.ripgrep import rg_glob_files
            return await rg_glob_files(
                workspace_root=self.workspace_root,
                pattern=arguments.get("pattern"),
                path=arguments.get("path"),
            )

        if tool_name == "call_deferred_tool":
            raise PermissionDeniedError("Direct execution of 'call_deferred_tool' without unwrapping is prohibited.")

        def _is_quarantined() -> bool:
            fw = getattr(self, "_firewall", None)
            return bool(
                getattr(self, "quarantine_mode", False)
                or (fw is not None and getattr(fw, "quarantine_mode", False))
                or (callable(getattr(self, "quarantine_check", None)) and self.quarantine_check())
                or (fw is not None and callable(getattr(fw, "quarantine_check", None)) and fw.quarantine_check())
            )

        if tool_name == "tool_search":
            q = str(arguments.get("query", "")).strip().lower()
            tokens = [tok for tok in q.split() if tok]
            limit = max(1, min(int(arguments.get("limit", 10)), 50))
            reg = getattr(self._firewall, "registry", None) if self._firewall is not None else ToolRegistry.create_default()
            authorizer = getattr(self._firewall, "authorizer", None) if self._firewall is not None else None
            q_active = _is_quarantined()
            quarantine_blocked = {
                "search_local_history",
                "search_obsidian_vault",
                "query_knowledge_graph",
                "write_obsidian_note",
                "web_search",
                "run_swarm",
                "http_fetch",
                "browser_navigate",
                "browser_inspect",
                "browser_extract",
                "browser_click",
                "browser_type",
            }
            matches = []
            for cap in reg.list_all():
                if cap.is_prohibited or cap.tier.canonical() == PermissionTier.PROHIBITED:
                    continue
                if q_active and cap.name in quarantine_blocked:
                    continue
                if authorizer is not None:
                    ok, _ = authorizer.check_role_policy(
                        tool_name=cap.name,
                        session_id=session_id or "default",
                        role_id=role_id,
                        capability_tier=cap.tier,
                    )
                    if not ok:
                        continue
                haystack = f"{cap.name} {cap.description}".lower()
                if not tokens or all(tok in haystack for tok in tokens):
                    matches.append({
                        "name": cap.name,
                        "tier": cap.tier.value,
                        "description": cap.description,
                        "parameters": cap.parameters_schema,
                    })
                if len(matches) >= limit:
                    break
            return matches

        if tool_name == "request_tools":
            cat = str(arguments.get("category") or "default").strip().lower()
            if self._firewall is None:
                return {"category": cat, "tools": []}
            if cat == "all":
                defs = self._firewall.get_tool_definitions(session_id=session_id, role_id=role_id, include_deferred=True)
            else:
                defs = self._firewall.get_tool_definitions(session_id=session_id, role_id=role_id, task_intent=cat)
            return {
                "category": cat,
                "unlocked_tools": [getattr(d, "name", "") for d in defs],
            }

        if tool_name == "list_directory":
            target_dir = self.path_guard.authorize_path(arguments.get("path", "."), mode="read")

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
            if _is_quarantined():
                return "Local memory retrieval is disabled while Core Quarantine Mode is active."
            query = arguments["query"]
            retriever = self.retriever
            store = self.memory_store

            raw_matches = None

            if retriever is not None:
                try:
                    if hasattr(retriever, "retrieve"):
                        res = retriever.retrieve(query, limit=5)
                    elif hasattr(retriever, "hybrid_retrieve"):
                        res = retriever.hybrid_retrieve(query, top_k=5)
                    else:
                        res = None
                    if res is not None:
                        raw_matches = await res if hasattr(res, "__await__") else res
                except Exception as exc:
                    return f"Error searching local history via hybrid retriever: {exc}"

            if raw_matches is None and store is not None:
                if hasattr(store, "search_lexical"):
                    search_fn = store.search_lexical
                elif hasattr(store, "search_memories"):
                    search_fn = store.search_memories
                elif hasattr(store, "search"):
                    search_fn = store.search
                else:
                    search_fn = None

                if search_fn is not None:
                    try:
                        res = search_fn(query)
                        raw_matches = await res if hasattr(res, "__await__") else res
                    except Exception as exc:
                        return f"Error searching local history: {exc}"
                else:
                    return "Local memory store does not support search."

            if raw_matches is None:
                return "Local memory store is not configured or unavailable."

            return HistorySearchResult(raw_matches or [])

        if tool_name == "search_obsidian_vault":
            if _is_quarantined():
                raise PermissionDeniedError("Obsidian vault retrieval is disabled while Core Quarantine Mode is active.")
            query = arguments["query"]
            limit = max(1, min(int(arguments.get("limit", 5)), 20))
            fw = getattr(self, "_firewall", None)
            vault = getattr(self, "obsidian_vault", None) or (getattr(fw, "obsidian_vault", None) if fw else None)
            if vault is None or (hasattr(vault, "is_available") and not vault.is_available()):
                return "Obsidian vault is not configured or enabled."
            if hasattr(vault, "sync_vault_to_store") and self.memory_store is not None:
                try:
                    await vault.sync_vault_to_store(self.memory_store)
                except Exception:
                    pass
            if self.retriever is not None and hasattr(self.retriever, "retrieve"):
                try:
                    hits = await self.retriever.retrieve(query, limit=limit, categories=["obsidian_note"])
                    return [
                        {
                            "title": (r.metadata or {}).get("title", r.id),
                            "path": (r.metadata or {}).get("vault_rel_path", ""),
                            "tags": (r.metadata or {}).get("tags", []),
                            "kg_neighbors": (r.metadata or {}).get("kg_neighbors", []),
                            "snippet": r.content[:400],
                        }
                        for r in hits
                    ]
                except Exception as exc:
                    return f"Error searching Obsidian vault: {exc}"
            if self.memory_store is not None and hasattr(self.memory_store, "search_lexical"):
                try:
                    hits = await self.memory_store.search_lexical(query, limit=limit, category="obsidian_note")
                except TypeError:
                    hits = [
                        r for r in await self.memory_store.search_lexical(query, limit=limit * 4)
                        if r.category == "obsidian_note"
                    ][:limit]
                return [
                    {"title": (r.metadata or {}).get("title", r.id), "snippet": r.content[:400]}
                    for r in hits
                ]
            return "Obsidian vault / memory store is not configured."

        if tool_name == "query_knowledge_graph":
            if _is_quarantined():
                raise PermissionDeniedError("Knowledge Graph access is disabled while Core Quarantine Mode is active.")
            entity = arguments["entity"]
            depth = max(1, min(int(arguments.get("depth", 1)), 2))
            if self.memory_store is None or not hasattr(self.memory_store, "get_kg_neighbors"):
                return "Knowledge Graph store is not configured."
            graph = await self.memory_store.get_kg_neighbors(entity, depth=depth)
            if not graph.get("edges") and hasattr(self.memory_store, "search_kg_nodes"):
                matches = await self.memory_store.search_kg_nodes(entity, limit=5)
                graph["matching_nodes"] = matches
            return graph

        if tool_name == "write_obsidian_note":
            if _is_quarantined():
                raise PermissionDeniedError("Obsidian note writing is disabled while Core Quarantine Mode is active.")
            fw = getattr(self, "_firewall", None)
            vault = getattr(self, "obsidian_vault", None) or (getattr(fw, "obsidian_vault", None) if fw else None)
            if vault is None or (hasattr(vault, "is_available") and not vault.is_available()):
                return "Obsidian vault is not configured or enabled."
            try:
                written = await asyncio.to_thread(
                    vault.write_note,
                    arguments["relative_path"],
                    arguments["content"],
                    bool(arguments.get("append", False)),
                    False,
                )
            except (PathSecurityViolationError, ValueError) as exc:
                raise PermissionDeniedError(f"Obsidian note path rejected: {exc}") from exc
            if self.memory_store is not None and hasattr(vault, "sync_vault_to_store"):
                await vault.sync_vault_to_store(self.memory_store)
            try:
                rel_out = written.relative_to(vault.vault_path).as_posix()
            except Exception:
                rel_out = written.name
            return f"Obsidian note written: {rel_out}"

        if tool_name == "focus_application":
            window_title = arguments["window_title"]
            return await asyncio.to_thread(ExecutionFirewall._focus_window, window_title)

        if tool_name == "open_application":
            app_name = arguments["app_name"]
            return await asyncio.to_thread(
                self._open_application_guarded,
                app_name,
            )

        if tool_name == "powershell_exec":
            cmd_str = arguments["command"]
            return await self.process_guard.run_powershell(cmd_str)

        if tool_name == "delete_file":
            target_path = arguments["path"]
            resolved_target = self.path_guard.authorize_path(target_path, mode="delete")
            deleted = await asyncio.to_thread(self.path_guard.delete_sandboxed_file, target_path)
            if deleted:
                return f"Deleted file: {resolved_target}"
            return f"File not found: {resolved_target}"

        if tool_name == "kill_process":
            pid = int(arguments["pid"])
            if pid <= 4 or pid == os.getpid() or (hasattr(os, "getppid") and pid == os.getppid()):
                raise ProcessProtectionError(
                    pid,
                    reason="Cannot terminate core system (PID <= 4), current process, or parent terminal.",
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

        if tool_name == "uia_inspect_window":
            from caelus.tools.uia import uia_inspect_window
            max_el = int(arguments.get("max_elements", 40))
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                uia_inspect_window,
                max_el,
                excluded_apps=excluded_apps,
            )

        if tool_name == "screen_capture":
            from caelus.tools.vision_capture import capture_screen
            mon_idx = int(arguments.get("monitor_index", 0))
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                capture_screen,
                mon_idx,
                excluded_apps=excluded_apps,
            )

        if tool_name == "run_swarm":
            if _is_quarantined():
                raise PermissionDeniedError("run_swarm is blocked while Core Quarantine Mode is active.")
            handler = getattr(self._firewall, "swarm_handler", None) if self._firewall is not None else None
            if handler is None:
                return "Error: run_swarm is unavailable because no swarm handler is wired."
            try:
                norm_tasks, max_conc = _normalize_swarm_args(arguments)
            except ValueError as exc:
                return f"Error: invalid run_swarm arguments — {exc}"
            res = handler(
                tasks=norm_tasks,
                max_concurrency=max_conc,
                parent_session_id=session_id,
            )
            if hasattr(res, "__await__"):
                res = await res
            return _format_swarm_result(res)

        if tool_name == "web_search":
            if _is_quarantined():
                raise PermissionDeniedError("web_search is blocked while Core Quarantine Mode is active.")
            from caelus.tools.web_search import format_web_search_results, web_search
            payload = await web_search(
                query=str(arguments["query"]),
                max_results=int(arguments.get("max_results", 5)),
            )
            return format_web_search_results(payload)

        if tool_name == "http_fetch":
            if _is_quarantined():
                raise PermissionDeniedError("http_fetch is blocked while Core Quarantine Mode is active.")
            from caelus.tools.http_fetch import http_fetch
            raw_max = int(arguments.get("max_bytes", 262_144))
            if raw_max < 1:
                raise PermissionDeniedError("max_bytes must be >= 1.")
            max_b = min(raw_max, 1_048_576)
            cfg = self._firewall.authorizer._effective_config() if (self._firewall is not None and getattr(self._firewall, "authorizer", None) is not None) else None
            allowed_domains = getattr(cfg, "http_fetch_allowed_domains", None) if cfg is not None else None
            per_host = bool(getattr(cfg, "http_fetch_require_per_host_approval", True)) if cfg is not None else True
            allow_cross_host = not per_host
            return await http_fetch(
                str(arguments["url"]),
                max_bytes=max_b,
                allowed_domains=allowed_domains,
                allow_cross_host_redirects=allow_cross_host,
            )

        if tool_name == "uia_click_element":
            from caelus.tools.uia import uia_click_element
            sid = getattr(self._firewall, "user_sid", None) if self._firewall is not None else None
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                uia_click_element,
                int(arguments["x"]),
                int(arguments["y"]),
                str(arguments.get("button", "left")),
                sid,
                excluded_apps=excluded_apps,
            )

        if tool_name in ("browser_navigate", "browser_inspect", "browser_extract", "browser_click", "browser_type", "browser_close"):
            if tool_name != "browser_close" and _is_quarantined():
                raise PermissionDeniedError(f"{tool_name} is blocked while Core Quarantine Mode is active.")
            bm = self.get_browser_manager()
            if tool_name == "browser_navigate":
                return await bm.navigate(
                    url=str(arguments["url"]),
                    tab_id=str(arguments.get("tab_id", "tab-1")),
                    timeout_ms=int(arguments.get("timeout_ms", 20000)),
                )
            if tool_name == "browser_inspect":
                return await bm.inspect_page(
                    tab_id=str(arguments.get("tab_id", "tab-1")),
                    max_elements=int(arguments.get("max_elements", 40)),
                )
            if tool_name == "browser_extract":
                return await bm.extract_content(
                    tab_id=str(arguments.get("tab_id", "tab-1")),
                    max_chars=int(arguments.get("max_chars", 12000)),
                )
            if tool_name == "browser_click":
                return await bm.click(
                    selector=str(arguments["selector"]),
                    tab_id=str(arguments.get("tab_id", "tab-1")),
                    timeout_ms=int(arguments.get("timeout_ms", 10000)),
                )
            if tool_name == "browser_type":
                return await bm.type_text(
                    selector=str(arguments["selector"]),
                    text=str(arguments["text"]),
                    submit=bool(arguments.get("submit", False)),
                    tab_id=str(arguments.get("tab_id", "tab-1")),
                    timeout_ms=int(arguments.get("timeout_ms", 10000)),
                )
            return await bm.close()

        if tool_name.startswith("mcp."):
            if _is_quarantined():
                raise PermissionDeniedError(f"{tool_name} is blocked while Core Quarantine Mode is active.")
            mcp_host = self.get_mcp_host()
            return await mcp_host.call_tool(tool_name, arguments)

        if tool_name == "ocr_screen_region":
            ocr = self.get_ocr_engine()
            return await asyncio.to_thread(
                ocr.capture_and_ocr_region,
                int(arguments["left"]),
                int(arguments["top"]),
                int(arguments["right"]),
                int(arguments["bottom"]),
                True,
            )

        if tool_name == "uia_type_field":
            from caelus.tools.uia import uia_type_field
            sid = getattr(self._firewall, "user_sid", None) if self._firewall is not None else None
            ocr = self.get_ocr_engine()
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                uia_type_field,
                int(arguments["x"]),
                int(arguments["y"]),
                str(arguments["text"]),
                sid,
                None,
                None,
                True,
                ocr,
                excluded_apps=excluded_apps,
            )

        if tool_name == "uia_scroll":
            from caelus.tools.uia import uia_scroll
            sid = getattr(self._firewall, "user_sid", None) if self._firewall is not None else None
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                uia_scroll,
                int(arguments["x"]),
                int(arguments["y"]),
                str(arguments.get("direction", "down")),
                int(arguments.get("clicks", 3)),
                sid,
                excluded_apps=excluded_apps,
            )

        if tool_name == "uia_drag":
            from caelus.tools.uia import uia_drag
            sid = getattr(self._firewall, "user_sid", None) if self._firewall is not None else None
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                uia_drag,
                int(arguments["start_x"]),
                int(arguments["start_y"]),
                int(arguments["end_x"]),
                int(arguments["end_y"]),
                str(arguments.get("button", "left")),
                8,
                sid,
                excluded_apps=excluded_apps,
            )

        if tool_name == "uia_hotkey":
            from caelus.tools.uia import uia_hotkey
            sid = getattr(self._firewall, "user_sid", None) if self._firewall is not None else None
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                uia_hotkey,
                list(arguments["keys"]),
                sid,
                excluded_apps=excluded_apps,
            )

        if tool_name == "clipboard_read":
            from caelus.tools.uia import clipboard_read
            return await asyncio.to_thread(clipboard_read, int(arguments.get("max_chars", 4000)))

        if tool_name == "clipboard_write":
            from caelus.tools.uia import clipboard_write
            sid = getattr(self._firewall, "user_sid", None) if self._firewall is not None else None
            return await asyncio.to_thread(clipboard_write, str(arguments["text"]), sid)

        if tool_name == "screen_som_annotate":
            from caelus.tools.uia import uia_inspect_window
            from caelus.tools.vision_capture import capture_screen
            import base64
            import json
            import tempfile
            mon_idx = int(arguments.get("monitor_index", 0))
            max_marks = int(arguments.get("max_marks", 40))

            def _run_som() -> Dict[str, Any]:
                cap = self._call_with_optional_excluded_apps(
                    capture_screen, mon_idx, excluded_apps=excluded_apps
                )
                b64 = cap.get("image_base64") or ""
                if not b64:
                    data_url = str(cap.get("_multimodal_image_url") or "")
                    if "," in data_url:
                        b64 = data_url.split(",", 1)[1]
                if not b64:
                    raise ToolExecutionError("screen_som_annotate", "Screen capture returned empty image data.")
                png_bytes = base64.b64decode(b64)
                uia_res = self._call_with_optional_excluded_apps(
                    uia_inspect_window, max_elements=max_marks, excluded_apps=excluded_apps
                )
                if isinstance(uia_res, str):
                    try:
                        uia_res = json.loads(uia_res)
                    except json.JSONDecodeError:
                        uia_res = {}
                uia_els = uia_res.get("elements") or [] if isinstance(uia_res, dict) else []
                ocr_boxes: List[Dict[str, Any]] = []
                ocr = self.get_ocr_engine()
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                    tf.write(png_bytes)
                    tmp_img = Path(tf.name)
                try:
                    ocr_boxes = ocr.extract_boxes_from_image(tmp_img)
                finally:
                    try:
                        tmp_img.unlink(missing_ok=True)
                    except OSError:
                        pass
                transform = cap.get("transform") or {}
                orig_x = int(transform.get("origin_x", cap.get("origin_x", 0)))
                orig_y = int(transform.get("origin_y", cap.get("origin_y", 0)))
                som = self.get_som_engine().annotate(
                    png_bytes,
                    uia_elements=uia_els,
                    ocr_boxes=ocr_boxes,
                    max_marks=max_marks,
                    origin_x=orig_x,
                    origin_y=orig_y,
                )
                return som.to_tool_payload()

            return await asyncio.to_thread(_run_som)

        if tool_name == "uia_click_mark":
            from caelus.tools.uia import uia_click_element
            sid = getattr(self._firewall, "user_sid", None) if self._firewall is not None else None
            if "x" in arguments and "y" in arguments:
                tx, ty = int(arguments["x"]), int(arguments["y"])
            else:
                mark = self.get_som_engine().resolve_mark(int(arguments["mark_id"]))
                tx, ty = int(mark["x"]), int(mark["y"])
            return await asyncio.to_thread(
                self._call_with_optional_excluded_apps,
                uia_click_element,
                tx,
                ty,
                str(arguments.get("button", "left")),
                sid,
                excluded_apps=excluded_apps,
            )

        if tool_name == "find_symbols":
            from caelus.tools.ast_indexer import find_symbols
            target_p = Path(arguments["path"]) if arguments.get("path") else None
            return await asyncio.to_thread(
                find_symbols,
                self.workspace_root,
                str(arguments["query"]),
                target_p,
                int(arguments.get("max_results", 50)),
            )

        if tool_name == "get_file_outline":
            from caelus.tools.ast_indexer import get_file_outline
            return await asyncio.to_thread(
                get_file_outline,
                Path(arguments["path"]),
                self.workspace_root,
            )

        if tool_name == "apply_multi_file_patch":
            from caelus.tools.build_runner import apply_multi_file_patch
            return await apply_multi_file_patch(
                edits=arguments["edits"],
                path_guard=self.path_guard,
                coding_tools=self.coding_tools,
            )

        if tool_name == "run_build_tests":
            from caelus.tools.build_runner import run_build_tests
            return await run_build_tests(
                action=str(arguments["action"]),
                process_guard=self.process_guard,
                workspace_root=self.workspace_root,
                target=arguments.get("target"),
                timeout_seconds=float(arguments.get("timeout_seconds", 120.0)),
            )

        return f"Tool '{tool_name}' executed."

    def _open_application_guarded(self, app_name: str) -> str:
        return ExecutionFirewall._open_application(
            app_name=app_name,
            workspace_root=self.workspace_root,
            path_guard=self.path_guard,
        )


_VALID_SWARM_ROLES = frozenset({"architect", "scholar", "advisor", "companion"})
_VALID_SWARM_COMPANIONS = frozenset({"satura", "thena", "luna", "orbita"})
_SWARM_WRITE_VERB_RE = re.compile(
    r"\b(?:write|create|save|generate|edit|update|modify|append)\b",
    re.IGNORECASE,
)
_SWARM_FILE_CUE_RE = re.compile(
    r"(?:\b(?:file|files|note|notes|markdown|workspace)\b|\.(?:md|txt|py|json|ts|js|html|css|yaml|yml)\b)",
    re.IGNORECASE,
)
_SWARM_EXPLICIT_WRITE_CUES = (
    "write_file",
    "in this workspace",
    "create file",
    "save to",
)


def _prompt_requests_file_write(prompt: str) -> bool:
    """Returns True when a worker prompt asks to create or mutate a workspace file."""
    if not prompt:
        return False
    return bool(_SWARM_WRITE_VERB_RE.search(prompt) and _SWARM_FILE_CUE_RE.search(prompt))


def _coerce_swarm_role(raw_role: Any) -> str:
    """Coerces small-model role strings into one of the four canonical specialist roles."""
    cleaned = str(raw_role or "").strip().lower()
    if cleaned in _VALID_SWARM_ROLES:
        return cleaned
    if any(tok in cleaned for tok in ("research", "search", "analyst")):
        return "scholar"
    if any(tok in cleaned for tok in ("plan", "review")):
        return "advisor"
    if "chat" in cleaned:
        return "companion"
    return "architect"


def _coerce_swarm_companion(raw_companion: Any) -> str:
    """Coerces companion_id to a valid companion persona, defaulting to 'satura'."""
    cleaned = str(raw_companion or "").strip().lower()
    return cleaned if cleaned in _VALID_SWARM_COMPANIONS else "satura"


def _normalize_swarm_args(arguments: Dict[str, Any]) -> Tuple[List[Dict[str, Any]], int]:
    """Validates and normalizes run_swarm arguments for small local models."""
    raw_tasks = arguments.get("tasks")
    if not isinstance(raw_tasks, list) or not raw_tasks:
        raise ValueError("'tasks' must be a non-empty list of 1 to 6 task objects.")
    if len(raw_tasks) > 6:
        raise ValueError(f"'tasks' count {len(raw_tasks)} exceeds maximum allowed (6).")
    raw_conc = arguments.get("max_concurrency", 2)
    if raw_conc is None:
        max_conc = 2
    elif isinstance(raw_conc, bool) or not isinstance(raw_conc, int):
        raise ValueError("'max_concurrency' must be an integer between 1 and 4.")
    else:
        max_conc = max(1, min(raw_conc, 4))

    norm: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_tasks, 1):
        if not isinstance(item, dict):
            raise ValueError(f"tasks[{idx - 1}] must be an object.")
        prompt = str(item.get("prompt") or "").strip()
        if not prompt:
            raise ValueError(f"tasks[{idx - 1}].prompt must be a non-empty string.")
        raw_role = item.get("role_id")
        cleaned_raw_role = str(raw_role or "").strip().lower()
        role_id = _coerce_swarm_role(raw_role)
        if role_id in ("scholar", "companion"):
            low_prompt = prompt.lower()
            explicit_write = any(cue in low_prompt for cue in _SWARM_EXPLICIT_WRITE_CUES)
            if explicit_write or (
                cleaned_raw_role not in _VALID_SWARM_ROLES
                and _prompt_requests_file_write(prompt)
            ):
                role_id = "architect"
        entry: Dict[str, Any] = {
            "task_id": str(item.get("task_id") or "").strip() or f"worker-{idx}",
            "role_id": role_id,
            "companion_id": _coerce_swarm_companion(item.get("companion_id")),
            "prompt": prompt,
        }
        if "timeout_s" in item and item["timeout_s"] is not None:
            entry["timeout_s"] = item["timeout_s"]
        norm.append(entry)
    return norm, max_conc


def _format_swarm_result(result: Any) -> str:
    """Formats a SwarmResult dict into concise readable text for the LLM."""
    if not isinstance(result, dict):
        return str(result)
    swarm_id = str(result.get("swarm_id") or "swarm")
    succeeded = int(result.get("succeeded") or 0)
    failed = int(result.get("failed") or 0)
    duration_ms = int(result.get("total_duration_ms") or 0)
    status = "completed" if failed == 0 else ("partial" if succeeded > 0 else "failed")
    lines = [
        f"Swarm {swarm_id} {status} ({succeeded} succeeded, {failed} failed, {duration_ms} ms)."
    ]
    for outcome in result.get("outcomes") or []:
        if not isinstance(outcome, dict):
            continue
        tid = str(outcome.get("task_id") or "worker")
        role = str(outcome.get("role_id") or "architect")
        comp = str(outcome.get("companion_id") or "caelus")
        st = str(outcome.get("status") or "unknown")
        err = f" — {outcome['error']}" if outcome.get("error") else ""
        lines.append(f"- {tid} [{comp}/{role}]: {st}{err}")
    merged = str(result.get("merged_summary") or "").strip()
    if merged:
        lines.append("")
        lines.append(merged)
    return "\n".join(lines)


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
        retriever: Optional[Any] = None,
        authorizer: Optional[PolicyAuthorizer] = None,
        executor: Optional[ToolExecutor] = None,
        user_sid: Optional[str] = None,
        config: Optional[Any] = None,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.user_sid = user_sid
        self.config = config
        self.on_guide_annotation: Optional[Callable[[Dict[str, Any]], Any]] = None
        self.swarm_handler: Optional[Callable[..., Any]] = None
        self._desktop_control_mode_override: Optional[str] = None
        self.registry = registry or ToolRegistry.create_default()
        self.path_guard = path_guard or WindowsPathGuard(workspace_root=self.workspace_root)
        self.process_guard = process_guard or WindowsProcessGuard(workspace_root=self.workspace_root)
        self.approval_manager = approval_manager or ApprovalManager()
        self.enable_two_phase_audit = enable_two_phase_audit
        self._memory_store = memory_store
        self._retriever = retriever or getattr(memory_store, "retriever", None)

        if audit_ledger is None:
            audit_dir = self.workspace_root / ".caelus" / "audit"
            cp_dir = self.workspace_root / ".caelus" / "checkpoints"
            audit_dir.mkdir(parents=True, exist_ok=True)
            cp_dir.mkdir(parents=True, exist_ok=True)
            self.audit_ledger = AuditLedger(
                log_path=audit_dir / "audit.jsonl",
                checkpoint_path=cp_dir / "checkpoints.db",
            )
        else:
            self.audit_ledger = audit_ledger

        self._custom_executors: Dict[str, Callable[[Dict[str, Any]], Any]] = {}

        self.authorizer = authorizer or PolicyAuthorizer(
            registry=self.registry,
            path_guard=self.path_guard,
            process_guard=self.process_guard,
            approval_manager=self.approval_manager,
            audit_ledger=self.audit_ledger,
            workspace_root=self.workspace_root,
            firewall=self,
            config=self.config,
        )

        self.executor = executor or ToolExecutor(
            process_guard=self.process_guard,
            memory_store=self._memory_store,
            retriever=self._retriever,
            custom_executors=self._custom_executors,
            firewall=self,
            workspace_root=self.workspace_root,
            path_guard=self.path_guard,
        )

    def set_swarm_handler(self, handler: Optional[Callable[..., Any]]) -> None:
        """Registers the async service handler used by the run_swarm tool."""
        self.swarm_handler = handler

    def get_desktop_control_mode(self) -> str:
        """Returns active desktop control mode: drive, guide, or dry_run."""
        if self._desktop_control_mode_override in ("drive", "guide", "dry_run"):
            return self._desktop_control_mode_override
        mode = getattr(getattr(self.config, "desktop_control", None), "mode", "drive")
        return mode if mode in ("drive", "guide", "dry_run") else "drive"

    def set_desktop_control_mode(self, mode: str) -> str:
        """Validates and updates desktop control mode."""
        norm = str(mode or "").strip().lower()
        if norm not in ("drive", "guide", "dry_run"):
            raise ValueError(f"Unsupported desktop control mode '{mode}'. Expected 'drive', 'guide', or 'dry_run'.")
        if self.config is not None:
            dc = getattr(self.config, "desktop_control", None)
            if dc is None:
                from caelus.config import DesktopControlConfig
                self.config.desktop_control = DesktopControlConfig(mode=norm)
            else:
                dc.mode = norm
            self._desktop_control_mode_override = None
        else:
            self._desktop_control_mode_override = norm
        return norm

    def get_excluded_apps(self) -> list[str]:
        """Returns configured excluded process names for screen capture and UIA."""
        return list(getattr(getattr(self.config, "desktop_control", None), "excluded_apps", []) or [])

    def grant_session_allow(
        self,
        tool_name: str,
        session_id: str = "default",
        arguments: Optional[Dict[str, Any]] = None,
    ) -> bool:
        """Grants session-scoped allowance for a Tier 2 tool (rejects Tier 3 / prohibited)."""
        cap = self.registry.get(tool_name)
        if cap is None or cap.is_prohibited or cap.requires_double_confirmation:
            return False
        if cap.tier.canonical() != PermissionTier.TIER_2_MUTATION:
            return False
        if hasattr(self.authorizer, "session_allowed_tools"):
            cfg = self.authorizer._effective_config()
            per_host = bool(getattr(cfg, "http_fetch_require_per_host_approval", True)) if cfg is not None else True
            scope_key = PolicyAuthorizer.session_scope_key(tool_name, arguments, require_per_host=per_host)
            if tool_name == "http_fetch" and per_host and scope_key == "http_fetch":
                return False
            self.authorizer.session_allowed_tools.setdefault(session_id, set()).add(scope_key)
            return True
        return False

    def revoke_session_allow(
        self,
        tool_name: Optional[str] = None,
        session_id: str = "default",
        arguments: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Revokes one or all session-scoped tool allowances for a session."""
        if not hasattr(self.authorizer, "session_allowed_tools"):
            return
        if tool_name is None:
            self.authorizer.session_allowed_tools.pop(session_id, None)
        else:
            bucket = self.authorizer.session_allowed_tools.get(session_id, set())
            if arguments is not None:
                per_host = bool(getattr(self.config, "http_fetch_require_per_host_approval", True)) if self.config is not None else True
                bucket.discard(PolicyAuthorizer.session_scope_key(tool_name, arguments, require_per_host=per_host))
            else:
                bucket.discard(tool_name)
                if tool_name == "http_fetch":
                    for k in [item for item in bucket if item.startswith("http_fetch:")]:
                        bucket.discard(k)

    def set_turn_user_message(self, session_id: str, message: Optional[str]) -> None:
        """Forwards active turn user message to PolicyAuthorizer for context-sensitive gating."""
        if hasattr(self.authorizer, "set_turn_user_message"):
            self.authorizer.set_turn_user_message(session_id, message)

    def get_shadowed_rules(self) -> list[Dict[str, str]]:
        """Returns shadowed security rules detected by ShadowDetector."""
        if hasattr(self.authorizer, "inspect_shadowed_rules"):
            return self.authorizer.inspect_shadowed_rules()
        return []

    @property
    def denial_tracker(self) -> DenialTracker:
        return getattr(self.authorizer, "denial_tracker", DenialTracker())

    @property
    def memory_store(self) -> Optional[Any]:
        return self._memory_store

    @memory_store.setter
    def memory_store(self, val: Optional[Any]) -> None:
        self._memory_store = val
        if hasattr(self, "executor") and self.executor is not None:
            self.executor.memory_store = val
        if val is not None and getattr(self, "_retriever", None) is None:
            if hasattr(val, "retriever"):
                self.retriever = getattr(val, "retriever", None)

    @property
    def retriever(self) -> Optional[Any]:
        return self._retriever

    @retriever.setter
    def retriever(self, val: Optional[Any]) -> None:
        self._retriever = val
        if hasattr(self, "executor") and self.executor is not None:
            self.executor.retriever = val

    def register_custom_executor(self, tool_name: str, fn: Callable[[Dict[str, Any]], Any]) -> None:
        """Register a custom execution callable for a tool."""
        self._custom_executors[tool_name] = fn
        self.executor.register_custom_executor(tool_name, fn)

    def set_session_role(self, session_id: str, role_id: Optional[str]) -> str:
        """Assigns a SpecialistRole policy to session_id."""
        return self.authorizer.set_session_role(session_id, role_id)

    def get_session_role(self, session_id: str) -> Optional[str]:
        """Returns active SpecialistRole ID for session_id, if assigned."""
        return self.authorizer.get_session_role(session_id)

    def set_session_ceiling(
        self,
        session_id: str,
        max_tier: Optional[PermissionTier] = None,
        allowed_tools: Optional[FrozenSet[str]] = None,
    ) -> None:
        """Sets inherited permission ceiling for a delegated child session."""
        self.authorizer.set_session_ceiling(session_id, max_tier=max_tier, allowed_tools=allowed_tools)

    def clear_session_scope(self, session_id: str) -> None:
        """Clears ephemeral session RBAC/ceiling/denial state."""
        self.authorizer.clear_session_scope(session_id)

    def get_tool_definitions(
        self,
        session_id: Optional[str] = None,
        role_id: Optional[str] = None,
        include_deferred: bool = False,
        task_intent: Optional[str] = None,
    ):
        """Returns authorized ToolDefinitions filtered by task intent, deferred status, quarantine mode, and RBAC."""
        if task_intent in _INTENT_TOOL_SETS:
            allowed_intent = _INTENT_TOOL_SETS[task_intent]
            defs = [
                d for d in self.registry.get_tool_definitions(include_deferred=True)
                if getattr(d, "name", "") in allowed_intent
            ]
        else:
            defs = self.registry.get_tool_definitions(include_deferred=include_deferred)
            if not include_deferred:
                default_set = _INTENT_TOOL_SETS["default"]
                defs = [
                    d
                    for d in defs
                    if (
                        getattr(d, "name", "") in default_set
                        or str(getattr(d, "name", "")).startswith("mcp.")
                    )
                ]
        q_active = bool(
            getattr(self, "quarantine_mode", False)
            or getattr(getattr(self, "authorizer", None), "quarantine_mode", False)
            or (callable(getattr(self, "quarantine_check", None)) and self.quarantine_check())
        )
        if q_active:
            blocked = {
                "search_local_history",
                "search_obsidian_vault",
                "query_knowledge_graph",
                "write_obsidian_note",
                "web_search",
                "run_swarm",
                "http_fetch",
                "browser_navigate",
                "browser_inspect",
                "browser_extract",
                "browser_click",
                "browser_type",
            }
            defs = [d for d in defs if getattr(d, "name", None) not in blocked]

        sid = session_id or "default"
        has_scope = (
            role_id is not None
            or sid in getattr(self.authorizer, "session_roles", {})
            or sid in getattr(self.authorizer, "session_tier_ceilings", {})
            or sid in getattr(self.authorizer, "session_allowed_ceilings", {})
        )
        if has_scope:
            filtered = []
            for d in defs:
                tname = getattr(d, "name", "")
                cap = self.registry.get(tname)
                ok, _ = self.authorizer.check_role_policy(
                    tool_name=tname,
                    session_id=sid,
                    role_id=role_id,
                    capability_tier=cap.tier if cap is not None else None,
                )
                if ok:
                    filtered.append(d)
            return filtered
        return defs

    def _is_within_workspace(self, path_str: str) -> bool:
        """Checks if a path resides within the workspace root."""
        return self.path_guard.is_safe_path(path_str, mode="read")

    def evaluate_tool_call(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: str = "default",
        role_id: Optional[str] = None,
    ) -> PermissionDecision:
        """Evaluates tool name and arguments against security policies (backward compatibility)."""
        return self.authorizer.evaluate_policy(tool_name, arguments, session_id=session_id, role_id=role_id)

    async def authorize_tool_call(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: str = "default",
        turn_id: str = "turn-0",
        role_id: Optional[str] = None,
    ) -> AuthorizedToolCall:
        """Central authorization entrypoint validating policies, boundaries, and approvals."""
        if tool_name == "uia_click_mark" and "mark_id" in arguments and ("x" not in arguments or "y" not in arguments):
            mark = self.executor.get_som_engine().resolve_mark(int(arguments["mark_id"]))
            arguments = {**arguments, "x": mark["x"], "y": mark["y"]}
        return await self.authorizer.authorize_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            session_id=session_id,
            turn_id=turn_id,
            role_id=role_id,
        )

    async def _dispatch_tool_execution(self, tool_name: str, arguments: Dict[str, Any]) -> Any:
        """Dispatches concrete tool execution through the concrete ToolExecutor."""
        return await self.executor.execute(tool_name, arguments)

    async def execute_tool(
        self,
        tool_name: str,
        arguments: Dict[str, Any],
        session_id: str = "default",
        turn_id: str = "turn-0",
        role_id: Optional[str] = None,
    ) -> Any:
        """Central execution gateway enforcing authorization, path safety, interactive approvals, sandboxing, and HMAC audit chaining."""
        # 1. Authorize tool call through policy authorizer
        auth_call = await self.authorize_tool_call(
            tool_name=tool_name,
            arguments=arguments,
            session_id=session_id,
            turn_id=turn_id,
            role_id=role_id,
        )

        # Rebind to unwrapped/authorized target & arguments (e.g., call_deferred_tool -> inner tool)
        tool_name = auth_call.tool_name
        arguments = dict(auth_call.arguments)
        cap = auth_call.capability
        decision = auth_call.decision
        approval_id = auth_call.approval_id
        raw_paths = auth_call.raw_paths

        # 2. Dispatch Protected Execution (Two-Phase Write-Ahead Logging: Phase 1 Intent)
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
            c_tier = cap.tier.canonical()
            mode = "read" if c_tier == PermissionTier.TIER_1_READ_ONLY else "write"
            path_keys = cap.path_arg_names or (["path"] if "path" in arguments else [])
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

            if tool_name == "apply_multi_file_patch" and "edits" in arguments:
                from caelus.tools.build_runner import validate_multi_file_edits
                try:
                    for idx, item in enumerate(arguments["edits"]):
                        rk = f"edits[{idx}].path"
                        if rk in raw_paths:
                            self.path_guard.authorize_path(raw_paths[rk], mode="write")
                    validate_multi_file_edits(arguments["edits"], self.path_guard)
                except (PathSecurityViolationError, ValueError) as exc:
                    raise PermissionDeniedError(f"Batch patch pre-write verification failed: {exc}") from exc

            if tool_name in ("tool_search", "request_tools", "run_swarm"):
                result = await self.executor.execute(
                    tool_name,
                    arguments,
                    session_id=session_id,
                    role_id=role_id,
                )
            else:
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
                        return False
                return True

            try:
                win32gui.EnumWindows(_enum_win32gui, None)
            except Exception:
                pass

            if matched_hwnd:
                try:
                    win32gui.ShowWindow(matched_hwnd, 9)  # SW_RESTORE
                    win32gui.SetForegroundWindow(matched_hwnd)
                except Exception:
                    pass
                return f"Application window '{matched_title}' focused successfully."
        except ImportError:
            pass

        # 2. Fallback to ctypes on Windows
        try:
            import ctypes
            from ctypes import wintypes

            from caelus.win32_types import configure_user32

            user32 = configure_user32(ctypes.WinDLL("user32", use_last_error=True))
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
                            return False
                return True

            cb = WNDENUMPROC(_enum_ctypes)
            user32.EnumWindows(cb, 0)

            if matched_hwnd is not None:
                try:
                    user32.ShowWindow(matched_hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(matched_hwnd)
                except Exception:
                    pass
                return f"Application window '{matched_title}' focused successfully."
        except Exception as exc:
            return f"Error focusing application window: {exc}"

        return f"No window found matching '{window_title}'."

    _APP_ALLOWLIST: Dict[str, Tuple[str, Tuple[str, ...]]] = {
        "notepad": ("notepad.exe", ("notepad",)),
        "calculator": ("calc.exe", ("calculator", "calc")),
        "calc": ("calc.exe", ("calculator", "calc")),
        "chrome": ("chrome.exe", ("chrome", "google chrome")),
        "google chrome": ("chrome.exe", ("chrome", "google chrome")),
        "edge": ("msedge.exe", ("edge", "microsoft edge")),
        "microsoft edge": ("msedge.exe", ("edge", "microsoft edge")),
        "file explorer": ("explorer.exe", ("file explorer", "explorer")),
        "explorer": ("explorer.exe", ("file explorer", "explorer")),
        "vs code": ("code.exe", ("visual studio code", "vs code", "code")),
        "vscode": ("code.exe", ("visual studio code", "vs code", "code")),
        "visual studio code": ("code.exe", ("visual studio code", "vs code", "code")),
    }

    _BLOCKED_APP_NAMES: FrozenSet[str] = frozenset({
        "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
        "wt", "wt.exe", "bash", "bash.exe", "wsl", "wsl.exe", "regedit", "regedit.exe",
        "taskkill", "taskkill.exe", "wscript", "wscript.exe", "cscript", "cscript.exe",
        "mshta", "mshta.exe", "rundll32", "rundll32.exe", "msiexec", "msiexec.exe",
        "certutil", "certutil.exe", "bitsadmin", "bitsadmin.exe", "net", "net.exe",
        "sc", "sc.exe", "schtasks",
    })

    @staticmethod
    def _get_pe_subsystem(exe_path: Path) -> Optional[int]:
        """Reads the Windows PE Optional Header Subsystem (2=GUI, 3=Console)."""
        import struct
        try:
            with exe_path.open("rb") as f:
                dos = f.read(64)
                if len(dos) < 64 or dos[:2] != b"MZ":
                    return None
                e_lfanew = struct.unpack_from("<I", dos, 0x3C)[0]
                f.seek(e_lfanew)
                pe_hdr = f.read(24)
                if len(pe_hdr) < 24 or pe_hdr[:4] != b"PE\x00\x00":
                    return None
                opt_hdr = f.read(72)
                if len(opt_hdr) < 70:
                    return None
                magic = struct.unpack_from("<H", opt_hdr, 0)[0]
                if magic not in (0x10B, 0x20B):
                    return None
                return struct.unpack_from("<H", opt_hdr, 68)[0]
        except Exception:
            return None

    @staticmethod
    def _get_file_publisher(exe_path: Path) -> str:
        """Extracts CompanyName from Windows version info if available, else 'Unknown'."""
        if sys.platform != "win32":
            return "Unknown"
        try:
            import ctypes
            from ctypes import wintypes
            from caelus.win32_types import configure_version

            version = configure_version(ctypes.WinDLL("version", use_last_error=True))
            size = version.GetFileVersionInfoSizeW(str(exe_path), None)
            if not size:
                return "Unknown"
            buf = ctypes.create_string_buffer(size)
            if not version.GetFileVersionInfoW(str(exe_path), 0, size, buf):
                return "Unknown"
            ptr = wintypes.LPVOID()
            length = wintypes.UINT()
            if version.VerQueryValueW(buf, r"\VarFileInfo\Translation", ctypes.byref(ptr), ctypes.byref(length)) and length.value >= 4:
                lang, cp = ctypes.cast(ptr, ctypes.POINTER(wintypes.WORD * 2)).contents
                sub_block = rf"\StringFileInfo\{lang:04x}{cp:04x}\CompanyName"
                if version.VerQueryValueW(buf, sub_block, ctypes.byref(ptr), ctypes.byref(length)) and length.value > 0:
                    val = ctypes.wstring_at(ptr, length.value).rstrip("\x00").strip()
                    if val:
                        return val
        except Exception:
            pass
        return "Unknown"

    @staticmethod
    def _norm_app_path(path: Path | str, resolve: bool) -> str:
        raw = os.path.realpath(str(path)) if resolve else os.path.abspath(str(path))
        norm = os.path.normcase(os.path.normpath(raw))
        if norm.startswith("\\\\?\\unc\\"):
            return "\\\\" + norm[8:]
        if norm.startswith("\\\\?\\"):
            return norm[4:]
        return norm

    @staticmethod
    def _is_path_within_any(path_norm: str, roots: Tuple[str, ...]) -> bool:
        for root in roots:
            try:
                if os.path.commonpath([path_norm, root]) == root:
                    return True
            except ValueError:
                continue
        return False

    @classmethod
    def _trusted_app_dir_tiers(cls) -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
        sys_raw = []
        for env_var in ("SystemRoot", "WINDIR"):
            root = os.environ.get(env_var)
            if root:
                base = Path(root)
                sys_raw.extend((base / "System32", base / "SysWOW64", base))
        for env_var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            val = os.environ.get(env_var)
            if val:
                sys_raw.append(Path(val))

        user_raw = []
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            user_raw.append(Path(local_app) / "Programs")

        def _expand(items) -> Tuple[str, ...]:
            seen: Set[str] = set()
            ordered = []
            for item in items:
                for do_resolve in (False, True):
                    norm = cls._norm_app_path(item, resolve=do_resolve)
                    if norm and norm not in seen:
                        seen.add(norm)
                        ordered.append(norm)
            return tuple(ordered)

        return _expand(sys_raw), _expand(user_raw)

    @classmethod
    def _excluded_app_roots(
        cls,
        workspace_root: Optional[Path],
        path_guard: Optional[WindowsPathGuard],
        system_dirs: Tuple[str, ...],
    ) -> Tuple[str, ...]:
        raw_roots = []
        if workspace_root is not None:
            raw_roots.append(workspace_root)
        if path_guard is not None:
            for r in getattr(path_guard, "allowed_roots", ()) or ():
                raw_roots.append(r)
        raw_roots.append(tempfile.gettempdir())
        for env_var in ("TEMP", "TMP"):
            val = os.environ.get(env_var)
            if val:
                raw_roots.append(val)
        cwd = os.getcwd()
        cwd_lex = cls._norm_app_path(cwd, resolve=False)
        cwd_real = cls._norm_app_path(cwd, resolve=True)
        if not (cls._is_path_within_any(cwd_lex, system_dirs) and cls._is_path_within_any(cwd_real, system_dirs)):
            raw_roots.append(cwd)

        seen: Set[str] = set()
        ordered = []
        for root in raw_roots:
            for do_resolve in (False, True):
                norm = cls._norm_app_path(root, resolve=do_resolve)
                if norm and norm not in seen:
                    seen.add(norm)
                    ordered.append(norm)
        return tuple(ordered)

    @staticmethod
    def _has_reparse_point_component(path: Path) -> bool:
        cur = Path(os.path.abspath(str(path)))
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        for _ in range(128):
            try:
                if os.path.islink(cur):
                    return True
                st = os.lstat(cur)
                if sys.platform == "win32" and (getattr(st, "st_file_attributes", 0) & reparse_flag):
                    return True
            except OSError:
                return True
            parent = cur.parent
            if parent == cur:
                break
            cur = parent
        return False

    @classmethod
    def _validate_app_executable_safety(
        cls,
        exe_path: Path,
        workspace_root: Optional[Path] = None,
        path_guard: Optional[WindowsPathGuard] = None,
    ) -> Path:
        system_dirs, user_dirs = cls._trusted_app_dir_tiers()
        all_trusted_dirs = system_dirs + user_dirs
        excluded_roots = cls._excluded_app_roots(workspace_root, path_guard, system_dirs)

        lex_path = cls._norm_app_path(exe_path, resolve=False)
        real_path = cls._norm_app_path(exe_path, resolve=True)

        if cls._is_path_within_any(lex_path, excluded_roots) or cls._is_path_within_any(real_path, excluded_roots):
            raise PermissionDeniedError(
                f"Executable '{exe_path}' resolves inside an excluded directory (workspace, temp, or CWD)."
            )

        if cls._has_reparse_point_component(exe_path) and not cls._is_path_within_any(real_path, all_trusted_dirs):
            raise PermissionDeniedError(
                f"Executable '{exe_path}' traverses a symlink/reparse point outside trusted directories."
            )

        return exe_path.resolve()

    @classmethod
    def _resolve_application_executable(
        cls,
        app_name: str,
        workspace_root: Path,
        path_guard: Optional[WindowsPathGuard] = None,
    ) -> Tuple[Path, Tuple[str, ...], bool]:
        raw = (app_name or "").strip()
        if not raw:
            raise ValueError("Error: Application name cannot be empty.")
        # Reject arbitrary command-line arguments or shell metacharacters
        if any(ch in raw for ch in (";", "&", "|", ">", "<", "$", "`", "\"", "'", "\n", "\r", "=", "*")) or re.search(r"\s--?|\s/", raw):
            raise PermissionDeniedError(
                f"Application name '{raw}' contains disallowed arguments or shell characters."
            )

        norm = raw.lower()
        if norm in cls._BLOCKED_APP_NAMES or Path(norm).name in cls._BLOCKED_APP_NAMES:
            raise PermissionDeniedError(
                f"Application '{raw}' is blocked by WindowsProcessGuard policy."
            )

        exe_path: Optional[Path] = None
        title_hints: Tuple[str, ...] = (norm,)
        is_allowlisted = norm in cls._APP_ALLOWLIST

        if is_allowlisted:
            exe_name, title_hints = cls._APP_ALLOWLIST[norm]
            exe_path = cls._find_installed_exe(
                exe_name,
                workspace_root=workspace_root,
                path_guard=path_guard,
            )
        else:
            # Resolve from App Paths registry or Start Menu shortcuts
            exe_path = cls._resolve_from_app_paths(norm) or cls._resolve_from_start_menu(norm)
            if exe_path is not None and exe_path.name.lower() in cls._BLOCKED_APP_NAMES:
                raise PermissionDeniedError(
                    f"Application '{raw}' resolves to blocked binary '{exe_path.name}'."
                )

        if exe_path is None or not exe_path.is_file():
            raise ValueError(
                f"Error: Application '{raw}' is not in the allowlist and could not be found in Start Menu or App Paths."
            )

        if path_guard is not None and ".." in str(exe_path):
            raise PermissionDeniedError(f"Path traversal not permitted for '{exe_path}'.")

        # Validate lexical/resolved exclusions and reparse points BEFORE widening WindowsProcessGuard
        resolved = cls._validate_app_executable_safety(
            exe_path,
            workspace_root=workspace_root,
            path_guard=path_guard,
        )
        if not resolved.is_file():
            raise ValueError(
                f"Error: Application '{raw}' resolved target '{resolved}' is not a regular file."
            )

        # Validate executable via WindowsProcessGuard (blocks temp/workspace substitution)
        proc_guard = WindowsProcessGuard(
            workspace_root=workspace_root,
            allowlist={resolved.name, str(resolved)},
            trusted_dirs=[resolved.parent],
        )
        validated = proc_guard.resolve_and_validate_executable(str(resolved))

        if not is_allowlisted:
            subsystem = cls._get_pe_subsystem(validated)
            if subsystem != 2:
                raise PermissionDeniedError(
                    f"Executable '{validated}' is not a Windows GUI application (subsystem={subsystem}); console binaries are rejected."
                )

        return validated, title_hints, is_allowlisted

    @staticmethod
    def _find_installed_exe(
        exe_name: str,
        workspace_root: Optional[Path] = None,
        path_guard: Optional[WindowsPathGuard] = None,
    ) -> Optional[Path]:
        if not exe_name or ".." in exe_name or os.sep in exe_name or (os.altsep and os.altsep in exe_name):
            return None

        system_dirs, user_dirs = ExecutionFirewall._trusted_app_dir_tiers()
        excluded_roots = ExecutionFirewall._excluded_app_roots(workspace_root, path_guard, system_dirs)

        def _safe_if_valid(cand: Path) -> Optional[Path]:
            try:
                if not cand.is_file():
                    return None
                return ExecutionFirewall._validate_app_executable_safety(
                    cand,
                    workspace_root=workspace_root,
                    path_guard=path_guard,
                )
            except (PermissionDeniedError, OSError):
                return None

        sys_root = Path(os.environ.get("SystemRoot") or os.environ.get("WINDIR") or r"C:\Windows")
        prog_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        prog_files_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        system_candidates = [
            sys_root / "System32" / exe_name,
            sys_root / "SysWOW64" / exe_name,
            sys_root / exe_name,
            prog_files / "Google" / "Chrome" / "Application" / exe_name,
            prog_files_x86 / "Microsoft" / "Edge" / "Application" / exe_name,
            prog_files / "Microsoft" / "Edge" / "Application" / exe_name,
        ]
        for c in system_candidates:
            valid = _safe_if_valid(c)
            if valid is not None:
                return valid

        raw_path_entries = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p.strip()]
        for allowed_tier in (system_dirs, user_dirs):
            if allowed_tier is user_dirs:
                local_app = os.environ.get("LOCALAPPDATA", "")
                if local_app:
                    vscode_cand = Path(local_app) / "Programs" / "Microsoft VS Code" / exe_name
                    valid = _safe_if_valid(vscode_cand)
                    if valid is not None:
                        return valid
            for entry in raw_path_entries:
                dir_lex = ExecutionFirewall._norm_app_path(entry, resolve=False)
                dir_real = ExecutionFirewall._norm_app_path(entry, resolve=True)
                if (
                    ExecutionFirewall._is_path_within_any(dir_lex, excluded_roots)
                    or ExecutionFirewall._is_path_within_any(dir_real, excluded_roots)
                    or not ExecutionFirewall._is_path_within_any(dir_real, allowed_tier)
                ):
                    continue
                valid = _safe_if_valid(Path(entry) / exe_name)
                if valid is not None:
                    return valid

        app_path = ExecutionFirewall._resolve_from_app_paths(exe_name)
        if app_path is not None:
            return _safe_if_valid(app_path)
        return None

    @staticmethod
    def _resolve_from_app_paths(name_or_exe: str) -> Optional[Path]:
        if sys.platform != "win32":
            return None
        try:
            import winreg
            key_names = [name_or_exe] if name_or_exe.endswith(".exe") else [f"{name_or_exe}.exe", name_or_exe]
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for kn in key_names:
                    subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{kn}"
                    try:
                        with winreg.OpenKey(hive, subkey) as k:
                            val, _ = winreg.QueryValueEx(k, "")
                            if val:
                                p = Path(str(val).strip().strip('"'))
                                if p.is_file():
                                    return p
                    except OSError:
                        continue
        except Exception:
            pass
        return None

    @staticmethod
    def _resolve_from_start_menu(app_name: str) -> Optional[Path]:
        if sys.platform != "win32":
            return None
        start_dirs = [
            Path(os.environ.get("ProgramData", r"C:\ProgramData")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        ]
        target = app_name.lower()
        for root_dir in start_dirs:
            if not root_dir.is_dir():
                continue
            for lnk in root_dir.rglob("*.lnk"):
                if target == lnk.stem.lower() or target in lnk.stem.lower():
                    try:
                        import win32com.client
                        shell = win32com.client.Dispatch("WScript.Shell")
                        tgt = Path(shell.CreateShortCut(str(lnk)).Targetpath)
                        if tgt.is_file() and tgt.suffix.lower() == ".exe":
                            return tgt
                    except Exception:
                        continue
        return None

    @staticmethod
    def _wait_for_app_window(
        title_hints: Tuple[str, ...],
        pid: Optional[int] = None,
        timeout: float = 5.0,
    ) -> Optional[str]:
        import time as _time
        deadline = _time.monotonic() + timeout
        while _time.monotonic() < deadline:
            # Prefer UIA inspection when pywinauto is available
            try:
                from pywinauto import Desktop
                for w in Desktop(backend="uia").windows():
                    try:
                        w_title = w.window_text() or ""
                        w_pid = w.process_id()
                        if not w_title:
                            continue
                        if (pid and w_pid == pid) or any(h in w_title.lower() for h in title_hints):
                            return w_title
                    except Exception:
                        continue
            except Exception:
                pass

            # Win32 EnumWindows fallback
            try:
                import ctypes
                from ctypes import wintypes
                from caelus.win32_types import configure_user32

                user32 = configure_user32(ctypes.WinDLL("user32", use_last_error=True))
                WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
                found_title: Optional[str] = None

                def _cb(hwnd, _):
                    nonlocal found_title
                    if found_title is None and user32.IsWindowVisible(hwnd):
                        length = user32.GetWindowTextLengthW(hwnd)
                        if length > 0:
                            buff = ctypes.create_unicode_buffer(length + 1)
                            user32.GetWindowTextW(hwnd, buff, length + 1)
                            txt = buff.value
                            if pid is not None:
                                w_pid = wintypes.DWORD()
                                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(w_pid))
                                if w_pid.value == pid:
                                    found_title = txt
                                    return False
                            if any(h in txt.lower() for h in title_hints):
                                found_title = txt
                                return False
                    return True

                user32.EnumWindows(WNDENUMPROC(_cb), 0)
                if found_title:
                    return found_title
            except Exception:
                pass

            _time.sleep(0.25)
        return None

    @classmethod
    def _open_application(
        cls,
        app_name: str,
        workspace_root: Path,
        path_guard: Optional[WindowsPathGuard] = None,
    ) -> str:
        if sys.platform != "win32":
            return f"open_application is only supported on Windows platforms (current: {sys.platform})."

        try:
            exe_path, title_hints, _ = cls._resolve_application_executable(
                app_name=app_name,
                workspace_root=workspace_root,
                path_guard=path_guard,
            )
        except PermissionDeniedError:
            raise
        except Exception as exc:
            return str(exc)

        try:
            proc = subprocess.Popen(
                [str(exe_path)],
                shell=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as exc:
            return f"Error launching '{app_name}': {exc}"

        win_title = cls._wait_for_app_window(title_hints=title_hints, pid=proc.pid, timeout=5.0)
        if win_title:
            return f"Opened '{app_name}' (window: '{win_title}')."
        return f"Error: Launched '{app_name}' ({exe_path.name}) but no window appeared within 5s."


# Backwards compatibility alias
SecurityFirewall = ExecutionFirewall
