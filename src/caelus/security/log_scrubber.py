"""Centralized Security Log Scrubber preventing secret and credential persistence in logs (WP-2.2.7 / SEC-P1-01)."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple, Union

# Compiled regular expressions for scrubbing sensitive credentials and cryptographic keys
SECRET_SCRUB_PATTERNS: List[Tuple[re.Pattern, str]] = [
    # 1. API Keys & LLM tokens (OpenAI, OpenRouter, Anthropic, Gemini)
    (re.compile(r"sk-[a-zA-Z0-9_\-]{16,}", re.IGNORECASE), "[REDACTED_API_KEY]"),
    # 2. GitHub Personal Access Tokens
    (re.compile(r"gh[pousr]_[a-zA-Z0-9]{36}", re.IGNORECASE), "[REDACTED_GH_TOKEN]"),
    # 3. HTTP Authorization Bearer Tokens
    (re.compile(r"Bearer\s+[a-zA-Z0-9_\-\.]{16,}", re.IGNORECASE), "Bearer [REDACTED_BEARER_TOKEN]"),
    # 4. Cryptographic Private Key Blocks (RSA, EC, OpenSSH, PKCS8)
    (
        re.compile(r"-----BEGIN [A-Z ]+ PRIVATE KEY-----[\s\S]*?-----END [A-Z ]+ PRIVATE KEY-----"),
        "[REDACTED_PRIVATE_KEY_BLOCK]",
    ),
    # 5. AWS Access Key IDs
    (re.compile(r"\b(?:AKIA|ABIA|ACCA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    # 5b. Telegram Bot API Tokens
    (re.compile(r"\b(?:bot)?\d{6,}:[A-Za-z0-9_-]{20,}\b"), "[REDACTED_TELEGRAM_BOT_TOKEN]"),
    # 5c. Gemini API Keys
    (re.compile(r"\bAIzaSy[0-9A-Za-z_-]{33}\b"), "[REDACTED_GEMINI_KEY]"),
    # 5d. NVIDIA NIM API Keys
    (re.compile(r"\bnvapi-[0-9A-Za-z_-]{20,}\b"), "[REDACTED_NVIDIA_KEY]"),
    # 5e. GitHub Fine-Grained Personal Access Tokens
    (re.compile(r"\bgithub_pat_[0-9A-Za-z_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    # 5f. Slack Tokens
    (re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    # 5g. JSON Web Tokens (JWT)
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"), "[REDACTED_JWT]"),
    # 6. Key-Value & JSON credential assignments in logs (quoted multi-word with escapes or unquoted, including prefixed keys & URL params)
    (
        re.compile(
            r"(?i)([A-Za-z0-9_.-]*(?:api[_-]?key|secret|token|password|passwd|passphrase|auth|signature|sig|sas|key|code)[\"']?[ \t]*[:=][ \t]*)(?:\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[^\s'\",;&}]+)"
        ),
        r"\1'[REDACTED_SECRET]'",
    ),
]


def scrub_secrets_from_string(text: str) -> str:
    """Applies all secret scrubbing patterns to a string, replacing sensitive data with redaction tags."""
    if not text or not isinstance(text, str):
        return text
    scrubbed = text
    for pattern, replacement in SECRET_SCRUB_PATTERNS:
        scrubbed = pattern.sub(replacement, scrubbed)
    return scrubbed


def scrub_secrets_recursive(data: Any) -> Any:
    """Recursively traverses dictionaries, lists, and strings to sanitize sensitive values."""
    if isinstance(data, str):
        return scrub_secrets_from_string(data)
    elif isinstance(data, dict):
        sanitized = {}
        for k, v in data.items():
            k_lower = str(k).lower()
            if any(sec in k_lower for sec in ("key", "secret", "token", "password", "passwd", "passphrase", "auth", "credential", "sig", "sas")):
                sanitized[k] = "[REDACTED_SECRET]"
            else:
                sanitized[k] = scrub_secrets_recursive(v)
        return sanitized
    elif isinstance(data, (list, tuple)):
        scrubbed_list = [scrub_secrets_recursive(item) for item in data]
        return tuple(scrubbed_list) if isinstance(data, tuple) else scrubbed_list
    return data


class LogSecretScrubber(logging.Filter):
    """Deterministic logging filter attached to loggers and handlers to scrub credentials before writing."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Sanitizes record.msg and record.args in-place without breaking %-formatting."""
        try:
            if record.args:
                if isinstance(record.args, dict):
                    record.args = scrub_secrets_recursive(record.args)
                elif isinstance(record.args, tuple):
                    record.args = tuple(
                        scrub_secrets_from_string(a) if isinstance(a, str) else scrub_secrets_recursive(a)
                        for a in record.args
                    )
                formatted = record.getMessage()
                record.msg = scrub_secrets_from_string(formatted)
                record.args = None
            elif isinstance(record.msg, str):
                record.msg = scrub_secrets_from_string(record.msg)
            elif record.msg is not None:
                record.msg = scrub_secrets_recursive(record.msg)
        except Exception:
            # Never let a scrubbing error crash logging; fail closed by redacting
            record.msg = "[REDACTED_UNPARSED_LOG_RECORD]"
            record.args = None
        return True


def attach_scrubber_to_logger(target_logger: Optional[logging.Logger] = None) -> LogSecretScrubber:
    """Attaches LogSecretScrubber to the target logger and all its existing handlers."""
    logger_to_patch = target_logger or logging.getLogger()
    scrubber = LogSecretScrubber()

    # Add to logger filters
    if not any(isinstance(f, LogSecretScrubber) for f in logger_to_patch.filters):
        logger_to_patch.addFilter(scrubber)

    # Add to existing handler filters
    for handler in logger_to_patch.handlers:
        if not any(isinstance(f, LogSecretScrubber) for f in handler.filters):
            handler.addFilter(scrubber)

    return scrubber


def configure_centralized_logging(
    log_dir: Optional[Union[str, Path]] = None,
    log_filename: str = "caelus.log",
    max_bytes: int = 10 * 1024 * 1024,  # 10 MB per file
    backup_count: int = 5,
    level: int = logging.INFO,
    attach_console: bool = True,
) -> Tuple[logging.Logger, RotatingFileHandler]:
    """Configures centralized rotating disk logging writing to ~/.caelus/logs/caelus.log with guaranteed secret scrubbing."""
    if log_dir is None:
        base_dir = Path.home() / ".caelus" / "logs"
    else:
        base_dir = Path(log_dir)

    base_dir.mkdir(parents=True, exist_ok=True)
    log_file_path = base_dir / log_filename

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    scrubber = LogSecretScrubber()

    # Formatter: timestamp, logger name, level, message
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] [%(name)s]: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # Rotating file handler
    file_handler = RotatingFileHandler(
        filename=str(log_file_path),
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)
    file_handler.addFilter(scrubber)

    # Check if handler already attached to avoid duplicates
    existing_paths = [
        getattr(h, "baseFilename", None)
        for h in root_logger.handlers
        if isinstance(h, RotatingFileHandler)
    ]
    if str(log_file_path.resolve()) not in [str(Path(p).resolve()) for p in existing_paths if p]:
        root_logger.addHandler(file_handler)

    # Ensure root logger has the scrubber
    if not any(isinstance(f, LogSecretScrubber) for f in root_logger.filters):
        root_logger.addFilter(scrubber)

    # Also scrub console handlers if present
    for h in root_logger.handlers:
        if not any(isinstance(f, LogSecretScrubber) for f in h.filters):
            h.addFilter(scrubber)

    return root_logger, file_handler
