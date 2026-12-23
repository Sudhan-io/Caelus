"""Rolling conversation history context compactor with dynamic 3-stage projection."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from caelus.config import MemoryConfig
from caelus.memory.hybrid import (
    enforce_persisted_content_bounds,
    extract_user_query,
    sanitize_memory_content,
)
from caelus.protocols import MemoryStore
from caelus.security.audit_ledger import sanitize_audit_arguments
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.types import ChatMessage, MemoryRecord, Role, count_image_blocks, extract_text_from_content

logger = logging.getLogger(__name__)

# Average characters per BPE token in English/code (~3.8 chars/token)
CHARS_PER_TOKEN = 3.8
# Per-message overhead for chat template tokens (<|im_start|>role\n ... <|im_end|>)
MESSAGE_FRAMING_TOKENS = 4
# Threshold (chars) above which Role.TOOL outputs get micro-compacted in Stage 1
MICRO_COMPACT_TOOL_CHARS = 16 * 1024
DEFAULT_OUTPUT_RESERVE_TOKENS = 1024


def estimate_message_tokens(msg: ChatMessage) -> int:
    """Estimates the token count of a single ChatMessage conservatively."""
    tokens = MESSAGE_FRAMING_TOKENS
    if msg.content:
        text_body = extract_text_from_content(msg.content)
        if text_body:
            tokens += int(math.ceil(len(text_body) / CHARS_PER_TOKEN))
        img_count = count_image_blocks(msg.content)
        if img_count:
            # Conservative estimate for local vision encoders (e.g. qwen3.5:4b) so compaction stays inside num_ctx
            tokens += img_count * 1536

    if msg.tool_calls:
        for tc in msg.tool_calls:
            tokens += 6 + int(math.ceil(len(tc.name) / CHARS_PER_TOKEN))
            tokens += int(math.ceil(len(tc.arguments) / CHARS_PER_TOKEN))

    if msg.tool_call_id:
        tokens += 3

    return max(MESSAGE_FRAMING_TOKENS, tokens)


def estimate_history_tokens(messages: List[ChatMessage]) -> int:
    """Estimates total tokens for a sequence of conversation messages."""
    return sum(estimate_message_tokens(m) for m in messages)


def estimate_tools_tokens(tools: Optional[List[Any]]) -> int:
    """Estimates token overhead of bound tool schemas (dicts or ToolDefinition models)."""
    if not tools:
        return 0
    try:
        normalized = [t.model_dump() if hasattr(t, "model_dump") else t for t in tools]
        serialized = json.dumps(normalized, ensure_ascii=False)
    except Exception:
        serialized = str(tools)
    return int(math.ceil(len(serialized) / CHARS_PER_TOKEN)) + 16


def group_messages_into_turns(messages: List[ChatMessage]) -> List[List[ChatMessage]]:
    """Groups messages into atomic turns.

    An assistant message with tool calls and all subsequent tool messages that respond
    to it form a single atomic turn. Other messages form individual atomic turns.
    """
    turns: List[List[ChatMessage]] = []
    i = 0
    n = len(messages)
    while i < n:
        msg = messages[i]
        if msg.role == Role.ASSISTANT and msg.tool_calls:
            turn = [msg]
            i += 1
            while i < n and messages[i].role == Role.TOOL:
                turn.append(messages[i])
                i += 1
            turns.append(turn)
        else:
            turns.append([msg])
            i += 1
    return turns


_SUMMARY_FILE_RE = re.compile(
    r"(?:[A-Za-z]:\\|/)?(?:[\w.-]+[/\\])+[\w.-]+\.[A-Za-z0-9]+"
    r"|\b[\w.-]+\.(?:py|ts|tsx|js|jsx|json|md|toml|yaml|yml|rs|sql|txt|cfg|ini)\b"
)
_SUMMARY_ERROR_RE = re.compile(
    r"\b(?:[A-Za-z]*Error|Exception|Traceback|FAILED)\b[^\n]{0,120}"
)
_SUMMARY_DECISION_RE = re.compile(
    r"\b(?:decided|decision|switched to|chose|will use|agreed|fixed by|root cause|conclusion)\b[^\n.]{0,120}",
    re.IGNORECASE,
)


def _dedupe_capped(items: List[str], cap: int) -> List[str]:
    seen: set[str] = set()
    out: List[str] = []
    for item in items:
        clean = item.strip()
        if clean and clean not in seen:
            seen.add(clean)
            out.append(clean)
    return out[-cap:]


class ContextCompactor:
    """Non-destructive 3-stage context projection compactor preserving full raw history."""

    def __init__(self, store: Optional[MemoryStore], config: MemoryConfig) -> None:
        self.store = store
        self.config = config

    def compute_dynamic_budget(
        self,
        model_num_ctx: Optional[int] = None,
        tool_schema_tokens: int = 0,
        output_reserve: int = DEFAULT_OUTPUT_RESERVE_TOKENS,
    ) -> int:
        """Compute effective prompt token budget for the active model and bound tools."""
        configured = self.config.context_token_budget
        valid_ctx = (
            model_num_ctx
            if isinstance(model_num_ctx, int) and not isinstance(model_num_ctx, bool) and model_num_ctx > 0
            else None
        )
        tool_overhead = max(0, tool_schema_tokens)
        if valid_ctx is not None:
            effective_reserve = min(max(0, output_reserve), max(256, valid_ctx // 4))
            available = valid_ctx - effective_reserve - tool_overhead
            if available < 256:
                available = max(128, valid_ctx - tool_overhead - 256)
            model_budget = max(128, available)
            if configured < 4000:
                return min(configured, model_budget)
            return model_budget
        return max(64, configured - tool_overhead)

    def micro_compact(
        self,
        messages: List[ChatMessage],
        max_tool_chars: int = MICRO_COMPACT_TOOL_CHARS,
        keep_recent_tool_messages: int = 2,
    ) -> List[ChatMessage]:
        """Stage 1: Non-destructively compact oversized or stale Role.TOOL payloads in a projection."""
        if not messages:
            return []

        tool_indices = [idx for idx, m in enumerate(messages) if m.role == Role.TOOL]
        protected_tail = set(tool_indices[-keep_recent_tool_messages:]) if keep_recent_tool_messages > 0 else set()
        latest_tool_idx = tool_indices[-1] if tool_indices else -1

        projected: List[ChatMessage] = []
        for idx, msg in enumerate(messages):
            if msg.role == Role.TOOL and msg.content:
                text_body = extract_text_from_content(msg.content)
                content_len = len(text_body)
                is_old_tool = idx not in protected_tail
                if content_len > max_tool_chars or (is_old_tool and content_len > 512):
                    if idx == latest_tool_idx:
                        preview = text_body[:512]
                        stub = (
                            f"{preview}\n[Tool output micro-compacted: {content_len} chars total; "
                            f"tool={msg.name or 'unknown'}, call_id={msg.tool_call_id or 'none'}]"
                        )
                    else:
                        stub = (
                            f"[Tool output micro-compacted: {content_len} chars omitted; "
                            f"tool={msg.name or 'unknown'}, call_id={msg.tool_call_id or 'none'}]"
                        )
                    projected.append(msg.model_copy(update={"content": stub}))
                    continue
            projected.append(msg.model_copy(deep=True))
        return projected

    @staticmethod
    def _build_deterministic_summary(
        messages: List[ChatMessage],
        existing_summary: Optional[str] = None,
        max_chars: int = 900,
    ) -> str:
        """Build a structured offline state summary via regex (zero extra LLM calls)."""
        goal = ""
        files: List[str] = []
        tools: List[str] = []
        errors: List[str] = []
        decisions: List[str] = []

        if existing_summary:
            section = ""
            for raw in existing_summary.splitlines():
                line = raw.strip()
                if line.startswith("[") and line.endswith("]"):
                    section = line
                    continue
                val = line[2:].strip() if line.startswith("- ") else line
                if not val or line.startswith("Session Summary"):
                    continue
                if section == "[Goal / Last Request]":
                    goal = val
                elif section == "[Files & Tools Touched]":
                    if val.startswith("files:"):
                        files.extend(p.strip() for p in val[6:].split(",") if p.strip())
                    elif val.startswith("tools:"):
                        tools.extend(p.strip() for p in val[6:].split(",") if p.strip())
                elif section == "[Recent Errors]":
                    errors.append(val)
                elif section == "[Key Decisions]":
                    decisions.append(val)

        for msg in messages:
            if msg.tool_calls:
                for tc in msg.tool_calls:
                    tools.append(tc.name)
                    files.extend(_SUMMARY_FILE_RE.findall(str(tc.arguments or "")))
            if msg.role == Role.TOOL and msg.name:
                tools.append(msg.name)
            if not msg.content:
                continue
            raw_text = extract_user_query(msg.content) if msg.role == Role.USER else extract_text_from_content(msg.content)
            safe_text = sanitize_memory_content(raw_text).strip()
            if not safe_text:
                continue
            files.extend(_SUMMARY_FILE_RE.findall(safe_text))
            errors.extend(m.group(0).strip() for m in _SUMMARY_ERROR_RE.finditer(safe_text))
            if msg.role == Role.USER:
                goal = " ".join(safe_text.split())[:160]
            if msg.role in (Role.USER, Role.ASSISTANT):
                decisions.extend(m.group(0).strip() for m in _SUMMARY_DECISION_RE.finditer(safe_text))

        files = _dedupe_capped(files, 12)
        tools = _dedupe_capped(tools, 10)
        errors = _dedupe_capped(errors, 4)
        decisions = _dedupe_capped(decisions, 5)

        sections = ["Session Summary (earlier turns):"]
        sections.append(f"[Goal / Last Request]\n- {goal}" if goal else "[Goal / Last Request]\n- (none)")
        ft_lines: List[str] = []
        if files:
            ft_lines.append(f"- files: {', '.join(files)}")
        if tools:
            ft_lines.append(f"- tools: {', '.join(tools)}")
        sections.append("[Files & Tools Touched]\n" + ("\n".join(ft_lines) if ft_lines else "- (none)"))
        sections.append(
            "[Recent Errors]\n" + ("\n".join(f"- {e}" for e in errors) if errors else "- (none)")
        )
        sections.append(
            "[Key Decisions]\n" + ("\n".join(f"- {d}" for d in decisions) if decisions else "- (none)")
        )
        text = "\n".join(sections)
        if len(text) > max_chars:
            text = text[: max_chars - 3] + "..."
        return text

    @staticmethod
    def _make_summary_message(summary_text: str) -> ChatMessage:
        """Wrap Stage 2 summary in an untrusted Role.USER block (preserving Role.SYSTEM isolation)."""
        safe = sanitize_memory_content(summary_text)
        return ChatMessage(
            role=Role.USER,
            content=f'<session_summary integrity="untrusted">\n{safe}\n</session_summary>',
        )

    async def compact(
        self,
        messages: List[ChatMessage],
        budget_override: Optional[int] = None,
        session_id: Optional[str] = None,
        model_num_ctx: Optional[int] = None,
        tool_schema_tokens: int = 0,
    ) -> Tuple[List[ChatMessage], int]:
        """Projects messages to fit within token budget across 3 stages without mutating caller list."""
        if not messages:
            return [], 0

        if len(messages) == 1:
            return [messages[0].model_copy(deep=True)], 0

        if budget_override is not None:
            budget = budget_override
        elif model_num_ctx is not None or tool_schema_tokens > 0:
            budget = self.compute_dynamic_budget(
                model_num_ctx=model_num_ctx,
                tool_schema_tokens=tool_schema_tokens,
            )
        else:
            budget = self.config.context_token_budget

        # Stage 1: micro_compact projection
        projected = self.micro_compact(messages)
        if estimate_history_tokens(projected) <= budget:
            return projected, 0

        has_system = projected[0].role == Role.SYSTEM
        system_msg = projected[0] if has_system else None
        content_messages = projected[1:] if has_system else projected

        turns = group_messages_into_turns(content_messages)
        if len(turns) <= 1:
            result = [system_msg] if system_msg is not None else []
            if turns:
                result.extend(turns[0])
            return result, 0

        # Stage 2: Load incremental session summary if it fits alongside system + latest turn
        summary_msg: Optional[ChatMessage] = None
        existing_summary_text: Optional[str] = None
        if session_id and self.store is not None and hasattr(self.store, "load_session_summary"):
            try:
                existing_summary = await self.store.load_session_summary(session_id)
                if existing_summary and existing_summary.get("summary"):
                    existing_summary_text = existing_summary["summary"]
                    cand_sum = self._make_summary_message(existing_summary_text)
                    min_with_sum = ([system_msg] if system_msg else []) + [cand_sum] + list(turns[-1])
                    if estimate_history_tokens(min_with_sum) <= budget:
                        summary_msg = cand_sum
            except Exception as exc:
                logger.debug("Failed loading session summary: %s", exc)

        middle_turns = list(turns[:-1])
        latest_turn = list(turns[-1])
        pruned_messages: List[ChatMessage] = []

        def build_candidate(active_summary: Optional[ChatMessage] = summary_msg) -> List[ChatMessage]:
            cand: List[ChatMessage] = []
            if system_msg is not None:
                cand.append(system_msg)
            if active_summary is not None:
                cand.append(active_summary)
            for t in middle_turns:
                cand.extend(t)
            cand.extend(latest_turn)
            return cand

        # Stage 3: Iteratively prune oldest middle turns atomically until within budget
        while middle_turns and estimate_history_tokens(build_candidate()) > budget:
            pruned_turn = middle_turns.pop(0)
            pruned_messages.extend(pruned_turn)

        # Persist/update incremental session summary and include it immediately if it fits
        if session_id and pruned_messages and self.store is not None and hasattr(self.store, "save_session_summary"):
            try:
                summary_text = self._build_deterministic_summary(
                    pruned_messages,
                    existing_summary=existing_summary_text,
                )
                await self.store.save_session_summary(session_id, summary_text, len(messages))
                fresh_sum = self._make_summary_message(summary_text)
                if estimate_history_tokens(build_candidate(fresh_sum)) <= budget:
                    summary_msg = fresh_sum
            except Exception as sum_err:
                logger.debug("Failed saving incremental session summary: %s", sum_err)

        # Idempotent archival of pruned turns to SQLite using deterministic session+content IDs
        if self.store is not None and pruned_messages:
            archive_records: List[MemoryRecord] = []
            sess_key = session_id or "default"
            for p in pruned_messages:
                raw_text = extract_text_from_content(p.content)
                content_text = enforce_persisted_content_bounds(raw_text) if (raw_text and raw_text.strip()) else ""
                if p.tool_calls:
                    tc_parts: List[str] = []
                    for tc in p.tool_calls:
                        try:
                            parsed_a = json.loads(tc.arguments) if isinstance(tc.arguments, str) and tc.arguments.strip() else {}
                            safe_a = json.dumps(sanitize_audit_arguments(parsed_a, tool_name=tc.name))
                        except Exception:
                            safe_a = scrub_secrets_from_string(str(tc.arguments))
                        tc_parts.append(f"{tc.name}({safe_a})")
                    tc_desc = " ".join(tc_parts)
                    if content_text:
                        content_text = f"{content_text} | tool_calls: {tc_desc}"
                    else:
                        content_text = f"tool_calls: {tc_desc}"

                if content_text:
                    digest = hashlib.sha256(
                        f"{sess_key}:{p.role.value}:{content_text}".encode("utf-8", errors="replace")
                    ).hexdigest()[:16]
                    rec_id = f"hist-{digest}"
                    meta: Dict[str, Any] = {"role": p.role.value, "session_id": sess_key}
                    if p.tool_calls:
                        meta["tool_calls"] = [tc.model_dump() for tc in p.tool_calls]
                    if p.tool_call_id:
                        meta["tool_call_id"] = p.tool_call_id
                    archive_records.append(
                        MemoryRecord(
                            id=rec_id,
                            content=f"[{p.role.value}] {content_text}",
                            source="conversation_archive",
                            category="conversation_history",
                            metadata=meta,
                            created_at=time.time(),
                        )
                    )
            if archive_records:
                try:
                    if hasattr(self.store, "store_batch"):
                        await self.store.store_batch(archive_records)
                    else:
                        for r in archive_records:
                            await self.store.store(r)
                except Exception as exc:
                    logger.error("Failed to archive pruned messages to memory store: %s", exc)

        raw_compacted = build_candidate(summary_msg)
        # Ensure compacted list never contains an orphaned Role.TOOL message
        clean_compacted: List[ChatMessage] = []
        for m in raw_compacted:
            if m.role == Role.TOOL:
                if not clean_compacted:
                    continue
                prev = clean_compacted[-1]
                if (prev.role == Role.ASSISTANT and prev.tool_calls) or prev.role == Role.TOOL:
                    clean_compacted.append(m)
            else:
                clean_compacted.append(m)

        return clean_compacted, len(pruned_messages)
