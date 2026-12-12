"""Dangerous command & interpreter-escape pattern detector."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple


@dataclass(frozen=True)
class DangerousPatternMatch:
    """Matched dangerous command/interpreter escape pattern."""
    pattern_name: str
    reason: str
    command: str


_DANGEROUS_PATTERNS: Tuple[Tuple[str, re.Pattern[str], str], ...] = (
    (
        "encoded_powershell",
        re.compile(r"(?:^|\s)-(?:e|en|enc|enco|encodedcommand)\b", re.IGNORECASE),
        "Encoded PowerShell command bypasses static command inspection.",
    ),
    (
        "dynamic_eval_iex",
        re.compile(r"\b(?:Invoke-Expression|iex)\b", re.IGNORECASE),
        "Dynamic expression evaluation (Invoke-Expression/iex) is prohibited.",
    ),
    (
        "interpreter_escape",
        re.compile(
            r"(?:^|[;&|]\s*|\s)(?:python|python3|py|node|deno|bun|bash|sh|zsh|cmd(?:\.exe)?|pwsh(?:\.exe)?|powershell(?:\.exe)?)\s+(?:-c|-e|--eval|-Command|-File)\b",
            re.IGNORECASE,
        ),
        "Inline interpreter/shell wrapper execution is blocked to prevent policy bypass.",
    ),
    (
        "package_runner_escape",
        re.compile(r"\b(?:npx|bunx|pnpx|pipx|npm\s+run|yarn\s+run|pnpm\s+run)\b", re.IGNORECASE),
        "Package-script runner escape is blocked.",
    ),
    (
        "remote_shell_or_pipe_exec",
        re.compile(r"\bssh\b|\b(?:curl|wget|irm|Invoke-RestMethod|Invoke-WebRequest)\b.*\|\s*(?:sh|bash|iex|pwsh|powershell)", re.IGNORECASE),
        "Remote shell or download-and-execute pipe is prohibited.",
    ),
    (
        "destructive_disk_or_format",
        re.compile(r"\b(?:format|diskpart|bcdedit|vssadmin\s+delete|rm\s+-rf\s+/)\b", re.IGNORECASE),
        "Destructive system/disk command is prohibited.",
    ),
)


def check_dangerous_command(command: str) -> Optional[DangerousPatternMatch]:
    """Inspects a shell/command string for interpreter escapes or dangerous patterns."""
    if not command or not isinstance(command, str):
        return None
    normalized = " ".join(command.strip().split())
    for name, regex, reason in _DANGEROUS_PATTERNS:
        if regex.search(normalized):
            return DangerousPatternMatch(pattern_name=name, reason=reason, command=normalized)
    return None
