"""Hybrid retrieval engine combining lexical FTS5 BM25 and vector search with RRF."""

from collections import defaultdict
from typing import Dict, List, Optional

from shamu.config import MemoryConfig
from shamu.protocols import MemoryStore
from shamu.types import MemoryRecord
from shamu.memory.embedding import EmbeddingEngine


def reciprocal_rank_fusion(
    ranked_lists: List[List[str]],
    k: int = 60,
    normalize: bool = False,
) -> Dict[str, float]:
    """Calculates Reciprocal Rank Fusion (RRF) scores across multiple ranked document lists.

    Score formula: RRF_score(d) = sum(1 / (k + rank(d)))
    If normalize is True, scores are divided by (len(ranked_lists) / (k + 1.0)) to normalize to [0.0, 1.0].
    """
    scores: Dict[str, float] = defaultdict(float)
    for doc_list in ranked_lists:
        for rank, doc_id in enumerate(doc_list, start=1):
            scores[doc_id] += 1.0 / (k + rank)

    if normalize and ranked_lists:
        max_possible = len(ranked_lists) / (k + 1.0)
        if max_possible > 0:
            return {doc_id: min(1.0, max(0.0, s / max_possible)) for doc_id, s in scores.items()}

    return dict(scores)


def format_retrieved_context(memories: List[MemoryRecord]) -> str:
    """Formats retrieved memories into a structured markdown block for LLM prompt context."""
    if not memories:
        return ""

    lines = ["### Retrieved Relevant Knowledge & Context:"]
    for m in memories:
        category_tag = f"[{m.category}]"
        lines.append(f"- {category_tag} {m.content}")
    return "\n".join(lines)


class HybridRetriever:
    """Combines BM25 lexical keyword search and cosine vector search using Reciprocal Rank Fusion."""

    def __init__(
        self,
        store: MemoryStore,
        embedding_engine: EmbeddingEngine,
        config: MemoryConfig,
    ) -> None:
        self.store = store
        self.embedding_engine = embedding_engine
        self.config = config
        self._is_canonical_retriever = True

    async def retrieve(self, query: str, limit: Optional[int] = None) -> List[MemoryRecord]:
        """Retrieves top relevant memories for the query using hybrid ranking or lexical fallback."""
        effective_limit = limit if limit is not None else self.config.max_retrieved_memories

        # Candidate pool: up to 20 for fusion
        candidate_pool_size = max(20, effective_limit * 2)

        # 1. Lexical candidate search
        lexical_candidates = await self.store.search_lexical(query, limit=candidate_pool_size)

        # 2. Vector candidate search if embedding engine is available
        vector_candidates: List[MemoryRecord] = []
        if self.embedding_engine.is_available():
            if hasattr(self.embedding_engine, "embed_text_async"):
                query_vec = await self.embedding_engine.embed_text_async(query)
            else:
                query_vec = self.embedding_engine.embed_text(query)
            if query_vec:
                vector_candidates = await self.store.search_vector(query_vec, limit=candidate_pool_size)

        # If vector search produced no candidates or is unavailable, use pure lexical
        if not vector_candidates:
            filtered = [
                m for m in lexical_candidates
                if m.score >= self.config.min_relevance_score
            ]
            return filtered[:effective_limit]

        # 3. Reciprocal Rank Fusion
        lexical_ids = [m.id for m in lexical_candidates]
        vector_ids = [m.id for m in vector_candidates]

        k = self.config.hybrid_rrf_k
        fused_scores = reciprocal_rank_fusion(
            [lexical_ids, vector_ids],
            k=k,
        )

        # Normalize RRF scores to [0.0, 1.0] by dividing by (2.0 / (k + 1.0))
        # so results are not incorrectly dropped by standard min_relevance_score thresholds
        max_score = 2.0 / (k + 1.0)
        normalized_scores = {
            doc_id: min(1.0, max(0.0, raw_score / max_score))
            for doc_id, raw_score in fused_scores.items()
        }

        # Map ID back to MemoryRecord
        id_to_record: Dict[str, MemoryRecord] = {m.id: m for m in lexical_candidates}
        for m in vector_candidates:
            if m.id not in id_to_record:
                id_to_record[m.id] = m

        fused_records: List[MemoryRecord] = []
        for doc_id, score in normalized_scores.items():
            if score >= self.config.min_relevance_score and doc_id in id_to_record:
                record = id_to_record[doc_id]
                record.score = score
                fused_records.append(record)

        # Sort descending by fused RRF score
        fused_records.sort(key=lambda r: r.score, reverse=True)
        return fused_records[:effective_limit]

    async def hybrid_retrieve(self, query: str, top_k: Optional[int] = None, limit: Optional[int] = None) -> List[MemoryRecord]:
        """Backward-compatible alias for retrieve()."""
        effective_limit = limit if limit is not None else top_k
        return await self.retrieve(query, limit=effective_limit)

