"""Cloud Egress Data-Loss Prevention (DLP) guard for private Obsidian vault and memory data."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from pydantic import BaseModel, Field

from caelus.protocols import PermissionDeniedError
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.types import ChatMessage

_PRIVATE_RETRIEVED_LINE_RE = re.compile(
    r"^\s*-\s*\[(?:obsidian_note|private|personal_vault)\b[^\]]*\].*$",
    re.IGNORECASE,
)
_CAVEAT_LINE_RE = re.compile(r"^\s*<system-reminder>.*</system-reminder>\s*$", re.IGNORECASE)
_PRIVATE_ENVELOPE_RE = re.compile(
    r'(<retrieved_context\b[^>]*>)(.*?)(</retrieved_context>)',
    re.IGNORECASE | re.DOTALL,
)
_PRIVATE_TAG_RE = re.compile(r'egress\s*=\s*["\']private["\']', re.IGNORECASE)


class CloudEgressBlockedError(PermissionDeniedError):
    """Raised when fail-closed DLP prevents transmitting private vault content to cloud providers."""


class EgressDLPResult(BaseModel):
    """Outcome of CloudEgressDLP inspection and filtering."""

    sanitized_messages: List[ChatMessage]
    redacted_count: int = Field(default=0)
    blocked_private_vault: bool = Field(default=False)
    reasons: List[str] = Field(default_factory=list)


class CloudEgressDLP:
    """Inspects outbound cloud LLM messages to scrub secrets and prevent silent private-vault leaks."""

    REDACTED_VAULT_PLACEHOLDER = "[REDACTED: private Obsidian/local memory omitted by Cloud Egress DLP]"

    @staticmethod
    def _filter_retrieved_block(inner: str) -> Tuple[str, int]:
        lines = inner.splitlines()
        kept: List[str] = []
        redacted = 0
        skip_next_caveat = False
        for line in lines:
            if _PRIVATE_RETRIEVED_LINE_RE.match(line):
                redacted += 1
                skip_next_caveat = True
                continue
            if skip_next_caveat and _CAVEAT_LINE_RE.match(line):
                skip_next_caveat = False
                continue
            skip_next_caveat = False
            kept.append(line)
        if redacted:
            kept.append(f"- [redacted] {CloudEgressDLP.REDACTED_VAULT_PLACEHOLDER}")
        return "\n".join(kept), redacted

    def filter_messages(
        self,
        messages: List[ChatMessage],
        allow_cloud_vault: bool = False,
        strict_block: bool = False,
    ) -> EgressDLPResult:
        """Filters and scrubs outbound messages before cloud inference.

        - Always scrubs credentials/API keys via `scrub_secrets_from_string`.
        - When `allow_cloud_vault` is False:
          - If `strict_block=True` and private vault content is present, raises `CloudEgressBlockedError`.
          - Otherwise strips `[obsidian_note]` / `[private]` retrieved memory lines and `egress="private"` envelopes.
        """
        sanitized: List[ChatMessage] = []
        total_redacted = 0
        reasons: List[str] = []

        for msg in messages:
            cloned = msg.model_copy(deep=True)
            if isinstance(cloned.content, str):
                text = scrub_secrets_from_string(cloned.content)
                if not allow_cloud_vault:
                    if _PRIVATE_TAG_RE.search(text):
                        if strict_block:
                            raise CloudEgressBlockedError(
                                "Cloud egress blocked: message contains private vault envelope without allow_cloud_vault consent."
                            )
                        text = _PRIVATE_ENVELOPE_RE.sub(
                            lambda m: f"{m.group(1)}\n{self.REDACTED_VAULT_PLACEHOLDER}\n{m.group(3)}",
                            text,
                        )
                        total_redacted += 1
                        reasons.append("private_envelope_redacted")

                    def _replace_block(match: re.Match[str]) -> str:
                        nonlocal total_redacted
                        filtered_inner, count = self._filter_retrieved_block(match.group(2))
                        if count > 0:
                            if strict_block:
                                raise CloudEgressBlockedError(
                                    "Cloud egress blocked: private Obsidian/vault memory cannot be sent to cloud without allow_cloud_vault consent."
                                )
                            total_redacted += count
                            if "private_vault_lines_redacted" not in reasons:
                                reasons.append("private_vault_lines_redacted")
                        return f"{match.group(1)}{filtered_inner}{match.group(3)}"

                    text = _PRIVATE_ENVELOPE_RE.sub(_replace_block, text)
                cloned.content = text
            elif isinstance(cloned.content, list):
                new_blocks: List[Dict[str, Any]] = []
                for block in cloned.content:
                    if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                        b_copy = dict(block)
                        b_text = scrub_secrets_from_string(b_copy["text"])
                        if not allow_cloud_vault:
                            if _PRIVATE_TAG_RE.search(b_text):
                                if strict_block:
                                    raise CloudEgressBlockedError(
                                        "Cloud egress blocked: private vault content requires allow_cloud_vault consent."
                                    )
                                b_text = _PRIVATE_ENVELOPE_RE.sub(
                                    lambda m: f"{m.group(1)}\n{self.REDACTED_VAULT_PLACEHOLDER}\n{m.group(3)}",
                                    b_text,
                                )
                                total_redacted += 1
                                reasons.append("private_envelope_redacted")

                            def _replace_block_list(match: re.Match[str]) -> str:
                                nonlocal total_redacted
                                filtered_inner, count = self._filter_retrieved_block(match.group(2))
                                if count > 0:
                                    if strict_block:
                                        raise CloudEgressBlockedError(
                                            "Cloud egress blocked: private Obsidian/vault memory requires allow_cloud_vault consent."
                                        )
                                    total_redacted += count
                                    if "private_vault_lines_redacted" not in reasons:
                                        reasons.append("private_vault_lines_redacted")
                                return f"{match.group(1)}{filtered_inner}{match.group(3)}"

                            b_text = _PRIVATE_ENVELOPE_RE.sub(_replace_block_list, b_text)
                        b_copy["text"] = b_text
                        new_blocks.append(b_copy)
                    else:
                        new_blocks.append(block)
                cloned.content = new_blocks

            sanitized.append(cloned)

        return EgressDLPResult(
            sanitized_messages=sanitized,
            redacted_count=total_redacted,
            blocked_private_vault=total_redacted > 0,
            reasons=reasons,
        )
