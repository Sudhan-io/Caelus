"""Rolling conversation history context compactor with transactional SQLite archiving."""

import logging
import math
import time
import uuid
from typing import List, Optional, Tuple

from shamu.config import MemoryConfig
from shamu.protocols import MemoryStore
from shamu.types import ChatMessage, Role, MemoryRecord

logger = logging.getLogger(__name__)

# Average characters per BPE token in English/code (~3.8 chars/token)
CHARS_PER_TOKEN = 3.8
# Per-message overhead for chat template tokens (<|im_start|>role\n ... <|im_end|>)
MESSAGE_FRAMING_TOKENS = 4


def estimate_message_tokens(msg: ChatMessage) -> int:
    """Estimates the token count of a single ChatMessage conservatively."""
    tokens = MESSAGE_FRAMING_TOKENS
    if msg.content:
        tokens += int(math.ceil(len(msg.content) / CHARS_PER_TOKEN))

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


class ContextCompactor:
    """Manages conversation context window bounding, preserving system instructions and latest user intent."""

    def __init__(self, store: Optional[MemoryStore], config: MemoryConfig) -> None:
        self.store = store
        self.config = config

    async def compact(
        self,
        messages: List[ChatMessage],
        budget_override: Optional[int] = None,
    ) -> Tuple[List[ChatMessage], int]:
        """Prunes oldest intermediate messages if history exceeds token budget.

        Returns:
            Tuple of (compacted_messages, count_of_pruned_and_archived_messages)
        """
        if not messages:
            return [], 0

        budget = budget_override if budget_override is not None else self.config.context_token_budget
        current_tokens = estimate_history_tokens(messages)
        if current_tokens <= budget:
            return list(messages), 0

        # Separate system instruction and current working turn
        has_system = messages[0].role == Role.SYSTEM
        system_msg = messages[0] if has_system else None
        latest_msg = messages[-1]

        # Middle messages are candidates for pruning
        start_idx = 1 if has_system else 0
        end_idx = len(messages) - 1 if len(messages) > 1 else len(messages)

        middle_messages = list(messages[start_idx:end_idx])
        pruned_messages: List[ChatMessage] = []

        def build_candidate() -> List[ChatMessage]:
            cand = []
            if system_msg is not None:
                cand.append(system_msg)
            cand.extend(middle_messages)
            if latest_msg is not None and (not has_system or len(messages) > 1):
                cand.append(latest_msg)
            return cand

        # Iteratively prune oldest middle messages until within budget
        while middle_messages and estimate_history_tokens(build_candidate()) > budget:
            pruned = middle_messages.pop(0)
            pruned_messages.append(pruned)

        # Transactionally archive pruned turns to SQLite in a single batch
        if self.store is not None and pruned_messages:
            archive_records: List[MemoryRecord] = []
            for p in pruned_messages:
                if p.content and p.content.strip():
                    rec_id = f"hist-{int(time.time() * 1000)}-{uuid.uuid4().hex[:6]}"
                    archive_records.append(
                        MemoryRecord(
                            id=rec_id,
                            content=f"[{p.role.value}] {p.content}",
                            source="conversation_archive",
                            category="conversation_history",
                            metadata={"role": p.role.value},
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
                except Exception as e:
                    logger.error(f"Failed to archive pruned messages to memory store: {e}")

        compacted = build_candidate()
        return compacted, len(pruned_messages)

