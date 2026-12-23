"""GraphRAG Engine: entity/relation extraction, entity resolution, query rewriting, CPU reranking & multi-hop synthesis."""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from pydantic import BaseModel, Field

from caelus.memory.hybrid import (
    ANTI_INJECTION_NOTICE,
    UNTRUSTED_CONTEXT_CLOSE,
    UNTRUSTED_CONTEXT_OPEN,
    sanitize_memory_content,
)
from caelus.memory.obsidian import canonical_node_id
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.types import MemoryRecord

logger = logging.getLogger(__name__)

_KG_SEED_STOPWORDS = frozenset({
    "what", "when", "where", "which", "who", "whom", "whose", "why", "how",
    "the", "and", "for", "with", "from", "that", "this", "these", "those",
    "are", "was", "were", "been", "being", "have", "has", "had", "does", "did",
    "can", "could", "would", "should", "about", "into", "between", "through",
    "during", "before", "after", "above", "below", "notes", "note", "vault",
    "memory", "memories", "tell", "show", "find", "search", "explain",
    "summarize", "connect", "connected", "relationship", "related",
    "your", "our", "their", "there", "here",
})

_CONVERSATIONAL_PREFIX_RE = re.compile(
    r"^(?:can\s+you\s+|could\s+you\s+|please\s+|tell\s+me\s+(?:about\s+)?|"
    r"what\s+do\s+(?:my\s+notes|you)\s+say\s+about\s+|remind\s+me\s+(?:about\s+)?|"
    r"search\s+(?:my\s+)?(?:notes|vault|memory)\s+for\s+)+",
    re.IGNORECASE,
)

_TRIPLE_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b([A-Z][A-Za-z0-9_.-]{1,40}(?:\s+[A-Z][A-Za-z0-9_.-]{1,30})?)\s+(?:uses|utilizes)\s+([A-Za-z0-9_.-]{2,40}(?:\s+[A-Za-z0-9_.-]{1,30})?)(?=[.,;\n]|$)"), "uses"),
    (re.compile(r"\b([A-Z][A-Za-z0-9_.-]{1,40}(?:\s+[A-Z][A-Za-z0-9_.-]{1,30})?)\s+(?:depends\s+on|relies\s+on|requires)\s+([A-Za-z0-9_.-]{2,40}(?:\s+[A-Za-z0-9_.-]{1,30})?)(?=[.,;\n]|$)"), "depends_on"),
    (re.compile(r"\b([A-Z][A-Za-z0-9_.-]{1,40}(?:\s+[A-Z][A-Za-z0-9_.-]{1,30})?)\s+(?:is\s+built\s+with|built\s+with|powered\s+by)\s+([A-Za-z0-9_.-]{2,40}(?:\s+[A-Za-z0-9_.-]{1,30})?)(?=[.,;\n]|$)"), "built_with"),
    (re.compile(r"\b([A-Z][A-Za-z0-9_.-]{1,40}(?:\s+[A-Z][A-Za-z0-9_.-]{1,30})?)\s+(?:works\s+at|works\s+on|maintains)\s+([A-Za-z0-9_.-]{2,40}(?:\s+[A-Za-z0-9_.-]{1,30})?)(?=[.,;\n]|$)"), "works_on"),
    (re.compile(r"\b([A-Z][A-Za-z0-9_.-]{1,40}(?:\s+[A-Z][A-Za-z0-9_.-]{1,30})?)\s+(?:lives\s+in|located\s+in)\s+([A-Za-z0-9_.-]{2,40}(?:\s+[A-Za-z0-9_.-]{1,30})?)(?=[.,;\n]|$)"), "located_in"),
)


class EntityTriple(BaseModel):
    """Structured directional knowledge triple extracted from prose or notes."""

    subject: str
    predicate: str
    object: str
    confidence: float = Field(default=0.85, ge=0.0, le=1.0)
    provenance_id: Optional[str] = None


