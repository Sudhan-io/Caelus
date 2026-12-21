"""Zero-daemon SQLite memory store with FTS5 lexical search and vector storage."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import math
import queue
import re
import sqlite3
import struct
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from caelus.config import MemoryConfig
from caelus.memory.hybrid import enforce_persisted_content_bounds
from caelus.security.audit_ledger import sanitize_audit_arguments
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.types import MemoryRecord, ChatMessage, Role, ToolCall, strip_images_from_content


class SQLiteMemoryStore:
    """Thread-safe, zero-daemon SQLite storage engine with FTS5 BM25 and vector search."""

    def __init__(self, config: MemoryConfig, tombstone_ledger: Optional[Any] = None) -> None:
        self.config = config
        self.tombstone_ledger = tombstone_ledger
        db_p = config.resolved_db_path if hasattr(config, "resolved_db_path") else Path(config.db_path)
        self.db_path = Path(db_p)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._closed = False
        self._read_pool: "queue.LifoQueue[sqlite3.Connection]" = queue.LifoQueue(maxsize=4)
        self._writer_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="caelus-sqlite-writer")

        self._fts_available = False
        self._write_count = 0
        self._checkpoint_interval = 50
        self._reconcile_done = False
        self._conn: Optional[sqlite3.Connection] = None
        try:
            self._conn = self._open_connection()
            self._init_db()
        except Exception:
            self.close()
            raise

    def _open_connection(self, read_only: bool = False) -> sqlite3.Connection:
        """Opens a SQLite connection configured with busy_timeout=30000 and WAL journal mode."""
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
            isolation_level=None,  # Autocommit mode with explicit transactions
        )
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        try:
            cur.execute("PRAGMA busy_timeout = 30000;")
            if not read_only:
                cur.execute("PRAGMA journal_mode = WAL;")
                cur.execute("PRAGMA foreign_keys = ON;")
            cur.execute("PRAGMA synchronous = NORMAL;")
            if read_only:
                cur.execute("PRAGMA query_only = ON;")
        finally:
            cur.close()
        return conn

    @contextmanager
    def _reader_conn(self) -> Iterator[sqlite3.Connection]:
        """Borrows a read-only (`PRAGMA query_only=ON`) connection from the reader pool."""
        with self._lock:
            if self._closed or self._conn is None:
                raise RuntimeError("Database connection is closed.")
            try:
                conn = self._read_pool.get_nowait()
            except queue.Empty:
                conn = None
        if conn is None:
            conn = self._open_connection(read_only=True)
        try:
            yield conn
        finally:
            with self._lock:
                should_close = self._closed
                if not should_close:
                    try:
                        self._read_pool.put_nowait(conn)
                    except queue.Full:
                        should_close = True
            if should_close:
                try:
                    conn.close()
                except Exception:
                    pass

    async def _run_write(self, fn: Callable[..., Any], *args: Any) -> Any:
        """Executes a synchronous write operation on the serialized single-writer queue."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self._writer_executor, fn, *args)

    def _init_db(self) -> None:
        """Initializes tables, PRAGMAs, and FTS5 virtual tables."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("PRAGMA busy_timeout = 30000;")
                cur.execute("PRAGMA journal_mode = WAL;")
                cur.execute("PRAGMA synchronous = NORMAL;")
                cur.execute("PRAGMA foreign_keys = ON;")

                # Base memories table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS memories (
                        id TEXT PRIMARY KEY,
                        content TEXT NOT NULL,
                        source TEXT NOT NULL,
                        category TEXT NOT NULL,
                        metadata TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        trust_tier TEXT NOT NULL DEFAULT 'local_verified',
                        source_url TEXT,
                        fetched_at REAL,
                        content_sha256 TEXT,
                        memory_type TEXT NOT NULL DEFAULT 'semantic',
                        confidence REAL NOT NULL DEFAULT 1.0,
                        salience REAL NOT NULL DEFAULT 0.5,
                        valid_from REAL,
                        valid_until REAL,
                        superseded_by TEXT
                    );
                """)
                existing_cols = {r[1] for r in cur.execute("PRAGMA table_info(memories);").fetchall()}
                for col_name, col_def in (
                    ("trust_tier", "TEXT NOT NULL DEFAULT 'local_verified'"),
                    ("source_url", "TEXT"),
                    ("fetched_at", "REAL"),
                    ("content_sha256", "TEXT"),
                    ("memory_type", "TEXT NOT NULL DEFAULT 'semantic'"),
                    ("confidence", "REAL NOT NULL DEFAULT 1.0"),
                    ("salience", "REAL NOT NULL DEFAULT 0.5"),
                    ("valid_from", "REAL"),
                    ("valid_until", "REAL"),
                    ("superseded_by", "TEXT"),
                ):
                    if col_name not in existing_cols:
                        cur.execute(f"ALTER TABLE memories ADD COLUMN {col_name} {col_def};")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_memories_superseded ON memories(superseded_by);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_memories_type ON memories(memory_type);")

                # Embeddings storage table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS embeddings (
                        memory_id TEXT PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE,
                        vector BLOB NOT NULL,
                        dims INTEGER NOT NULL
                    );
                """)

                # Performance indexes for fast filtering and batch lookups
                cur.execute("CREATE INDEX IF NOT EXISTS idx_embeddings_dims ON embeddings(dims);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_memories_created_at ON memories(created_at);")

                # Active conversation session persistence table
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS active_sessions (
                        session_id TEXT NOT NULL,
                        sequence INTEGER NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT,
                        name TEXT,
                        tool_calls TEXT,
                        tool_call_id TEXT,
                        role_id TEXT NOT NULL DEFAULT 'companion',
                        created_at REAL NOT NULL,
                        PRIMARY KEY (session_id, sequence)
                    );
                """)
                cur.execute("PRAGMA table_info(active_sessions);")
                act_cols = {row["name"] for row in cur.fetchall()}
                if "role_id" not in act_cols:
                    try:
                        cur.execute("ALTER TABLE active_sessions ADD COLUMN role_id TEXT NOT NULL DEFAULT 'companion';")
                    except Exception:
                        pass
                cur.execute("CREATE INDEX IF NOT EXISTS idx_active_sessions_id ON active_sessions(session_id);")

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS session_roles (
                        session_id TEXT PRIMARY KEY,
                        role_id TEXT NOT NULL DEFAULT 'companion',
                        companion_id TEXT,
                        updated_at REAL NOT NULL
                    );
                """)

                # Incremental session summaries for non-destructive Stage 2 compaction
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS session_summaries (
                        session_id TEXT PRIMARY KEY,
                        summary TEXT NOT NULL,
                        message_count INTEGER NOT NULL,
                        updated_at REAL NOT NULL
                    );
                """)

                # Provenance & supersession lineage edges for autoDream consolidation
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS memory_lineage (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source_id TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        reason TEXT,
                        created_at REAL NOT NULL
                    );
                """)
                cur.execute("CREATE INDEX IF NOT EXISTS idx_lineage_source ON memory_lineage(source_id);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_lineage_target ON memory_lineage(target_id);")

                # Knowledge Graph nodes and edges (Obsidian wikilinks, tags, entities)
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS kg_nodes (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        node_type TEXT NOT NULL DEFAULT 'note',
                        vault_rel_path TEXT,
                        tags TEXT NOT NULL DEFAULT '[]',
                        frontmatter TEXT NOT NULL DEFAULT '{}',
                        content_hash TEXT,
                        updated_at REAL NOT NULL
                    );
                """)
                cur.execute("CREATE INDEX IF NOT EXISTS idx_kg_nodes_type ON kg_nodes(node_type);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_kg_nodes_path ON kg_nodes(vault_rel_path);")

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS kg_edges (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source_id TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        relation TEXT NOT NULL DEFAULT 'wikilink',
                        weight REAL NOT NULL DEFAULT 1.0,
                        vault_rel_path TEXT,
                        created_at REAL NOT NULL,
                        confidence REAL NOT NULL DEFAULT 1.0,
                        valid_from REAL,
                        valid_until REAL,
                        provenance_id TEXT,
                        UNIQUE(source_id, target_id, relation)
                    );
                """)
                existing_edge_cols = {r[1] for r in cur.execute("PRAGMA table_info(kg_edges);").fetchall()}
                for col_name, col_def in (
                    ("confidence", "REAL NOT NULL DEFAULT 1.0"),
                    ("valid_from", "REAL"),
                    ("valid_until", "REAL"),
                    ("provenance_id", "TEXT"),
                ):
                    if col_name not in existing_edge_cols:
                        cur.execute(f"ALTER TABLE kg_edges ADD COLUMN {col_name} {col_def};")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_kg_edges_source ON kg_edges(source_id);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_kg_edges_target ON kg_edges(target_id);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_kg_edges_path ON kg_edges(vault_rel_path);")

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS kg_aliases (
                        alias_id TEXT PRIMARY KEY,
                        canonical_id TEXT NOT NULL,
                        confidence REAL NOT NULL DEFAULT 1.0,
                        created_at REAL NOT NULL
                    );
                """)
                cur.execute("CREATE INDEX IF NOT EXISTS idx_kg_aliases_canon ON kg_aliases(canonical_id);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_kg_edges_target ON kg_edges(target_id);")

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS procedural_skills (
                        id TEXT PRIMARY KEY,
                        trigger_pattern TEXT NOT NULL,
                        steps_json TEXT NOT NULL,
                        success_count INTEGER NOT NULL DEFAULT 0,
                        last_used_at REAL,
                        verified INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        failure_count INTEGER NOT NULL DEFAULT 0,
                        last_error TEXT DEFAULT '',
                        version INTEGER NOT NULL DEFAULT 1
                    );
                """)
                existing_skill_cols = {r[1] for r in cur.execute("PRAGMA table_info(procedural_skills);").fetchall()}
                for col_name, col_def in (
                    ("failure_count", "INTEGER NOT NULL DEFAULT 0"),
                    ("last_error", "TEXT DEFAULT ''"),
                    ("version", "INTEGER NOT NULL DEFAULT 1"),
                ):
                    if col_name not in existing_skill_cols:
                        cur.execute(f"ALTER TABLE procedural_skills ADD COLUMN {col_name} {col_def};")

                cur.execute("""
                    CREATE TABLE IF NOT EXISTS learnings (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        source_tool TEXT DEFAULT '',
                        error_text TEXT DEFAULT '',
                        resolution TEXT DEFAULT '',
                        skill_id TEXT DEFAULT '',
                        promoted_to_skill INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL
                    );
                """)
                cur.execute("CREATE INDEX IF NOT EXISTS idx_learnings_created ON learnings(created_at DESC);")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_learnings_kind ON learnings(kind);")

                # Check FTS5 availability
                if self.config.fts_enabled:
                    try:
                        cur.execute("CREATE VIRTUAL TABLE IF NOT EXISTS _test_fts USING fts5(txt);")
                        cur.execute("DROP TABLE _test_fts;")
                        # FTS5 works; create memories_fts virtual table
                        cur.execute("""
                            CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                                id UNINDEXED,
                                content,
                                tokenize='porter unicode61'
                            );
                        """)
                        self._fts_available = True
                    except sqlite3.OperationalError:
                        self._fts_available = False
                else:
                    self._fts_available = False
            finally:
                cur.close()

    def is_fts_available(self) -> bool:
        """Returns True if FTS5 is active and available."""
        return self._fts_available

    def _sanitize_fts_query(self, query: str) -> Optional[str]:
        """Sanitizes user input to prevent FTS5 syntax errors with special chars and booleans."""
        if not query or not query.strip():
            return None

        # Extract alphanumeric terms preserving unicode
        tokens = re.findall(r"[\w]+", query, flags=re.UNICODE)
        # Exclude bare FTS5 reserved keywords if isolated
        reserved = {"NOT", "AND", "OR", "NEAR"}
        valid_terms = [t for t in tokens if t.upper() not in reserved]

        if not valid_terms:
            return None

        # Format as prefix tokens joined with OR so multi-word conversational queries rank by term overlap
        formatted = " OR ".join(f'"{term}"*' for term in valid_terms)
        return formatted

    async def store(
        self,
        record: MemoryRecord,
        embedding: Optional[List[float]] = None,
        deduplicate: bool = False,
        similarity_threshold: float = 0.92,
    ) -> str:
        """Stores or updates a memory record and its optional embedding vector.

        If deduplicate=True and embedding is provided, checks existing records for cosine
        similarity >= similarity_threshold (default 0.92). If a duplicate is detected,
        updates and merges with the existing record instead of creating a duplicate.
        """
        return await self._run_write(
            self._sync_store, record, embedding, deduplicate, similarity_threshold
        )

    async def store_with_deduplication(
        self,
        record: MemoryRecord,
        embedding: Optional[List[float]] = None,
        similarity_threshold: float = 0.92,
    ) -> Tuple[str, bool]:
        """Stores a memory record with vector similarity deduplication, returning (target_id, is_merged)."""
        return await self._run_write(
            self._sync_store_with_deduplication, record, embedding, similarity_threshold
        )

    def _sync_store_with_deduplication(
        self,
        record: MemoryRecord,
        embedding: Optional[List[float]] = None,
        similarity_threshold: float = 0.92,
    ) -> Tuple[str, bool]:
        """Synchronously stores with deduplication, returning (target_id, is_merged)."""
        target_id, is_merged = self._find_deduplication_target(record, embedding, similarity_threshold)
        stored_id = self._sync_store(
            record,
            embedding=embedding,
            deduplicate=False,
            _override_target_id=target_id if is_merged else None,
            _is_merged=is_merged,
        )
        return stored_id, is_merged

    def _find_deduplication_target(
        self,
        record: MemoryRecord,
        embedding: Optional[List[float]],
        similarity_threshold: float = 0.92,
    ) -> Tuple[str, bool]:
        """Finds if an existing memory record has cosine similarity >= similarity_threshold."""
        if embedding is None or len(embedding) == 0:
            return record.id, False

        top_matches = self._sync_search_vector(embedding, limit=1)
        if top_matches:
            best_match = top_matches[0]
            if best_match.score >= similarity_threshold and best_match.id != record.id:
                return best_match.id, True
        return record.id, False

    def _sync_store(
        self,
        record: MemoryRecord,
        embedding: Optional[List[float]] = None,
        deduplicate: bool = False,
        similarity_threshold: float = 0.92,
        _override_target_id: Optional[str] = None,
        _is_merged: bool = False,
    ) -> str:
        target_id = _override_target_id or record.id
        is_merged = _is_merged

        if deduplicate and not _override_target_id:
            target_id, is_merged = self._find_deduplication_target(record, embedding, similarity_threshold)

        metadata_dict = dict(record.metadata or {})
        if is_merged:
            # Fetch existing metadata to merge
            existing = self._sync_get(target_id)
            if existing and existing.metadata:
                merged_meta = dict(existing.metadata)
                merged_meta.update(metadata_dict)
                metadata_dict = merged_meta
            metadata_dict["deduplicated"] = True
            metadata_dict["merged_from_id"] = record.id
            metadata_dict["update_count"] = metadata_dict.get("update_count", 1) + 1
            metadata_dict["last_merged_at"] = time.time()

        clean_content = enforce_persisted_content_bounds(record.content)
        if self.tombstone_ledger is not None and self.tombstone_ledger.is_tombstoned(target_id, clean_content):
            return target_id

        metadata_str = json.dumps(metadata_dict, ensure_ascii=False)
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                valid_from_val = record.valid_from if record.valid_from is not None else record.created_at
                cur.execute(
                    """
                    INSERT INTO memories (
                        id, content, source, category, metadata, created_at,
                        trust_tier, source_url, fetched_at, content_sha256,
                        memory_type, confidence, salience, valid_from, valid_until, superseded_by
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        content=excluded.content,
                        source=excluded.source,
                        category=excluded.category,
                        metadata=excluded.metadata,
                        created_at=excluded.created_at,
                        trust_tier=excluded.trust_tier,
                        source_url=excluded.source_url,
                        fetched_at=excluded.fetched_at,
                        content_sha256=excluded.content_sha256,
                        memory_type=excluded.memory_type,
                        confidence=excluded.confidence,
                        salience=excluded.salience,
                        valid_from=excluded.valid_from,
                        valid_until=excluded.valid_until,
                        superseded_by=excluded.superseded_by;
                    """,
                    (
                        target_id,
                        clean_content,
                        record.source,
                        record.category,
                        metadata_str,
                        record.created_at,
                        record.trust_tier,
                        record.source_url,
                        record.fetched_at,
                        record.content_sha256,
                        getattr(record, "memory_type", "semantic") or "semantic",
                        float(getattr(record, "confidence", 1.0)),
                        float(getattr(record, "salience", 0.5)),
                        valid_from_val,
                        getattr(record, "valid_until", None),
                        getattr(record, "superseded_by", None),
                    ),
                )

                if self._fts_available:
                    # Update FTS5 index: delete existing then insert
                    cur.execute("DELETE FROM memories_fts WHERE id = ?;", (target_id,))
                    cur.execute(
                        "INSERT INTO memories_fts (id, content) VALUES (?, ?);",
                        (target_id, clean_content),
                    )

                if embedding is not None and len(embedding) > 0:
                    blob = struct.pack(f"{len(embedding)}f", *embedding)
                    cur.execute(
                        """
                        INSERT INTO embeddings (memory_id, vector, dims)
                        VALUES (?, ?, ?)
                        ON CONFLICT(memory_id) DO UPDATE SET
                            vector=excluded.vector,
                            dims=excluded.dims;
                        """,
                        (target_id, blob, len(embedding)),
                    )
                cur.execute("COMMIT;")
                self._write_count += 1
                if self._write_count >= self._checkpoint_interval:
                    self._sync_checkpoint()
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()
        return target_id

    async def store_batch(self, records: List[Any]) -> None:
        """Stores multiple memory records in a single database transaction."""
        await self._run_write(self._sync_store_batch, records)

    def _sync_store_batch(self, records: List[Any]) -> None:
        if not records:
            return
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                for item in records:
                    if isinstance(item, tuple):
                        record, embedding = item
                    else:
                        record, embedding = item, None

                    clean_content = enforce_persisted_content_bounds(record.content)
                    if self.tombstone_ledger is not None and self.tombstone_ledger.is_tombstoned(record.id, clean_content):
                        continue

                    metadata_str = json.dumps(record.metadata or {}, ensure_ascii=False)
                    valid_from_val = record.valid_from if record.valid_from is not None else record.created_at
                    cur.execute(
                        """
                        INSERT INTO memories (
                            id, content, source, category, metadata, created_at,
                            trust_tier, source_url, fetched_at, content_sha256,
                            memory_type, confidence, salience, valid_from, valid_until, superseded_by
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            content=excluded.content,
                            source=excluded.source,
                            category=excluded.category,
                            metadata=excluded.metadata,
                            created_at=excluded.created_at,
                            trust_tier=excluded.trust_tier,
                            source_url=excluded.source_url,
                            fetched_at=excluded.fetched_at,
                            content_sha256=excluded.content_sha256,
                            memory_type=excluded.memory_type,
                            confidence=excluded.confidence,
                            salience=excluded.salience,
                            valid_from=excluded.valid_from,
                            valid_until=excluded.valid_until,
                            superseded_by=excluded.superseded_by;
                        """,
                        (
                            record.id,
                            clean_content,
                            record.source,
                            record.category,
                            metadata_str,
                            record.created_at,
                            record.trust_tier,
                            record.source_url,
                            record.fetched_at,
                            record.content_sha256,
                            getattr(record, "memory_type", "semantic") or "semantic",
                            float(getattr(record, "confidence", 1.0)),
                            float(getattr(record, "salience", 0.5)),
                            valid_from_val,
                            getattr(record, "valid_until", None),
                            getattr(record, "superseded_by", None),
                        ),
                    )

                    if self._fts_available:
                        cur.execute("DELETE FROM memories_fts WHERE id = ?;", (record.id,))
                        cur.execute(
                            "INSERT INTO memories_fts (id, content) VALUES (?, ?);",
                            (record.id, clean_content),
                        )

                    if embedding is not None and len(embedding) > 0:
                        blob = struct.pack(f"{len(embedding)}f", *embedding)
                        cur.execute(
                            """
                            INSERT INTO embeddings (memory_id, vector, dims)
                            VALUES (?, ?, ?)
                            ON CONFLICT(memory_id) DO UPDATE SET
                                vector=excluded.vector,
                                dims=excluded.dims;
                            """,
                            (record.id, blob, len(embedding)),
                        )
                cur.execute("COMMIT;")
                self._write_count += 1
                if self._write_count >= self._checkpoint_interval:
                    self._sync_checkpoint()
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    @staticmethod
    def _row_to_memory_record(row: sqlite3.Row, score: Optional[float] = None) -> MemoryRecord:
        keys = row.keys()
        raw_tier = row["trust_tier"] if "trust_tier" in keys and row["trust_tier"] else "local_verified"
        trust_tier = raw_tier if raw_tier in ("local_verified", "web_cited", "untrusted_external") else "untrusted_external"
        raw_mtype = row["memory_type"] if "memory_type" in keys and row["memory_type"] else "semantic"
        mtype = raw_mtype if raw_mtype in ("working", "episodic", "semantic", "procedural") else "semantic"
        kwargs: Dict[str, Any] = {
            "id": row["id"],
            "content": row["content"],
            "source": row["source"],
            "category": row["category"],
            "metadata": json.loads(row["metadata"]),
            "created_at": row["created_at"],
            "trust_tier": trust_tier,
            "source_url": row["source_url"] if "source_url" in keys else None,
            "fetched_at": row["fetched_at"] if "fetched_at" in keys else None,
            "content_sha256": row["content_sha256"] if "content_sha256" in keys else None,
            "memory_type": mtype,
            "confidence": float(row["confidence"]) if ("confidence" in keys and row["confidence"] is not None) else 1.0,
            "salience": float(row["salience"]) if ("salience" in keys and row["salience"] is not None) else 0.5,
            "valid_from": row["valid_from"] if "valid_from" in keys else None,
            "valid_until": row["valid_until"] if "valid_until" in keys else None,
            "superseded_by": row["superseded_by"] if "superseded_by" in keys else None,
        }
        if score is not None:
            kwargs["score"] = score
        return MemoryRecord(**kwargs)

    async def get(self, record_id: str) -> Optional[MemoryRecord]:
        """Retrieves a memory record by ID."""
        return await asyncio.to_thread(self._sync_get, record_id)

    def _is_tombstoned_record(self, rec: Optional[MemoryRecord]) -> bool:
        """Fail-closed read guard preventing tombstoned records from surfacing before reconcile finishes."""
        if rec is None or self._reconcile_done or self.tombstone_ledger is None:
            return False
        try:
            return bool(self.tombstone_ledger.is_tombstoned(rec.id, rec.content))
        except Exception:
            return False

    def _filter_tombstoned(self, records: List[MemoryRecord]) -> List[MemoryRecord]:
        if self._reconcile_done or self.tombstone_ledger is None or not records:
            return records
        return [r for r in records if not self._is_tombstoned_record(r)]

    def _sync_get(self, record_id: str) -> Optional[MemoryRecord]:
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT id, content, source, category, metadata, created_at, trust_tier, source_url, fetched_at, content_sha256, memory_type, confidence, salience, valid_from, valid_until, superseded_by FROM memories WHERE id = ?;",
                    (record_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                rec = self._row_to_memory_record(row)
                return None if self._is_tombstoned_record(rec) else rec
            finally:
                cur.close()

    async def get_records_by_ids(self, record_ids: List[str]) -> List[MemoryRecord]:
        """Retrieves multiple memory records by their IDs in a single batch query (eliminating N+1 queries)."""
        return await asyncio.to_thread(self._sync_get_records_by_ids, record_ids)

    def _sync_get_records_by_ids(self, record_ids: List[str]) -> List[MemoryRecord]:
        """Synchronously retrieves multiple memory records using a chunked IN clause batch query."""
        if not record_ids:
            return []

        # Deduplicate while preserving order of first appearance
        unique_ids = list(dict.fromkeys(record_ids))
        records_by_id: Dict[str, MemoryRecord] = {}

        chunk_size = 500
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                for i in range(0, len(unique_ids), chunk_size):
                    chunk = unique_ids[i : i + chunk_size]
                    placeholders = ",".join("?" for _ in chunk)
                    query = f"""
                        SELECT id, content, source, category, metadata, created_at, trust_tier, source_url, fetched_at, content_sha256, memory_type, confidence, salience, valid_from, valid_until, superseded_by
                        FROM memories
                        WHERE id IN ({placeholders});
                    """
                    cur.execute(query, chunk)
                    rows = cur.fetchall()
                    for row in rows:
                        records_by_id[row["id"]] = self._row_to_memory_record(row)
            finally:
                cur.close()

        results: List[MemoryRecord] = []
        for rid in unique_ids:
            if rid in records_by_id:
                results.append(records_by_id[rid])
        return self._filter_tombstoned(results)

    async def delete(self, record_id: str) -> bool:
        """Deletes a memory record and any associated embedding."""
        return await self._run_write(self._sync_delete, record_id)

    def _sync_delete(self, record_id: str) -> bool:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                prev_row = cur.execute(
                    "SELECT content, metadata, source_url FROM memories WHERE id = ?;",
                    (record_id,),
                ).fetchone()
                cur.execute("DELETE FROM memories WHERE id = ?;", (record_id,))
                changes = cur.rowcount
                if self._fts_available:
                    cur.execute("DELETE FROM memories_fts WHERE id = ?;", (record_id,))
                cur.execute("DELETE FROM embeddings WHERE memory_id = ?;", (record_id,))
                if changes > 0:
                    vault_rel = ""
                    if prev_row and prev_row["metadata"]:
                        try:
                            vault_rel = str(json.loads(prev_row["metadata"]).get("vault_rel_path", ""))
                        except Exception:
                            pass
                    if vault_rel:
                        self._purge_kg_for_vault_rel_paths(cur, {vault_rel})
                    if self.tombstone_ledger is not None:
                        prev_content = str(prev_row["content"]) if prev_row else ""
                        source_uri = str(prev_row["source_url"] or "") if prev_row else ""
                        if not source_uri:
                            source_uri = vault_rel
                        self.tombstone_ledger.record_deletion(
                            record_id=record_id,
                            content=prev_content,
                            source_uri=source_uri,
                        )
                cur.execute("COMMIT;")
                if changes > 0:
                    self._write_count += 1
                    if self._write_count >= self._checkpoint_interval:
                        self._sync_checkpoint()
                return changes > 0
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def search_lexical(
        self,
        query: str,
        limit: int = 10,
        category: Optional[str] = None,
    ) -> List[MemoryRecord]:
        """Searches memories using BM25 ranking via FTS5, falling back to LIKE if unavailable."""
        return await asyncio.to_thread(self._sync_search_lexical, query, limit, category)

    def _sync_search_lexical(
        self,
        query: str,
        limit: int = 10,
        category: Optional[str] = None,
    ) -> List[MemoryRecord]:
        if not query or not query.strip():
            return []

        if not self._fts_available:
            return self._sync_fallback_search(query, limit, category)

        sanitized = self._sanitize_fts_query(query)
        if not sanitized:
            return []

        with self._reader_conn() as conn:
            cur = conn.cursor()
            # SQLite bm25() returns negative values where lower is better match.
            # We negate it so higher positive score is better match.
            # Column weights: 0.0 for unindexed id, 1.0 for content.
            now = time.time()
            if category:
                query_sql = """
                    SELECT
                        m.id, m.content, m.source, m.category, m.metadata, m.created_at,
                        m.trust_tier, m.source_url, m.fetched_at, m.content_sha256,
                        m.memory_type, m.confidence, m.salience, m.valid_from, m.valid_until, m.superseded_by,
                        -bm25(memories_fts, 0.0, 1.0) AS score
                    FROM memories_fts f
                    JOIN memories m ON f.id = m.id
                    WHERE memories_fts MATCH ? AND LOWER(m.category) = LOWER(?)
                      AND m.superseded_by IS NULL AND (m.valid_until IS NULL OR m.valid_until > ?)
                    ORDER BY score DESC
                    LIMIT ?;
                """
                params = (sanitized, category, now, limit)
            else:
                query_sql = """
                    SELECT
                        m.id, m.content, m.source, m.category, m.metadata, m.created_at,
                        m.trust_tier, m.source_url, m.fetched_at, m.content_sha256,
                        m.memory_type, m.confidence, m.salience, m.valid_from, m.valid_until, m.superseded_by,
                        -bm25(memories_fts, 0.0, 1.0) AS score
                    FROM memories_fts f
                    JOIN memories m ON f.id = m.id
                    WHERE memories_fts MATCH ?
                      AND m.superseded_by IS NULL AND (m.valid_until IS NULL OR m.valid_until > ?)
                    ORDER BY score DESC
                    LIMIT ?;
                """
                params = (sanitized, now, limit)

            rows = []
            try:
                cur.execute(query_sql, params)
                rows = cur.fetchall()
            except sqlite3.OperationalError:
                rows = None
            finally:
                cur.close()

        if rows is None:
            return self._sync_fallback_search(query, limit, category)

        results: List[MemoryRecord] = []
        for row in rows:
            results.append(self._row_to_memory_record(row, score=float(row["score"])))
        return self._filter_tombstoned(results)

    def _sync_fallback_search(
        self,
        query: str,
        limit: int = 10,
        category: Optional[str] = None,
    ) -> List[MemoryRecord]:
        tokens = [t for t in re.findall(r"[\w]+", query, flags=re.UNICODE) if len(t) > 1]
        if not tokens:
            return []

        pattern = f"%{tokens[0]}%"
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                now = time.time()
                if category:
                    cur.execute(
                        """
                        SELECT id, content, source, category, metadata, created_at, trust_tier, source_url, fetched_at, content_sha256, memory_type, confidence, salience, valid_from, valid_until, superseded_by
                        FROM memories
                        WHERE content LIKE ? AND LOWER(category) = LOWER(?)
                          AND superseded_by IS NULL AND (valid_until IS NULL OR valid_until > ?)
                        ORDER BY created_at DESC
                        LIMIT ?;
                        """,
                        (pattern, category, now, limit),
                    )
                else:
                    cur.execute(
                        """
                        SELECT id, content, source, category, metadata, created_at, trust_tier, source_url, fetched_at, content_sha256, memory_type, confidence, salience, valid_from, valid_until, superseded_by
                        FROM memories
                        WHERE content LIKE ?
                          AND superseded_by IS NULL AND (valid_until IS NULL OR valid_until > ?)
                        ORDER BY created_at DESC
                        LIMIT ?;
                        """,
                        (pattern, now, limit),
                    )
                rows = cur.fetchall()
            finally:
                cur.close()

            results = []
            for row in rows:
                results.append(self._row_to_memory_record(row, score=1.0))
            return self._filter_tombstoned(results)

    def list_categories(self) -> List[Dict[str, Any]]:
        """Returns distinct memory categories and record counts for drawer filtering."""
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT category, COUNT(*) as count FROM memories GROUP BY category ORDER BY count DESC;"
                )
                return [{"category": r["category"], "count": r["count"]} for r in cur.fetchall()]
            finally:
                cur.close()

    async def async_list_categories(self) -> List[Dict[str, Any]]:
        """Asynchronously returns distinct memory categories."""
        return await asyncio.to_thread(self.list_categories)

    def list_recent_memories(
        self,
        category: Optional[str] = None,
        limit: int = 50,
        exclude_categories: Optional[List[str]] = None,
        offset: int = 0,
    ) -> List[MemoryRecord]:
        """Lists recent memory records ordered by created_at DESC with optional category filtering."""
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                clauses: List[str] = []
                params: List[Any] = []
                if category:
                    clauses.append("LOWER(category) = LOWER(?)")
                    params.append(category)
                if exclude_categories:
                    placeholders = ",".join("LOWER(?)" for _ in exclude_categories)
                    clauses.append(f"LOWER(category) NOT IN ({placeholders})")
                    params.extend(exclude_categories)
                clauses.append("superseded_by IS NULL")
                where_sql = f"WHERE {' AND '.join(clauses)} " if clauses else ""
                params.extend([limit, max(0, offset)])
                cur.execute(
                    f"""
                    SELECT id, content, source, category, metadata, created_at, trust_tier, source_url, fetched_at, content_sha256, memory_type, confidence, salience, valid_from, valid_until, superseded_by
                    FROM memories
                    {where_sql}ORDER BY created_at DESC
                    LIMIT ? OFFSET ?;
                    """,
                    tuple(params),
                )
                rows = cur.fetchall()
                return self._filter_tombstoned([self._row_to_memory_record(r) for r in rows])
            finally:
                cur.close()

    async def async_list_recent_memories(
        self,
        category: Optional[str] = None,
        limit: int = 50,
        exclude_categories: Optional[List[str]] = None,
        offset: int = 0,
    ) -> List[MemoryRecord]:
        """Asynchronously lists recent memory records."""
        return await asyncio.to_thread(
            self.list_recent_memories, category, limit, exclude_categories, offset
        )

    async def search_vector(self, query_vector: List[float], limit: int = 10) -> List[MemoryRecord]:
        """Performs brute-force in-memory cosine similarity search over stored vectors."""
        return await asyncio.to_thread(self._sync_search_vector, query_vector, limit)

    def _sync_search_vector(self, query_vector: List[float], limit: int = 10) -> List[MemoryRecord]:
        if not query_vector or limit <= 0:
            return []

        q_norm = math.sqrt(sum(x * x for x in query_vector))
        if q_norm == 0.0:
            return []

        dim = len(query_vector)

        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                # Efficient SQLite query filtering by dimension and active temporal validity
                cur.execute(
                    """
                    SELECT e.memory_id, e.vector
                    FROM embeddings e
                    JOIN memories m ON e.memory_id = m.id
                    WHERE e.dims = ?
                      AND m.superseded_by IS NULL
                      AND (m.valid_until IS NULL OR m.valid_until > ?);
                    """,
                    (dim, time.time()),
                )
                rows = cur.fetchall()
            finally:
                cur.close()

        if not rows:
            return []

        top_matches = []
        try:
            import numpy as np

            q_arr = np.array(query_vector, dtype=np.float32)
            q_norm_val = float(np.linalg.norm(q_arr))
            if q_norm_val == 0.0:
                return []

            # Batched numpy matrix construction and BLAS-accelerated dot product
            raw_bytes = b"".join(r["vector"] for r in rows)
            matrix = np.frombuffer(raw_bytes, dtype=np.float32).reshape((len(rows), dim))
            dots = np.dot(matrix, q_arr)
            row_norms = np.linalg.norm(matrix, axis=1)
            denom = row_norms * q_norm_val
            denom = np.where(denom == 0.0, 1e-10, denom)
            sims = dots / denom

            # Fast top-k selection using argpartition to avoid full O(N log N) sort
            if len(rows) <= limit:
                top_indices = np.argsort(-sims)
            else:
                top_partition = np.argpartition(sims, -limit)[-limit:]
                top_indices = top_partition[np.argsort(-sims[top_partition])]

            top_matches = [(rows[int(idx)]["memory_id"], float(sims[idx])) for idx in top_indices]
        except Exception:
            # Fallback to pure Python unpack loop if numpy unavailable or fails
            scored_ids = []
            for row in rows:
                v = struct.unpack(f"{dim}f", row["vector"])
                dot = sum(a * b for a, b in zip(query_vector, v))
                v_norm = math.sqrt(sum(x * x for x in v))
                sim = (dot / (q_norm * v_norm)) if (q_norm > 0 and v_norm > 0) else 0.0
                scored_ids.append((row["memory_id"], sim))

            scored_ids.sort(key=lambda item: item[1], reverse=True)
            top_matches = scored_ids[:limit]

        if not top_matches:
            return []

        # Batch retrieve full records in 1 query after releasing vector reader connection
        top_ids = [m[0] for m in top_matches]
        records = self._sync_get_records_by_ids(top_ids)
        records_map = {r.id: r for r in records}

        results: List[MemoryRecord] = []
        for mem_id, sim in top_matches:
            if mem_id in records_map:
                rec = records_map[mem_id]
                rec.score = sim
                results.append(rec)
        return results

    async def get_all(self) -> List[MemoryRecord]:
        """Returns all stored memories."""
        return await asyncio.to_thread(self._sync_get_all)

    def _sync_get_all(self) -> List[MemoryRecord]:
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                cur.execute("SELECT id, content, source, category, metadata, created_at, trust_tier, source_url, fetched_at, content_sha256, memory_type, confidence, salience, valid_from, valid_until, superseded_by FROM memories ORDER BY created_at ASC;")
                rows = cur.fetchall()
            finally:
                cur.close()
            return self._filter_tombstoned([self._row_to_memory_record(row) for row in rows])

    async def set_session_role(
        self,
        session_id: str,
        role_id: str,
        companion_id: Optional[str] = None,
    ) -> None:
        """Persists the active specialist role (and optional companion ID) for session_id."""
        await self._run_write(self._sync_set_session_role, session_id, role_id, companion_id)

    def _sync_set_session_role(
        self,
        session_id: str,
        role_id: str,
        companion_id: Optional[str] = None,
    ) -> None:
        now = time.time()
        with self._lock:
            if self._conn is None:
                return
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO session_roles (session_id, role_id, companion_id, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        role_id = excluded.role_id,
                        companion_id = COALESCE(excluded.companion_id, session_roles.companion_id),
                        updated_at = excluded.updated_at;
                    """,
                    (session_id, role_id, companion_id, now),
                )
                cur.execute(
                    "UPDATE active_sessions SET role_id = ? WHERE session_id = ?;",
                    (role_id, session_id),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def get_session_role(self, session_id: str) -> Optional[str]:
        """Returns the persisted specialist role_id for session_id, if stored."""
        return await asyncio.to_thread(self._sync_get_session_role, session_id)

    def _sync_get_session_role(self, session_id: str) -> Optional[str]:
        with self._lock:
            if self._conn is None:
                return None
            cur = self._conn.cursor()
            try:
                cur.execute("SELECT role_id FROM session_roles WHERE session_id = ?;", (session_id,))
                row = cur.fetchone()
                if row and row["role_id"]:
                    return str(row["role_id"])
                cur.execute(
                    "SELECT role_id FROM active_sessions WHERE session_id = ? ORDER BY sequence DESC LIMIT 1;",
                    (session_id,),
                )
                row2 = cur.fetchone()
                return str(row2["role_id"]) if (row2 and row2["role_id"]) else None
            finally:
                cur.close()

    async def save_session(
        self,
        session_id: str,
        messages: List[ChatMessage],
        role_id: Optional[str] = None,
    ) -> None:
        """Asynchronously persists active conversation messages for the given session_id."""
        await self._run_write(self._sync_save_session, session_id, messages, role_id)

    def _sync_save_session(
        self,
        session_id: str,
        messages: List[ChatMessage],
        role_id: Optional[str] = None,
    ) -> None:
        """Synchronously persists active conversation messages within an atomic SQLite transaction."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                resolved_role = role_id
                if not resolved_role:
                    cur.execute("SELECT role_id FROM session_roles WHERE session_id = ?;", (session_id,))
                    rrow = cur.fetchone()
                    resolved_role = str(rrow["role_id"]) if (rrow and rrow["role_id"]) else "companion"
                cur.execute("DELETE FROM active_sessions WHERE session_id = ?;", (session_id,))
                now = time.time()
                for seq, msg in enumerate(messages):
                    role_str = msg.role.value if hasattr(msg.role, "value") else str(msg.role)
                    if msg.tool_calls:
                        scrubbed_tcs = []
                        for tc in msg.tool_calls:
                            tc_dict = tc.model_dump()
                            try:
                                parsed_args = json.loads(tc.arguments) if isinstance(tc.arguments, str) and tc.arguments.strip() else {}
                                tc_dict["arguments"] = json.dumps(sanitize_audit_arguments(parsed_args, tool_name=tc.name))
                            except Exception:
                                tc_dict["arguments"] = scrub_secrets_from_string(str(tc.arguments))
                            scrubbed_tcs.append(tc_dict)
                        tool_calls_json = json.dumps(scrubbed_tcs)
                    else:
                        tool_calls_json = None
                    cur.execute(
                        """
                        INSERT INTO active_sessions (session_id, sequence, role, content, name, tool_calls, tool_call_id, role_id, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """,
                        (session_id, seq, role_str, enforce_persisted_content_bounds(strip_images_from_content(msg.content)), msg.name, tool_calls_json, msg.tool_call_id, resolved_role, now),
                    )
                cur.execute(
                    """
                    INSERT INTO session_roles (session_id, role_id, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET role_id = excluded.role_id, updated_at = excluded.updated_at;
                    """,
                    (session_id, resolved_role, now),
                )
                cur.execute("COMMIT;")
                self._write_count += 1
                if self._write_count >= self._checkpoint_interval:
                    self._sync_checkpoint()
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def load_session(self, session_id: str) -> List[ChatMessage]:
        """Asynchronously retrieves active conversation messages for the given session_id ordered by sequence."""
        return await asyncio.to_thread(self._sync_load_session, session_id)

    def _sync_load_session(self, session_id: str) -> List[ChatMessage]:
        """Synchronously retrieves active conversation messages for the given session_id."""
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    SELECT sequence, role, content, name, tool_calls, tool_call_id
                    FROM active_sessions
                    WHERE session_id = ?
                    ORDER BY sequence ASC;
                    """,
                    (session_id,),
                )
                rows = cur.fetchall()
            finally:
                cur.close()

            messages: List[ChatMessage] = []
            for r in rows:
                tool_calls = None
                if r["tool_calls"]:
                    try:
                        raw_tc = json.loads(r["tool_calls"])
                        tool_calls = [ToolCall(**item) for item in raw_tc]
                    except Exception:
                        tool_calls = None

                role_val = r["role"]
                try:
                    role = Role(role_val)
                except ValueError:
                    role = Role.USER

                messages.append(
                    ChatMessage(
                        role=role,
                        content=r["content"],
                        name=r["name"],
                        tool_calls=tool_calls,
                        tool_call_id=r["tool_call_id"],
                    )
                )
            return messages

    async def clear_session(self, session_id: str) -> None:
        """Asynchronously clears persisted messages for the given session_id."""
        await self._run_write(self._sync_clear_session, session_id)

    def _sync_clear_session(self, session_id: str) -> None:
        """Synchronously clears persisted messages for the given session_id."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute("DELETE FROM active_sessions WHERE session_id = ?;", (session_id,))
                cur.execute("DELETE FROM session_summaries WHERE session_id = ?;", (session_id,))
                cur.execute("COMMIT;")
                self._write_count += 1
                if self._write_count >= self._checkpoint_interval:
                    self._sync_checkpoint()
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def reconcile_tombstones(self) -> int:
        """Purges any memory rows matching recorded tombstones (id or normalized content_hash)."""
        return await self._run_write(self._sync_reconcile_tombstones)

    @staticmethod
    def _purge_kg_for_vault_rel_paths(cur: sqlite3.Cursor, rel_paths: Set[str]) -> int:
        """Removes kg_nodes, incoming/outgoing kg_edges, and orphaned entities for vault paths."""
        if not rel_paths:
            return 0
        removed = 0
        for vpath in rel_paths:
            node_rows = cur.execute(
                "SELECT id FROM kg_nodes WHERE vault_rel_path = ?;",
                (vpath,),
            ).fetchall()
            for nr in node_rows:
                nid = str(nr["id"])
                cur.execute("DELETE FROM kg_edges WHERE source_id = ? OR target_id = ?;", (nid, nid))
                cur.execute("DELETE FROM kg_nodes WHERE id = ?;", (nid,))
                removed += 1
            cur.execute("DELETE FROM kg_edges WHERE vault_rel_path = ?;", (vpath,))
        cur.execute(
            """
            DELETE FROM kg_nodes
            WHERE node_type = 'entity'
              AND id NOT IN (SELECT source_id FROM kg_edges UNION SELECT target_id FROM kg_edges);
            """
        )
        return removed

    def _sync_reconcile_tombstones(self) -> int:
        if self.tombstone_ledger is None:
            return 0
        import hashlib as _hashlib
        from caelus.memory.tombstones import normalize_content_hash

        tomb_ids, tomb_hashes = self.tombstone_ledger.get_tombstoned_sets()
        tomb_src_hashes = (
            self.tombstone_ledger.get_tombstoned_source_hashes()
            if hasattr(self.tombstone_ledger, "get_tombstoned_source_hashes")
            else set()
        )
        if not tomb_ids and not tomb_hashes and not tomb_src_hashes:
            self._reconcile_done = True
            return 0
        with self._lock:
            if self._conn is None:
                return 0
            cur = self._conn.cursor()
            try:
                rows = cur.execute("SELECT id, content, metadata FROM memories;").fetchall()
                to_purge: List[str] = []
                vault_paths_to_purge: Set[str] = set()
                for r in rows:
                    rid = str(r["id"])
                    is_tomb = (
                        rid in tomb_ids
                        or (tomb_hashes and normalize_content_hash(str(r["content"])) in tomb_hashes)
                    )
                    if is_tomb:
                        to_purge.append(rid)
                        if r["metadata"]:
                            try:
                                vp = str(json.loads(r["metadata"]).get("vault_rel_path", ""))
                                if vp:
                                    vault_paths_to_purge.add(vp)
                            except Exception:
                                pass

                # Independently scan kg_nodes & kg_edges for tombstoned Obsidian notes
                kg_note_rows = cur.execute(
                    "SELECT vault_rel_path FROM kg_nodes WHERE vault_rel_path IS NOT NULL;"
                ).fetchall()
                kg_edge_rows = cur.execute(
                    "SELECT DISTINCT vault_rel_path FROM kg_edges WHERE vault_rel_path IS NOT NULL;"
                ).fetchall()
                for kr in list(kg_note_rows) + list(kg_edge_rows):
                    vp = str(kr["vault_rel_path"] or "")
                    if not vp:
                        continue
                    rel_hash = _hashlib.sha256(vp.encode("utf-8", errors="replace")).hexdigest()
                    if f"obs-{rel_hash[:16]}" in tomb_ids or rel_hash in tomb_src_hashes:
                        vault_paths_to_purge.add(vp)

                if not to_purge and not vault_paths_to_purge:
                    self._reconcile_done = True
                    return 0
                cur.execute("BEGIN IMMEDIATE;")
                for rid in to_purge:
                    cur.execute("DELETE FROM memories WHERE id = ?;", (rid,))
                    if self._fts_available:
                        cur.execute("DELETE FROM memories_fts WHERE id = ?;", (rid,))
                    cur.execute("DELETE FROM embeddings WHERE memory_id = ?;", (rid,))
                kg_purged = self._purge_kg_for_vault_rel_paths(cur, vault_paths_to_purge)
                cur.execute("COMMIT;")
                self._reconcile_done = True
                return len(to_purge) + kg_purged
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def checkpoint(self, mode: str = "PASSIVE", raise_on_error: bool = False) -> Tuple[int, int, int]:
        """Executes a WAL checkpoint and returns (busy, log, checkpointed)."""
        return self._sync_checkpoint(mode=mode, raise_on_error=raise_on_error)

    def _sync_checkpoint(self, mode: str = "PASSIVE", raise_on_error: bool = False) -> Tuple[int, int, int]:
        allowed_modes = {"PASSIVE", "FULL", "RESTART", "TRUNCATE"}
        safe_mode = str(mode).strip().upper()
        if safe_mode not in allowed_modes:
            raise ValueError(f"Unsupported SQLite checkpoint mode: {mode}")
        with self._lock:
            if self._conn is not None:
                cur = None
                try:
                    cur = self._conn.cursor()
                    cur.execute(f"PRAGMA wal_checkpoint({safe_mode});")
                    row = cur.fetchone()
                    res = (int(row[0]), int(row[1]), int(row[2])) if row else (0, 0, 0)
                    if raise_on_error and res[0] != 0:
                        raise RuntimeError(f"WAL checkpoint({safe_mode}) busy={res[0]}")
                    self._write_count = 0
                    return res
                except Exception:
                    if raise_on_error:
                        raise
                finally:
                    if cur is not None:
                        try:
                            cur.close()
                        except Exception:
                            pass
        return (0, 0, 0)

    async def save_session_summary(self, session_id: str, summary: str, message_count: int) -> None:
        """Persist or update incremental session summary in SQLite."""
        await self._run_write(self._sync_save_session_summary, session_id, summary, message_count)

    def _sync_save_session_summary(self, session_id: str, summary: str, message_count: int) -> None:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO session_summaries (session_id, summary, message_count, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        summary = excluded.summary,
                        message_count = excluded.message_count,
                        updated_at = excluded.updated_at;
                    """,
                    (session_id, summary, message_count, time.time()),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def load_session_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        """Read incremental session summary from reader pool without blocking writers."""
        return await asyncio.to_thread(self._sync_load_session_summary, session_id)

    def _sync_load_session_summary(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    "SELECT session_id, summary, message_count, updated_at FROM session_summaries WHERE session_id = ?;",
                    (session_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return {
                    "session_id": row["session_id"],
                    "summary": row["summary"],
                    "message_count": int(row["message_count"]),
                    "updated_at": float(row["updated_at"]),
                }
            finally:
                cur.close()

    async def record_lineage(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        reason: Optional[str] = None,
    ) -> None:
        """Record provenance/supersession edge in memory_lineage without erasing history."""
        await self._run_write(self._sync_record_lineage, source_id, target_id, relation, reason)

    def _sync_record_lineage(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        reason: Optional[str] = None,
    ) -> None:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO memory_lineage (source_id, target_id, relation, reason, created_at)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (source_id, target_id, relation, reason, time.time()),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def get_lineage(self, memory_id: str) -> List[Dict[str, Any]]:
        """Return provenance/supersession edges involving memory_id."""
        return await asyncio.to_thread(self._sync_get_lineage, memory_id)

    def _sync_get_lineage(self, memory_id: str) -> List[Dict[str, Any]]:
        with self._reader_conn() as conn:
            cur = conn.cursor()
            try:
                cur.execute(
                    """
                    SELECT source_id, target_id, relation, reason, created_at
                    FROM memory_lineage
                    WHERE source_id = ? OR target_id = ?
                    ORDER BY created_at ASC;
                    """,
                    (memory_id, memory_id),
                )
                return [
                    {
                        "source_id": r["source_id"],
                        "target_id": r["target_id"],
                        "relation": r["relation"],
                        "reason": r["reason"],
                        "created_at": float(r["created_at"]),
                    }
                    for r in cur.fetchall()
                ]
            finally:
                cur.close()

    async def supersede_memory(
        self,
        old_id: str,
        new_id: str,
        reason: str = "contradiction_superseded",
        valid_until: Optional[float] = None,
    ) -> bool:
        """Bi-temporally supersedes old_id with new_id and records lineage without deleting history."""
        return await self._run_write(self._sync_supersede_memory, old_id, new_id, reason, valid_until)

    def _sync_supersede_memory(
        self,
        old_id: str,
        new_id: str,
        reason: str = "contradiction_superseded",
        valid_until: Optional[float] = None,
    ) -> bool:
        if not old_id or not new_id or old_id == new_id:
            return False
        ts = float(valid_until) if valid_until is not None else time.time()
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    "UPDATE memories SET valid_until = ?, superseded_by = ? WHERE id = ? AND superseded_by IS NULL;",
                    (ts, new_id, old_id),
                )
                changed = cur.rowcount > 0
                if changed:
                    cur.execute(
                        """
                        INSERT INTO memory_lineage (source_id, target_id, relation, reason, created_at)
                        VALUES (?, ?, 'supersedes', ?, ?);
                        """,
                        (new_id, old_id, reason, ts),
                    )
                cur.execute("COMMIT;")
                return changed
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def consolidate_record(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        reason: Optional[str] = None,
    ) -> bool:
        """Atomically record lineage edge and delete source_id in a single transaction."""
        return await self._run_write(
            self._sync_consolidate_record, source_id, target_id, relation, reason
        )

    def _sync_consolidate_record(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        reason: Optional[str] = None,
    ) -> bool:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO memory_lineage (source_id, target_id, relation, reason, created_at)
                    VALUES (?, ?, ?, ?, ?);
                    """,
                    (source_id, target_id, relation, reason, time.time()),
                )
                cur.execute("DELETE FROM memories WHERE id = ?;", (source_id,))
                changes = cur.rowcount
                if self._fts_available:
                    cur.execute("DELETE FROM memories_fts WHERE id = ?;", (source_id,))
                cur.execute("DELETE FROM embeddings WHERE memory_id = ?;", (source_id,))
                if changes == 0:
                    cur.execute("ROLLBACK;")
                    return False
                cur.execute("COMMIT;")
                self._write_count += 1
                if self._write_count >= self._checkpoint_interval:
                    self._sync_checkpoint()
                return True
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    # ------------------------------------------------------------------
    # Knowledge Graph (Nodes & Edges)
    # ------------------------------------------------------------------

    async def upsert_kg_node(
        self,
        node_id: str,
        title: str,
        node_type: str = "note",
        vault_rel_path: Optional[str] = None,
        tags: Optional[List[str]] = None,
        frontmatter: Optional[Dict[str, Any]] = None,
        content_hash: Optional[str] = None,
    ) -> None:
        """Insert or update a Knowledge Graph node asynchronously."""
        await self._run_write(
            self._sync_upsert_kg_node,
            node_id,
            title,
            node_type,
            vault_rel_path,
            tags or [],
            frontmatter or {},
            content_hash,
        )

    def _sync_upsert_kg_node(
        self,
        node_id: str,
        title: str,
        node_type: str,
        vault_rel_path: Optional[str],
        tags: List[str],
        frontmatter: Dict[str, Any],
        content_hash: Optional[str],
    ) -> None:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO kg_nodes (id, title, node_type, vault_rel_path, tags, frontmatter, content_hash, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        node_type = excluded.node_type,
                        vault_rel_path = COALESCE(excluded.vault_rel_path, kg_nodes.vault_rel_path),
                        tags = excluded.tags,
                        frontmatter = excluded.frontmatter,
                        content_hash = COALESCE(excluded.content_hash, kg_nodes.content_hash),
                        updated_at = excluded.updated_at;
                    """,
                    (
                        node_id,
                        title,
                        node_type,
                        vault_rel_path,
                        json.dumps(tags, ensure_ascii=False),
                        json.dumps(frontmatter, ensure_ascii=False),
                        content_hash,
                        time.time(),
                    ),
                )
                cur.execute("COMMIT;")
                self._write_count += 1
                if self._write_count >= self._checkpoint_interval:
                    self._sync_checkpoint()
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def replace_kg_edges_for_source(
        self,
        source_id: str,
        edges: List[tuple[str, str, float]],
        vault_rel_path: Optional[str] = None,
    ) -> None:
        """Atomically replace all outgoing Knowledge Graph edges for a source node."""
        await self._run_write(self._sync_replace_kg_edges_for_source, source_id, edges, vault_rel_path)

    def _sync_replace_kg_edges_for_source(
        self,
        source_id: str,
        edges: List[tuple[str, str, float]],
        vault_rel_path: Optional[str],
    ) -> None:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            now = time.time()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    "DELETE FROM kg_edges WHERE source_id = ? AND (vault_rel_path IS NOT NULL OR relation IN ('wikilink', 'tagged'));",
                    (source_id,),
                )
                for target_id, relation, weight in edges:
                    if not target_id or target_id == source_id:
                        continue
                    cur.execute(
                        """
                        INSERT INTO kg_nodes (id, title, node_type, updated_at)
                        VALUES (?, ?, 'entity', ?)
                        ON CONFLICT(id) DO NOTHING;
                        """,
                        (target_id, target_id, now),
                    )
                    cur.execute(
                        """
                        INSERT INTO kg_edges (source_id, target_id, relation, weight, vault_rel_path, created_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(source_id, target_id, relation) DO UPDATE SET
                            weight = excluded.weight,
                            vault_rel_path = excluded.vault_rel_path,
                            created_at = excluded.created_at;
                        """,
                        (source_id, target_id, relation, float(weight), vault_rel_path, now),
                    )
                cur.execute("COMMIT;")
                self._write_count += 1
                if self._write_count >= self._checkpoint_interval:
                    self._sync_checkpoint()
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def get_kg_node_sync(self, node_id: str) -> Optional[Dict[str, Any]]:
        """Synchronously retrieve a Knowledge Graph node by id using the read-only pool."""
        with self._reader_conn() as rconn:
            cur = rconn.cursor()
            try:
                cur.execute(
                    "SELECT id, title, node_type, vault_rel_path, tags, frontmatter, content_hash, updated_at FROM kg_nodes WHERE id = ?;",
                    (node_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return {
                    "id": row[0],
                    "title": row[1],
                    "node_type": row[2],
                    "vault_rel_path": row[3],
                    "tags": json.loads(row[4] or "[]"),
                    "frontmatter": json.loads(row[5] or "{}"),
                    "content_hash": row[6],
                    "updated_at": row[7],
                }
            finally:
                cur.close()

    async def get_kg_node(self, node_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve a Knowledge Graph node by id."""
        return await asyncio.to_thread(self.get_kg_node_sync, node_id)

    async def register_kg_alias(
        self,
        alias_id: str,
        canonical_id: str,
        confidence: float = 1.0,
    ) -> None:
        """Registers an entity alias mapping alias_id -> canonical_id."""
        await self._run_write(self._sync_register_kg_alias, alias_id, canonical_id, confidence)

    def _sync_register_kg_alias(
        self,
        alias_id: str,
        canonical_id: str,
        confidence: float = 1.0,
    ) -> None:
        a = " ".join(alias_id.strip().split()).lower()
        c = " ".join(canonical_id.strip().split()).lower()
        if not a or not c or a == c:
            return
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO kg_aliases (alias_id, canonical_id, confidence, created_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(alias_id) DO UPDATE SET
                        canonical_id = excluded.canonical_id,
                        confidence = excluded.confidence;
                    """,
                    (a, c, float(confidence), time.time()),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def resolve_kg_alias_sync(self, node_id: str) -> str:
        """Resolves an entity alias to its canonical kg_nodes ID."""
        canonical = " ".join(node_id.strip().split()).lower()
        if not canonical:
            return canonical
        with self._reader_conn() as rconn:
            cur = rconn.cursor()
            try:
                seen = {canonical}
                curr = canonical
                for _ in range(4):
                    cur.execute("SELECT canonical_id FROM kg_aliases WHERE alias_id = ?;", (curr,))
                    row = cur.fetchone()
                    if not row or not row[0] or row[0] in seen:
                        break
                    curr = row[0]
                    seen.add(curr)
                return curr
            finally:
                cur.close()

    async def upsert_kg_relation(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        weight: float = 1.0,
        confidence: float = 1.0,
        valid_from: Optional[float] = None,
        valid_until: Optional[float] = None,
        provenance_id: Optional[str] = None,
        source_title: Optional[str] = None,
        target_title: Optional[str] = None,
        node_type: str = "entity",
    ) -> None:
        """Upserts a typed, temporal, provenance-tracked KG relation edge."""
        await self._run_write(
            self._sync_upsert_kg_relation,
            source_id,
            target_id,
            relation,
            weight,
            confidence,
            valid_from,
            valid_until,
            provenance_id,
            source_title,
            target_title,
            node_type,
        )

    def _sync_upsert_kg_relation(
        self,
        source_id: str,
        target_id: str,
        relation: str,
        weight: float = 1.0,
        confidence: float = 1.0,
        valid_from: Optional[float] = None,
        valid_until: Optional[float] = None,
        provenance_id: Optional[str] = None,
        source_title: Optional[str] = None,
        target_title: Optional[str] = None,
        node_type: str = "entity",
    ) -> None:
        src = self.resolve_kg_alias_sync(source_id)
        tgt = self.resolve_kg_alias_sync(target_id)
        rel = " ".join(relation.strip().split()).lower() or "related_to"
        if not src or not tgt or src == tgt:
            return
        now = time.time()
        vf = float(valid_from) if valid_from is not None else now
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                for nid, title in ((src, source_title or src), (tgt, target_title or tgt)):
                    cur.execute(
                        """
                        INSERT INTO kg_nodes (id, title, node_type, updated_at)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(id) DO NOTHING;
                        """,
                        (nid, title, node_type, now),
                    )
                cur.execute(
                    """
                    INSERT INTO kg_edges (
                        source_id, target_id, relation, weight, created_at,
                        confidence, valid_from, valid_until, provenance_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source_id, target_id, relation) DO UPDATE SET
                        weight = MAX(kg_edges.weight, excluded.weight),
                        confidence = excluded.confidence,
                        valid_from = COALESCE(kg_edges.valid_from, excluded.valid_from),
                        valid_until = excluded.valid_until,
                        provenance_id = COALESCE(excluded.provenance_id, kg_edges.provenance_id);
                    """,
                    (src, tgt, rel, float(weight), now, float(confidence), vf, valid_until, provenance_id),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    async def get_kg_neighbors(
        self,
        node_id: str,
        depth: int = 1,
        limit: int = 25,
        include_expired: bool = False,
    ) -> Dict[str, Any]:
        """Traverse outgoing and incoming Knowledge Graph edges up to `depth` hops (1..3)."""
        return await asyncio.to_thread(self._sync_get_kg_neighbors, node_id, depth, limit, include_expired)

    def _sync_get_kg_neighbors(
        self,
        node_id: str,
        depth: int = 1,
        limit: int = 25,
        include_expired: bool = False,
    ) -> Dict[str, Any]:
        canonical = self.resolve_kg_alias_sync(node_id)
        max_depth = max(1, min(int(depth), 3))
        max_edges = max(1, min(int(limit), 100))
        visited = {canonical}
        frontier = [canonical]
        edges_out: List[Dict[str, Any]] = []
        seen_edges: Set[tuple[str, str, str]] = set()
        nodes_meta: Dict[str, Dict[str, Any]] = {}
        now = time.time()

        with self._reader_conn() as rconn:
            cur = rconn.cursor()
            try:
                cur.execute(
                    "SELECT id, title, node_type, vault_rel_path, tags FROM kg_nodes WHERE id = ?;",
                    (canonical,),
                )
                root_row = cur.fetchone()
                if root_row:
                    nodes_meta[root_row[0]] = {
                        "id": root_row[0],
                        "title": root_row[1],
                        "node_type": root_row[2],
                        "vault_rel_path": root_row[3],
                        "tags": json.loads(root_row[4] or "[]"),
                    }

                for hop in range(max_depth):
                    if not frontier or len(edges_out) >= max_edges:
                        break
                    next_frontier: List[str] = []
                    placeholders = ",".join("?" for _ in frontier)
                    expiry_clause = "" if include_expired else "AND (valid_until IS NULL OR valid_until > ?)"
                    query_params: List[Any] = [*frontier, *frontier]
                    if not include_expired:
                        query_params.append(now)
                    query_params.append(max_edges * 2)
                    cur.execute(
                        f"""
                        SELECT source_id, target_id, relation, weight, confidence, provenance_id
                        FROM kg_edges
                        WHERE (source_id IN ({placeholders}) OR target_id IN ({placeholders}))
                          {expiry_clause}
                        ORDER BY weight DESC, id ASC
                        LIMIT ?;
                        """,
                        tuple(query_params),
                    )
                    rows = cur.fetchall()
                    neighbor_ids: List[str] = []
                    for src, tgt, rel, w, conf, prov_id in rows:
                        edge_key = (src, tgt, rel)
                        if edge_key in seen_edges:
                            continue
                        seen_edges.add(edge_key)
                        edge_dict: Dict[str, Any] = {
                            "source": src,
                            "target": tgt,
                            "relation": rel,
                            "weight": w,
                            "hop": hop + 1,
                        }
                        if conf is not None and float(conf) != 1.0:
                            edge_dict["confidence"] = float(conf)
                        if prov_id:
                            edge_dict["provenance_id"] = prov_id
                        edges_out.append(edge_dict)
                        for cand in (src, tgt):
                            if cand not in visited:
                                visited.add(cand)
                                next_frontier.append(cand)
                            if cand not in nodes_meta:
                                neighbor_ids.append(cand)
                        if len(edges_out) >= max_edges:
                            break

                    if neighbor_ids:
                        n_placeholders = ",".join("?" for _ in neighbor_ids)
                        cur.execute(
                            f"SELECT id, title, node_type, vault_rel_path, tags FROM kg_nodes WHERE id IN ({n_placeholders});",
                            neighbor_ids,
                        )
                        for nid, title, ntype, vpath, tags_json in cur.fetchall():
                            nodes_meta[nid] = {
                                "id": nid,
                                "title": title,
                                "node_type": ntype,
                                "vault_rel_path": vpath,
                                "tags": json.loads(tags_json or "[]"),
                            }
                    frontier = next_frontier

                return {
                    "root": canonical,
                    "nodes": list(nodes_meta.values()),
                    "edges": edges_out,
                }
            finally:
                cur.close()

    async def search_kg_nodes(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        """Search Knowledge Graph nodes by id or title substring."""
        return await asyncio.to_thread(self._sync_search_kg_nodes, query, limit)

    def _sync_search_kg_nodes(self, query: str, limit: int = 10) -> List[Dict[str, Any]]:
        cleaned = query.strip().lower()
        if not cleaned:
            return []
        escaped = cleaned.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        q = f"%{escaped}%"
        with self._reader_conn() as rconn:
            cur = rconn.cursor()
            try:
                cur.execute(
                    """
                    SELECT id, title, node_type, vault_rel_path, tags
                    FROM kg_nodes
                    WHERE lower(id) LIKE ? ESCAPE '\\' OR lower(title) LIKE ? ESCAPE '\\'
                    ORDER BY updated_at DESC
                    LIMIT ?;
                    """,
                    (q, q, max(1, min(int(limit), 50))),
                )
                return [
                    {
                        "id": r[0],
                        "title": r[1],
                        "node_type": r[2],
                        "vault_rel_path": r[3],
                        "tags": json.loads(r[4] or "[]"),
                    }
                    for r in cur.fetchall()
                ]
            finally:
                cur.close()

    def get_kg_stats_sync(self) -> Dict[str, int]:
        """Return Knowledge Graph node and edge counts."""
        with self._reader_conn() as rconn:
            cur = rconn.cursor()
            try:
                cur.execute("SELECT COUNT(*) FROM kg_nodes;")
                nodes = int(cur.fetchone()[0])
                cur.execute("SELECT COUNT(*) FROM kg_edges;")
                edges = int(cur.fetchone()[0])
                return {"nodes": nodes, "edges": edges}
            finally:
                cur.close()

    async def prune_stale_obsidian_notes(
        self,
        active_mem_ids: Set[str],
        active_node_ids: Set[str],
    ) -> int:
        """Remove deleted/trashed Obsidian note records and note KG nodes/edges."""
        return await self._run_write(self._sync_prune_stale_obsidian_notes, active_mem_ids, active_node_ids)

    def _sync_prune_stale_obsidian_notes(
        self,
        active_mem_ids: Set[str],
        active_node_ids: Set[str],
    ) -> int:
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            removed = 0
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute("SELECT id FROM memories WHERE category = 'obsidian_note';")
                stale_mems = [r[0] for r in cur.fetchall() if r[0] not in active_mem_ids]
                for mid in stale_mems:
                    cur.execute("DELETE FROM memories WHERE id = ?;", (mid,))
                    if self._fts_available:
                        cur.execute("DELETE FROM memories_fts WHERE id = ?;", (mid,))
                    cur.execute("DELETE FROM embeddings WHERE memory_id = ?;", (mid,))
                    removed += 1

                cur.execute("SELECT id FROM kg_nodes WHERE node_type = 'note';")
                stale_nodes = [r[0] for r in cur.fetchall() if r[0] not in active_node_ids]
                for nid in stale_nodes:
                    cur.execute("DELETE FROM kg_edges WHERE source_id = ?;", (nid,))
                    cur.execute("DELETE FROM kg_nodes WHERE id = ?;", (nid,))
                cur.execute("COMMIT;")
                if removed or stale_nodes:
                    self._write_count += 1
                    if self._write_count >= self._checkpoint_interval:
                        self._sync_checkpoint()
                return removed
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def close(self) -> None:
        """Closes reader pool connections, shuts down writer queue, checkpoints, and closes writer."""
        try:
            self._writer_executor.shutdown(wait=True, cancel_futures=False)
        except Exception:
            pass
        self._closed = True
        with self._lock:
            while not self._read_pool.empty():
                try:
                    rconn = self._read_pool.get_nowait()
                    rconn.close()
                except Exception:
                    break
            if self._conn is not None:
                try:
                    try:
                        self._sync_checkpoint(mode="TRUNCATE")
                    except Exception:
                        self._sync_checkpoint(mode="PASSIVE")
                except Exception:
                    pass
                try:
                    self._conn.close()
                except Exception:
                    pass
                finally:
                    self._conn = None

    def __enter__(self) -> "SQLiteMemoryStore":
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            if hasattr(self, "_conn") and self._conn is not None:
                self.close()
        except Exception:
            pass
