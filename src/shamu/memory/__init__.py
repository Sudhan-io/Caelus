"""SHAMU Memory Subsystem: Zero-daemon persistent storage and hybrid retrieval."""

from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.memory.embedding import (
    EmbeddingEngine,
    MockEmbeddingBackend,
    normalize_vector,
    cosine_similarity,
)

__all__ = [
    "SQLiteMemoryStore",
    "EmbeddingEngine",
    "MockEmbeddingBackend",
    "normalize_vector",
    "cosine_similarity",
]

