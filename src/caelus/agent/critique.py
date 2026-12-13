"""SelfCritiqueGate: deterministic groundedness & confidence verification with bounded reflection."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional, Sequence

from caelus.types import ChatMessage, Role

logger = logging.getLogger(__name__)

_URL_RE = re.compile(r"https?://[^\s\)\]>\"']+", re.IGNORECASE)
_BACKTICK_PATH_RE = re.compile(
    r"`([A-Za-z0-9_.\-\\/]+\.(?:py|ts|tsx|js|jsx|rs|md|json|toml|yaml|yml|txt|db|sql))`"
)


@dataclass(slots=True)
class CritiqueResult:
    """Outcome of SelfCritiqueGate evaluation."""

    passed: bool
    confidence: float
    issues: List[str] = field(default_factory=list)
    feedback: Optional[str] = None
    llm_reflection_used: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "confidence": self.confidence,
            "issues": list(self.issues),
            "feedback": self.feedback,
            "llm_reflection_used": self.llm_reflection_used,
        }


class SelfCritiqueGate:
    """Deterministic-first groundedness gate with optional bounded LLM reflection."""

    def __init__(
        self,
        *,
        workspace_root: Optional[Path] = None,
        gateway: Any = None,
        min_confidence: float = 0.65,
        enable_llm_reflection: bool = False,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve() if workspace_root is not None else None
        self.gateway = gateway
        self.min_confidence = float(min_confidence)
        self.enable_llm_reflection = bool(enable_llm_reflection)

    def _deterministic_check(
        self,
        *,
        reply_text: str,
        user_prompt: str = "",
        tool_outputs: Optional[Sequence[str]] = None,
        retrieved_context: str = "",
    ) -> CritiqueResult:
        issues: List[str] = []
        confidence = 0.95
        observed = "\n".join(
            [user_prompt or "", retrieved_context or "", *(tool_outputs or ())]
        )

        # 1. Grounded URL / citation verification
        cited_urls = _URL_RE.findall(reply_text or "")
        for raw_url in cited_urls:
            clean_url = raw_url.rstrip(".,;:")
            if clean_url not in observed:
                issues.append(f"Ungrounded URL citation not present in retrieved context or tool outputs: {clean_url}")
                confidence -= 0.40

        # 2. Grounded local file path verification (when workspace_root is known)
        if self.workspace_root is not None:
            for rel_path in _BACKTICK_PATH_RE.findall(reply_text or ""):
                norm = rel_path.replace("\\", "/")
                if norm in observed or rel_path in observed:
                    continue
                candidate = (self.workspace_root / norm).resolve()
                try:
                    candidate.relative_to(self.workspace_root)
                except ValueError:
                    continue
                if not candidate.exists():
                    issues.append(f"Referenced workspace file does not exist and was not observed in tool output: `{rel_path}`")
                    confidence -= 0.35

        # 3. Contradiction check against tool errors
        joined_tools = "\n".join(tool_outputs or ())
        if ("PermissionDeniedError" in joined_tools or "Tool execution failed" in joined_tools) and (
            "successfully completed" in (reply_text or "").lower()
            and "error" not in (reply_text or "").lower()
            and "denied" not in (reply_text or "").lower()
        ):
            issues.append("Reply claims completion without acknowledging a tool execution error/denial.")
            confidence -= 0.30

        confidence = max(0.0, min(1.0, confidence))
        passed = len(issues) == 0 and confidence >= self.min_confidence
        feedback = None
        if not passed:
            feedback = (
                "SelfCritiqueGate rejected the previous draft due to groundedness issues:\n"
                + "\n".join(f"- {iss}" for iss in issues)
                + "\nRevise your response to cite only verified files, tool outputs, or retrieved context."
            )
        return CritiqueResult(
            passed=passed,
            confidence=confidence,
            issues=issues,
            feedback=feedback,
            llm_reflection_used=False,
        )

    async def evaluate(
        self,
        *,
        reply_text: str,
        user_prompt: str = "",
        tool_outputs: Optional[Sequence[str]] = None,
        retrieved_context: str = "",
        role_id: str = "companion",
    ) -> CritiqueResult:
        """Runs deterministic groundedness checks first, then optional short LLM reflection."""
        det = self._deterministic_check(
            reply_text=reply_text,
            user_prompt=user_prompt,
            tool_outputs=tool_outputs,
            retrieved_context=retrieved_context,
        )
        if not det.passed:
            return det

        should_reflect = (
            self.enable_llm_reflection
            and self.gateway is not None
            and (det.confidence < 0.7 or role_id in ("scholar", "architect"))
        )
        if not should_reflect:
            return det

        try:
            prompt = (
                "Verify whether the draft response below is strictly grounded in the provided context.\n"
                "Reply with exactly 'PASS' if grounded, or 'FAIL: <reason>' if ungrounded.\n\n"
                f"Context:\n{(retrieved_context or '')[:1500]}\n\n"
                f"Draft:\n{(reply_text or '')[:1500]}"
            )
            resp = await self.gateway.complete_chat(
                [ChatMessage(role=Role.USER, content=prompt)],
                temperature=0.0,
                max_tokens=120,
            )
            verdict = (getattr(resp, "content", None) or "").strip()
            if verdict.upper().startswith("FAIL:"):
                reason = verdict[5:].strip()
                return CritiqueResult(
                    passed=False,
                    confidence=0.4,
                    issues=[reason],
                    feedback=f"SelfCritiqueGate reflection flagged: {reason}. Revise with verified facts only.",
                    llm_reflection_used=True,
                )
            return CritiqueResult(
                passed=True,
                confidence=det.confidence,
                issues=[],
                feedback=None,
                llm_reflection_used=True,
            )
        except Exception as exc:
            logger.debug("SelfCritiqueGate LLM reflection skipped: %s", exc)
            return det