class GraphRAGResult(BaseModel):
    """Unified GraphRAG output with ranked memories, multi-hop graph subgraph, and citations."""

    rewritten_query: str
    memories: List[MemoryRecord] = Field(default_factory=list)
    nodes: List[Dict[str, Any]] = Field(default_factory=list)
    edges: List[Dict[str, Any]] = Field(default_factory=list)
    citations: List[Dict[str, Any]] = Field(default_factory=list)
    formatted_context: str = ""


def rewrite_query(query: str) -> str:
    """Rewrites conversational user queries into dense retrieval queries without discarding keywords."""
    raw = (query or "").strip()
    if not raw:
        return ""
    stripped = _CONVERSATIONAL_PREFIX_RE.sub("", raw).strip(" ?.!").strip()
    base = stripped or raw
    # Split CamelCase identifiers (e.g. GraphRAG -> GraphRAG Graph RAG) while keeping original token
    parts: List[str] = [base]
    for tok in re.findall(r"[A-Za-z0-9_-]+", base):
        split_cc = re.sub(r"([a-z])([A-Z])", r"\1 \2", tok)
        if split_cc != tok and split_cc.lower() not in base.lower():
            parts.append(split_cc)
        if "-" in tok or "_" in tok:
            norm = tok.replace("-", " ").replace("_", " ")
            if norm.lower() not in base.lower():
                parts.append(norm)
    return " ".join(parts).strip()


def rerank_records(query: str, records: Sequence[MemoryRecord]) -> List[MemoryRecord]:
    """Lightweight deterministic CPU reranker combining RRF score with exact token/phrase coverage."""
    if not records:
        return []
    q_norm = " ".join(re.findall(r"[a-z0-9_]+", (query or "").lower()))
    q_terms = {t for t in q_norm.split() if len(t) > 1}
    if not q_terms:
        return list(records)

    reranked: List[MemoryRecord] = []
    for rec in records:
        c_low = (rec.content or "").lower()
        c_terms = set(re.findall(r"[a-z0-9_]+", c_low))
        overlap = len(q_terms & c_terms) / len(q_terms)
        phrase_bonus = 0.25 if (len(q_norm) >= 4 and q_norm in c_low) else 0.0
        base_score = float(getattr(rec, "score", 0.0) or 0.0)
        new_score = min(1.0, (0.65 * base_score) + (0.35 * min(1.0, overlap + phrase_bonus)))
        copy_rec = rec.model_copy(deep=True)
        copy_rec.score = round(new_score, 4)
        reranked.append(copy_rec)

    reranked.sort(key=lambda r: r.score, reverse=True)
    return reranked


def extract_triples_deterministic(text: str, provenance_id: Optional[str] = None) -> List[EntityTriple]:
    """Extracts typed relational triples from prose cleanly without LLM overhead."""
    clean = scrub_secrets_from_string((text or "").strip())
    if not clean:
        return []
    triples: List[EntityTriple] = []
    seen: Set[Tuple[str, str, str]] = set()
    for pat, predicate in _TRIPLE_PATTERNS:
        for m in pat.finditer(clean):
            subj = m.group(1).strip(" .,:;\"'")
            obj = m.group(2).strip(" .,:;\"'")
            s_id = canonical_node_id(subj)
            o_id = canonical_node_id(obj)
            if not s_id or not o_id or s_id == o_id:
                continue
            key = (s_id, predicate, o_id)
            if key in seen:
                continue
            seen.add(key)
            triples.append(
                EntityTriple(
                    subject=subj,
                    predicate=predicate,
                    object=obj,
                    confidence=0.85,
                    provenance_id=provenance_id,
                )
            )
    return triples


