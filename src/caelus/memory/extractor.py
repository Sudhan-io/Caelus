"""Structured semantic memory extractor with salience filtering, confidence gating, and contradiction supersession."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.types import ChatMessage, MemoryRecord, Role

logger = logging.getLogger(__name__)

_CHITCHAT_PATTERNS = (
    re.compile(r"^(?:hi|hello|hey|yo|sup|ok|okay|k|cool|nice|great|thanks|thank you|thx|bye|goodbye|lol|haha)[.!?\s]*$", re.IGNORECASE),
    re.compile(r"^(?:how are you|what'?s up|good morning|good night|good evening)[.!?\s]*$", re.IGNORECASE),
)

_EXPLICIT_REMEMBER_RE = re.compile(
    r"(?:^|\b)(?:remember\s+(?:that\s+)?|note\s+that\s+|don'?t\s+forget\s+(?:that\s+)?)(.+)",
    re.IGNORECASE,
)
_PREFERENCE_RE = re.compile(
    r"\b(?:i\s+(?:prefer|like|love|hate|dislike|always\s+use|never\s+use|usually\s+use)|my\s+preferred\s+\w+\s+is)\s+(.+)",
    re.IGNORECASE,
)
_CORRECTION_RE = re.compile(
    r"\b(?:actually|instead|no\s+longer|not\s+anymore|moved\s+to|switched\s+to|changed\s+to|updated\s+to)\b",
    re.IGNORECASE,
)
_PROJECT_FACT_RE = re.compile(
    r"\b(?:my\s+(?:project|repo|workspace|vault|laptop|gpu|pc)|we\s+use|the\s+stack\s+is|working\s+on)\b.+",
    re.IGNORECASE,
)
_UNCERTAIN_HEDGE_RE = re.compile(
    r"\b(?:maybe|perhaps|i\s+guess|probably|might\s+be|not\s+sure|hypothetically|let'?s\s+assume|what\s+if)\b",
    re.IGNORECASE,
)


class ExtractedFact(BaseModel):
    """Structured candidate memory fact produced by deterministic or LLM extraction."""

    content: str
    category: str = Field(default="fact")
    memory_type: Literal["working", "episodic", "semantic", "procedural"] = Field(default="semantic")
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    salience: float = Field(default=0.70, ge=0.0, le=1.0)
    subject_key: Optional[str] = Field(default=None)
    is_correction: bool = Field(default=False)


def score_salience(user_text: str) -> float:
    """Estimates memory salience [0.0..1.0], scoring transient chitchat < 0.40."""
    clean = (user_text or "").strip()
    if len(clean) < 12:
        return 0.1
    for pat in _CHITCHAT_PATTERNS:
        if pat.match(clean):
            return 0.1
    if clean.endswith("?") and len(clean.split()) <= 8 and not _EXPLICIT_REMEMBER_RE.search(clean):
        return 0.25

    score = 0.35
    if _EXPLICIT_REMEMBER_RE.search(clean):
        score += 0.50
    if _PREFERENCE_RE.search(clean):
        score += 0.40
    if _CORRECTION_RE.search(clean):
        score += 0.35
    if _PROJECT_FACT_RE.search(clean):
        score += 0.30
    if len(clean.split()) >= 10:
        score += 0.10
    return round(min(1.0, score), 3)


_SUPERSEDABLE_CATEGORIES = frozenset({"preference", "project", "fact", "user_explicit"})

_OVERLAP_STOPWORDS = frozenset({
    "i", "my", "me", "the", "a", "an", "is", "are", "was", "were", "be", "to",
    "for", "of", "in", "on", "at", "by", "with", "and", "or", "that", "this",
    "actually", "remember", "note", "prefer", "use", "using", "moved",
    "switched", "changed", "updated", "no", "longer", "instead", "now",
})


def _content_overlap(a: str, b: str) -> float:
    """Computes non-stopword token Jaccard overlap between two strings."""
    toks_a = {t for t in re.findall(r"[a-z0-9]+", (a or "").lower()) if t not in _OVERLAP_STOPWORDS}
    toks_b = {t for t in re.findall(r"[a-z0-9]+", (b or "").lower()) if t not in _OVERLAP_STOPWORDS}
    if not toks_a or not toks_b:
        return 0.0
    return len(toks_a & toks_b) / len(toks_a | toks_b)


def _content_containment(a: str, b: str) -> tuple[int, float]:
    """Returns (shared_token_count, overlap_coefficient) on non-stopword tokens."""
    toks_a = {t for t in re.findall(r"[a-z0-9]+", (a or "").lower()) if t not in _OVERLAP_STOPWORDS}
    toks_b = {t for t in re.findall(r"[a-z0-9]+", (b or "").lower()) if t not in _OVERLAP_STOPWORDS}
    if not toks_a or not toks_b:
        return 0, 0.0
    shared = len(toks_a & toks_b)
    return shared, shared / min(len(toks_a), len(toks_b))


def _derive_subject_key(text: str, category: str) -> str:
    """Derives a normalized subject key to help link and supersede evolving facts."""
    low = re.sub(r"[^a-z0-9\s]+", " ", text.lower()).strip()
    tokens = [
        t for t in low.split()
        if t not in {
            "i", "my", "the", "a", "an", "is", "are", "was", "to", "for", "of", "in", "on",
            "actually", "remember", "that", "prefer", "use", "using", "moved", "switched",
            "changed", "updated", "no", "longer", "instead", "note",
        }
    ]
    anchor = "_".join(tokens[:4]) if tokens else hashlib.sha256(low.encode("utf-8")).hexdigest()[:8]
    return f"{category}:{anchor}"


def extract_facts_deterministic(user_text: str) -> List[ExtractedFact]:
    """Fast zero-LLM extractor for explicit preferences, corrections, and project facts."""
    clean = scrub_secrets_from_string((user_text or "").strip())
    if not clean:
        return []
    salience = score_salience(clean)
    if salience < 0.40:
        return []

    hedged = bool(_UNCERTAIN_HEDGE_RE.search(clean))
    is_corr = bool(_CORRECTION_RE.search(clean))
    facts: List[ExtractedFact] = []

    m_rem = _EXPLICIT_REMEMBER_RE.search(clean)
    if m_rem:
        body = m_rem.group(1).strip(" .")
        if body:
            conf = 0.55 if hedged else 0.92
            facts.append(
                ExtractedFact(
                    content=body,
                    category="user_explicit",
                    memory_type="semantic",
                    confidence=conf,
                    salience=max(salience, 0.85),
                    subject_key=_derive_subject_key(body, "user_explicit"),
                    is_correction=is_corr,
                )
            )
            return facts

    if _PREFERENCE_RE.search(clean):
        conf = 0.55 if hedged else 0.86
        facts.append(
            ExtractedFact(
                content=clean,
                category="preference",
                memory_type="semantic",
                confidence=conf,
                salience=max(salience, 0.75),
                subject_key=_derive_subject_key(clean, "preference"),
                is_correction=is_corr,
            )
        )
        return facts

    if _PROJECT_FACT_RE.search(clean) or is_corr:
        conf = 0.50 if hedged else (0.82 if is_corr else 0.76)
        cat = "project" if _PROJECT_FACT_RE.search(clean) else "fact"
        facts.append(
            ExtractedFact(
                content=clean,
                category=cat,
                memory_type="semantic",
                confidence=conf,
                salience=salience,
                subject_key=_derive_subject_key(clean, cat),
                is_correction=is_corr,
            )
        )
    return facts


class MemoryExtractor:
    """Extracts salient, high-confidence semantic facts and supersedes contradicted memories."""

    def __init__(
        self,
        store: Any,
        embedding_engine: Optional[Any] = None,
        gateway: Optional[Any] = None,
        min_confidence: float = 0.70,
        min_salience: float = 0.40,
        use_llm_extraction: bool = False,
    ) -> None:
        self.store = store
        self.embedding_engine = embedding_engine
        self.gateway = gateway
        self.min_confidence = float(min_confidence)
        self.min_salience = float(min_salience)
        self.use_llm_extraction = bool(use_llm_extraction)

    async def _llm_extract(self, user_text: str, assistant_text: str) -> List[ExtractedFact]:
        if not self.use_llm_extraction or self.gateway is None:
            return []
        prompt = (
            "Extract durable, factual user preferences or project facts from the turn below as JSON array.\n"
            "Ignore greetings, transient questions, and uncertain guesses.\n"
            'Schema: [{"content": str, "category": "preference|project|fact", "confidence": 0.0..1.0, '
            '"salience": 0.0..1.0, "subject_key": str, "is_correction": bool}]\n'
            f"User: {user_text[:1000]}\nAssistant: {assistant_text[:500]}"
        )
        try:
            resp = await self.gateway.complete_chat(
                [ChatMessage(role=Role.USER, content=prompt)],
                tools=None,
                temperature=0.1,
                max_tokens=300,
            )
            raw = (getattr(resp, "content", None) or "").strip()
            start = raw.find("[")
            end = raw.rfind("]")
            if start == -1 or end <= start:
                return []
            items = json.loads(raw[start : end + 1])
            out: List[ExtractedFact] = []
            for item in items:
                if isinstance(item, dict) and item.get("content"):
                    out.append(ExtractedFact(**item))
            return out
        except Exception as exc:
            logger.debug("LLM fact extraction skipped: %s", exc)
            return []

    async def extract_and_store(
        self,
        user_text: str,
        assistant_text: str = "",
        session_id: Optional[str] = None,
    ) -> List[MemoryRecord]:
        """Extracts candidate facts, enforces confidence/salience gates, and supersedes contradictions."""
        if self.store is None:
            return []

        candidates = extract_facts_deterministic(user_text)
        if not candidates and self.use_llm_extraction and score_salience(user_text) >= self.min_salience:
            candidates = await self._llm_extract(user_text, assistant_text)

        stored: List[MemoryRecord] = []
        now = time.time()

        for fact in candidates:
            if fact.confidence < self.min_confidence or fact.salience < self.min_salience:
                continue
            clean_content = scrub_secrets_from_string(fact.content.strip())
            if not clean_content:
                continue

            rec_id = f"sem-{uuid.uuid4().hex[:12]}"
            record = MemoryRecord(
                id=rec_id,
                content=clean_content,
                source="conversation_extractor",
                category=fact.category,
                metadata={
                    "session_id": session_id or "default",
                    "subject_key": fact.subject_key,
                    "is_correction": fact.is_correction,
                },
                created_at=now,
                trust_tier="local_verified",
                memory_type=fact.memory_type,
                confidence=fact.confidence,
                salience=fact.salience,
                valid_from=now,
            )

            emb: Optional[List[float]] = None
            if (
                self.embedding_engine is not None
                and hasattr(self.embedding_engine, "is_available")
                and self.embedding_engine.is_available()
            ):
                try:
                    emb = await self.embedding_engine.embed_text_async(clean_content)
                except Exception:
                    emb = None

            # Find prior active facts to supersede if this is a correction/update
            old_ids_to_supersede: List[str] = []
            if fact.is_correction and hasattr(self.store, "search_lexical"):
                try:
                    try:
                        prior = await self.store.search_lexical(clean_content, limit=8)
                    except TypeError:
                        prior = await self.store.search_lexical(clean_content, limit=8, category=fact.category)
                    for prev in prior:
                        if prev.id == rec_id:
                            continue
                        if prev.category not in _SUPERSEDABLE_CATEGORIES and prev.category != fact.category:
                            continue
                        prev_subj = (prev.metadata or {}).get("subject_key")
                        same_subj = bool(
                            fact.subject_key
                            and prev_subj
                            and (
                                prev_subj == fact.subject_key
                                or prev_subj.split(":", 1)[-1] == fact.subject_key.split(":", 1)[-1]
                            )
                        )
                        overlap = _content_overlap(prev.content, clean_content)
                        shared_cnt, containment = _content_containment(prev.content, clean_content)
                        if (
                            same_subj
                            or (prev.category == fact.category and overlap >= 0.45)
                            or overlap >= 0.50
                            or (shared_cnt >= 2 and containment >= 0.60)
                        ):
                            old_ids_to_supersede.append(prev.id)
                except Exception:
                    pass

            saved_id = await self.store.store(record, embedding=emb, deduplicate=not fact.is_correction)
            if isinstance(saved_id, str) and saved_id:
                record.id = saved_id
            if fact.is_correction and hasattr(self.store, "supersede_memory"):
                for old_id in old_ids_to_supersede:
                    if old_id != saved_id:
                        try:
                            await self.store.supersede_memory(
                                old_id=old_id,
                                new_id=saved_id,
                                reason="conversation_correction_supersession",
                                valid_until=now,
                            )
                        except Exception as sup_err:
                            logger.debug("Supersession failed for %s -> %s: %s", old_id, saved_id, sup_err)

            stored.append(record)

        return stored