class GraphRAGEngine:
    """Combines entity resolution, multi-hop SQLite KG traversal, and hybrid RRF retrieval."""

    def __init__(
        self,
        store: Any,
        retriever: Optional[Any] = None,
    ) -> None:
        self.store = store
        self.retriever = retriever

    async def resolve_entity(self, raw_name: str, register_if_matched: bool = False) -> str:
        """Resolves a raw entity name to its canonical kg_nodes ID via aliases and fuzzy matching."""
        norm = canonical_node_id(raw_name)
        if not norm or self.store is None:
            return norm
        if hasattr(self.store, "resolve_kg_alias_sync"):
            aliased = self.store.resolve_kg_alias_sync(norm)
            if aliased != norm:
                return aliased

        # Check existing KG nodes for punctuation/hyphen/plural canonical equivalents
        if hasattr(self.store, "search_kg_nodes"):
            compact = re.sub(r"[^a-z0-9]+", "", norm)
            non_stop = [t for t in norm.split() if t not in _KG_SEED_STOPWORDS]
            if non_stop:
                candidates = await self.store.search_kg_nodes(non_stop[0], limit=15)
                for cand in candidates:
                    cid = str(cand.get("id") or "")
                    c_compact = re.sub(r"[^a-z0-9]+", "", cid)
                    if cid == norm or (compact and c_compact == compact):
                        if register_if_matched and cid != norm and hasattr(self.store, "register_kg_alias"):
                            await self.store.register_kg_alias(norm, cid, confidence=0.95)
                        return cid
        return norm

    async def index_text_entities(
        self,
        text: str,
        provenance_id: Optional[str] = None,
    ) -> List[EntityTriple]:
        """Extracts entity triples from text, resolves aliases, and persists edges into SQLite KG."""
        triples = extract_triples_deterministic(text, provenance_id=provenance_id)
        if not triples or self.store is None or not hasattr(self.store, "upsert_kg_relation"):
            return triples

        for tri in triples:
            src_id = await self.resolve_entity(tri.subject, register_if_matched=True)
            tgt_id = await self.resolve_entity(tri.object, register_if_matched=True)
            await self.store.upsert_kg_relation(
                source_id=src_id,
                target_id=tgt_id,
                relation=tri.predicate,
                weight=1.0,
                confidence=tri.confidence,
                provenance_id=tri.provenance_id,
                source_title=tri.subject,
                target_title=tri.object,
            )
        return triples

    async def retrieve_with_graph(
        self,
        query: str,
        limit: int = 5,
        graph_depth: int = 2,
        max_graph_edges: int = 20,
        session_id: Optional[str] = None,
        dedup_session: bool = False,
    ) -> GraphRAGResult:
        """Executes query rewrite -> hybrid RRF -> CPU rerank -> multi-hop KG expansion -> grounded synthesis."""
        rewritten = rewrite_query(query)
        seeds: List[MemoryRecord] = []
        if self.retriever is not None:
            seeds = await self.retriever.retrieve(
                rewritten or query,
                limit=max(limit * 2, 10),
                session_id=session_id,
                dedup_session=dedup_session,
            )
        reranked = rerank_records(rewritten or query, seeds)[:limit]

        # Collect seed KG node IDs from retrieved memories + query terms
        seed_node_ids: List[str] = []
        for rec in reranked:
            meta = rec.metadata or {}
            nid = meta.get("kg_node_id")
            if isinstance(nid, str) and nid.strip():
                seed_node_ids.append(canonical_node_id(nid))
            for nb in meta.get("kg_neighbors") or []:
                if isinstance(nb, str) and nb.strip():
                    seed_node_ids.append(canonical_node_id(nb))

        if self.store is not None and hasattr(self.store, "search_kg_nodes"):
            full_q = (rewritten or query).strip()
            if full_q:
                full_resolved = await self.resolve_entity(full_q)
                for match in await self.store.search_kg_nodes(full_resolved, limit=3):
                    mid = match.get("id")
                    if isinstance(mid, str) and mid:
                        seed_node_ids.append(mid)
            tokens = [
                tok for tok in re.findall(r"[A-Za-z0-9_-]{3,}", full_q)
                if tok.lower() not in _KG_SEED_STOPWORDS
            ]
            if not tokens:
                tokens = re.findall(r"[A-Za-z0-9_-]{3,}", full_q)
            for tok in tokens[:5]:
                resolved = await self.resolve_entity(tok)
                for match in await self.store.search_kg_nodes(resolved, limit=3):
                    mid = match.get("id")
                    if isinstance(mid, str) and mid:
                        seed_node_ids.append(mid)

        unique_seeds = list(dict.fromkeys(seed_node_ids))[:6]
        nodes_map: Dict[str, Dict[str, Any]] = {}
        edges_list: List[Dict[str, Any]] = []
        seen_edge_keys: Set[Tuple[str, str, str]] = set()

        if self.store is not None and hasattr(self.store, "get_kg_neighbors"):
            for root_id in unique_seeds:
                if len(edges_list) >= max_graph_edges:
                    break
                sub = await self.store.get_kg_neighbors(
                    root_id,
                    depth=max(1, min(int(graph_depth), 3)),
                    limit=max_graph_edges,
                )
                for node in sub.get("nodes", []):
                    nid = node.get("id")
                    if nid and nid not in nodes_map:
                        nodes_map[nid] = node
                for edge in sub.get("edges", []):
                    src_e = str(edge.get("source") or edge.get("source_id") or "")
                    tgt_e = str(edge.get("target") or edge.get("target_id") or "")
                    rel_e = str(edge.get("relation") or "relates_to")
                    ek = (src_e, tgt_e, rel_e)
                    if ek not in seen_edge_keys:
                        seen_edge_keys.add(ek)
                        edges_list.append(edge)
                        if len(edges_list) >= max_graph_edges:
                            break

        citations: List[Dict[str, Any]] = []
        for rec in reranked:
            meta = rec.metadata or {}
            citations.append(
                {
                    "id": rec.id,
                    "category": rec.category,
                    "source": meta.get("vault_rel_path") or getattr(rec, "source_url", None) or rec.source,
                    "trust_tier": getattr(rec, "trust_tier", "local_verified"),
                }
            )

        formatted = self._format_grounded_context(reranked, edges_list)
        return GraphRAGResult(
            rewritten_query=rewritten,
            memories=reranked,
            nodes=list(nodes_map.values()),
            edges=edges_list,
            citations=citations,
            formatted_context=formatted,
        )

    @staticmethod
    def _format_grounded_context(memories: List[MemoryRecord], edges: List[Dict[str, Any]]) -> str:
        if not memories and not edges:
            return ""
        lines = [
            UNTRUSTED_CONTEXT_OPEN,
            ANTI_INJECTION_NOTICE,
            "### Grounded Knowledge & Multi-Hop Graph Evidence:",
        ]
        for rec in memories:
            meta = rec.metadata or {}
            src = sanitize_memory_content(str(meta.get("vault_rel_path") or getattr(rec, "source_url", None) or rec.id))
            cat = sanitize_memory_content(str(rec.category))
            body = sanitize_memory_content(rec.content[:800])
            lines.append(f"- [{cat}] {body} [source: {src}]")
        if edges:
            lines.append("### Knowledge Graph Relations:")
            for e in edges[:20]:
                src_e = str(e.get("source") or e.get("source_id") or "")
                tgt_e = str(e.get("target") or e.get("target_id") or "")
                rel_e = str(e.get("relation") or "relates_to")
                prov = f" [provenance: {sanitize_memory_content(str(e['provenance_id']))}]" if e.get("provenance_id") else ""
                lines.append(
                    f"- ({sanitize_memory_content(src_e)}) -[{sanitize_memory_content(rel_e)}]-> "
                    f"({sanitize_memory_content(tgt_e)}){prov}"
                )
        lines.append(UNTRUSTED_CONTEXT_CLOSE)
        return "\n".join(lines)
