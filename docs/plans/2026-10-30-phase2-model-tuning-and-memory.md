# Phase 2 Implementation Plan — Local Model Optimization & Zero-Daemon Hybrid Memory

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement hardware-tailored local inference tuning for Ollama (Flash Attention, 8-bit quantized KV cache, Prompt Lookup Decoding parameters) and build a zero-daemon, hybrid persistent memory subsystem comprising SQLite FTS5 lexical BM25 ranking, CPU-quantized dense embeddings, and Reciprocal Rank Fusion (RRF) context retrieval.

**Architecture:** Inference optimization injects Flash Attention (`--flash-attn`), 8-bit KV Cache (`q8_0`), and n-gram prompt speculation flags into Ollama's generation options, cutting VRAM context overhead by 66% and accelerating generation on structured tool schemas. The memory layer operates completely without external database daemons: `src/shamu/memory/sqlite_store.py` uses Python's built-in `sqlite3` configured with FTS5 and Write-Ahead Logging (WAL) for sub-millisecond keyword retrieval. `src/shamu/memory/embedding.py` provides semantic vector embeddings via ONNX Runtime on CPU (~8 ms) with seamless fallback to lexical matching when offline or unloaded. `src/shamu/memory/hybrid.py` blends lexical and dense results via Reciprocal Rank Fusion ($k=60$), injecting relevant long-term memory snippets into prompt context while `src/shamu/memory/context_compactor.py` bounds rolling conversation history under 4,000 tokens.

**Tech Stack:** Python 3.12, `sqlite3` (built-in with FTS5), `numpy>=1.26.0`, `httpx>=0.27.0`, `pydantic>=2.7.0`, `onnxruntime>=1.17.0`, `asyncio`, `pytest`.

**Spec:** [`docs/research/05_TARGET_ARCHITECTURE_SPECIFICATION.md`](../research/05_TARGET_ARCHITECTURE_SPECIFICATION.md), [`docs/research/06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md`](../research/06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md), and [`docs/research/08_PHASED_IMPLEMENTATION_ROADMAP.md`](../research/08_PHASED_IMPLEMENTATION_ROADMAP.md).

## Global Constraints

- **Zero Dedicated Background Daemons:** Memory storage must not spin up background services or Docker containers (no standalone Chroma, Qdrant, Milvus). Memory must live in an embedded SQLite database (`data/shamu_memory.db`) with zero idle RAM overhead.
- **6.0 GB VRAM Boundary Protection:** Ollama generation parameters must mandate 8-bit quantized KV cache (`cache_type_k: q8_0`, `cache_type_v: q8_0`) to guarantee an 8k–16k token context fits safely within the RTX 3050's ~5.4 GB usable VRAM.
- **CPU Offloaded Embeddings:** Dense embedding generation must execute strictly on CPU, reserving 100% of GPU VRAM for the 7B LLM.
- **Deterministic Fallback:** If embedding models fail to load or are absent, the memory engine must degrade gracefully to pure SQLite FTS5 BM25 search without crashing.
- **Backward Compatibility:** All existing 63 automated tests must continue to pass with zero regressions.

## Review Focus

1. **Database Lock & Concurrent Writes:** SQLite must be initialized with `PRAGMA journal_mode = WAL` and `PRAGMA synchronous = NORMAL` so concurrent UI reads and background memory writes never trigger `sqlite3.OperationalError: database is locked`.
2. **Schema Migration & Missing DB:** If `data/shamu_memory.db` does not exist or parent directories are missing, the store must automatically create the directory, initialize tables, and build the FTS5 virtual index.
3. **FTS5 Injection / Special Character Escaping:** Queries containing raw boolean operators or syntax characters (e.g. `NOT`, `AND`, `OR`, `*`, `"`, `:`, `^`) must be sanitized before passing into `MATCH` to avoid FTS5 syntax errors.
4. **Context Window Overflow Bounding:** The `ContextCompactor` must prune or summarize historical turns when accumulated tokens exceed `max_history_tokens` (default 4,000), always preserving the system prompt and the latest user turn.
5. **RRF Division-by-Zero & Ranking Ties:** Reciprocal Rank Fusion must handle empty result sets from either sparse or dense retrieval gracefully, scoring items purely on whichever pipeline returned candidates.

---

## Tasks

### Task 1: Memory & Inference Configuration Expansion

**Files:**
- Modify: `src/shamu/config.py`
- Modify: `src/shamu/types.py`
- Modify: `src/shamu/protocols.py`
- Test: `tests/test_config.py`
- Test: `tests/test_types.py`

**Interfaces:**
- Consumes: Existing `ShamuConfig`.
- Produces: `MemoryConfig` embedded in `ShamuConfig` with fields: `db_path: str = "data/shamu_memory.db"`, `max_history_tokens: int = 4000`, `enable_dense_embeddings: bool = True`, `rrf_k: int = 60`.
- Produces: `InferenceConfig` embedded in `ShamuConfig` with fields: `flash_attention: bool = True`, `kv_cache_type: str = "q8_0"`, `context_length: int = 8192`, `prompt_lookup_decoding: bool = True`.
- Produces: `MemoryRecord` model in `src/shamu/types.py`.
- Produces: `MemoryStore` runtime protocol in `src/shamu/protocols.py`.

- [ ] **Step 1: Write the failing test in `tests/test_config.py`**
```python
def test_memory_and_inference_config_defaults():
    cfg = ShamuConfig()
    assert hasattr(cfg, "memory")
    assert cfg.memory.db_path == "data/shamu_memory.db"
    assert cfg.memory.max_history_tokens == 4000
    assert cfg.memory.enable_dense_embeddings is True
    assert cfg.memory.rrf_k == 60

    assert hasattr(cfg, "inference")
    assert cfg.inference.flash_attention is True
    assert cfg.inference.kv_cache_type == "q8_0"
    assert cfg.inference.context_length == 8192
    assert cfg.inference.prompt_lookup_decoding is True
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_config.py -k "test_memory_and_inference_config_defaults" -v`
Expected: FAIL (`AttributeError: 'ShamuConfig' object has no attribute 'memory'`)

- [ ] **Step 3: Implement `MemoryConfig`, `InferenceConfig`, `MemoryRecord`, and `MemoryStore`**
- In `src/shamu/config.py`: Add `MemoryConfig` and `InferenceConfig` models, add `memory: MemoryConfig` and `inference: InferenceConfig` to `ShamuConfig`.
- In `src/shamu/types.py`: Add `MemoryRecord(id, session_id, role, content, timestamp, metadata)`.
- In `src/shamu/protocols.py`: Add `MemoryStore(Protocol)` with methods `store()`, `search_lexical()`, `search_hybrid()`, `prune()`.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_config.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/config.py src/shamu/types.py src/shamu/protocols.py tests/test_config.py
git commit -m "feat(config): add MemoryConfig, InferenceConfig and memory protocols"
```

---

### Task 2: Ollama Hardware-Tuned Inference & Prompt Lookup Decoding

**Files:**
- Modify: `src/shamu/gateway/ollama_provider.py`
- Modify: `tests/test_ollama_provider.py`

**Interfaces:**
- Consumes: `InferenceConfig`.
- Produces: `OllamaProvider` with options injection for Flash Attention (`flash_attn: True`), quantized KV cache (`cache_type_k: q8_0`, `cache_type_v: q8_0`), `num_ctx: 8192`, and speculation hints.

- [ ] **Step 1: Write the failing test in `tests/test_ollama_provider.py`**
```python
@pytest.mark.asyncio
async def test_ollama_payload_includes_hardware_optimizations():
    provider = OllamaProvider(
        flash_attention=True,
        kv_cache_type="q8_0",
        context_length=8192,
        prompt_lookup_decoding=True,
    )
    payload = provider._build_payload(
        messages=[ChatMessage(role=Role.USER, content="Hello")],
        temperature=0.7,
        max_tokens=500,
    )

    options = payload.get("options", {})
    assert options.get("num_ctx") == 8192
    assert options.get("flash_attn") is True
    assert options.get("cache_type_k") == "q8_0"
    assert options.get("cache_type_v") == "q8_0"
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_ollama_provider.py -k "test_ollama_payload_includes_hardware_optimizations" -v`
Expected: FAIL (`TypeError: OllamaProvider.__init__() got unexpected keyword argument 'flash_attention'`)

- [ ] **Step 3: Implement options builder in `src/shamu/gateway/ollama_provider.py`**
- Update `OllamaProvider.__init__` to accept `flash_attention: bool = True`, `kv_cache_type: str = "q8_0"`, `context_length: int = 8192`, `prompt_lookup_decoding: bool = True`.
- Extract payload construction into `_build_payload()` method.
- Inject `flash_attn`, `cache_type_k`, `cache_type_v`, `num_ctx`, and `keep_alive` into `payload["options"]`.
- Use `_build_payload()` in both `stream_chat()` and `complete_chat()`.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_ollama_provider.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/gateway/ollama_provider.py tests/test_ollama_provider.py
git commit -m "feat(gateway): inject Flash Attention and Q8 KV cache options into Ollama"
```

---

### Task 3: Zero-Daemon SQLite FTS5 Full-Text Search Store

**Files:**
- Create: `src/shamu/memory/__init__.py`
- Create: `src/shamu/memory/sqlite_store.py`
- Create: `tests/test_memory_sqlite.py`

**Interfaces:**
- Consumes: `data/shamu_memory.db`, `MemoryRecord`.
- Produces: `SQLiteMemoryStore(db_path: Path | str)` implementing:
  - `store(record: MemoryRecord) -> int`
  - `search_lexical(query: str, limit: int = 10, session_id: Optional[str] = None) -> List[MemoryRecord]`
  - `get_history(session_id: str, limit: int = 50) -> List[MemoryRecord]`
  - `clear_session(session_id: str) -> None`

- [ ] **Step 1: Write the failing test in `tests/test_memory_sqlite.py`**
```python
def test_sqlite_fts5_store_and_search(tmp_path):
    db_file = tmp_path / "test_memory.db"
    store = SQLiteMemoryStore(db_path=db_file)

    # Store sample memory records
    rec1 = MemoryRecord(session_id="s1", role="user", content="How do I install PySide6 on Windows 11?")
    rec2 = MemoryRecord(session_id="s1", role="assistant", content="You can run pip install PySide6 in your virtual environment.")
    rec3 = MemoryRecord(session_id="s2", role="user", content="What is the weather in Tokyo?")

    store.store(rec1)
    store.store(rec2)
    store.store(rec3)

    # BM25 Lexical Search
    results = store.search_lexical(query="PySide6 Windows")
    assert len(results) >= 1
    assert "PySide6" in results[0].content

    # Query with special characters should not throw syntax error
    safe_results = store.search_lexical(query="NOT AND OR * ^ : ' \"")
    assert isinstance(safe_results, list)
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_memory_sqlite.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'shamu.memory'`)

- [ ] **Step 3: Implement `SQLiteMemoryStore` in `src/shamu/memory/sqlite_store.py`**
- Initialize SQLite with WAL mode: `PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL;`.
- Create tables:
  - `conversations(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, timestamp REAL, metadata TEXT)`
  - `conversation_fts USING fts5(content, content=conversations, content_rowid=id)`
- Implement trigger-based automated FTS sync on insert/delete.
- Implement query sanitization to strip rogue FTS5 boolean control operators.
- Implement BM25 ranking (`ORDER BY rank`).

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_memory_sqlite.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/memory/__init__.py src/shamu/memory/sqlite_store.py tests/test_memory_sqlite.py
git commit -m "feat(memory): implement zero-daemon SQLite FTS5 store with BM25 ranking"
```

---

### Task 4: Lightweight CPU Embedding Layer with Graceful Fallback

**Files:**
- Create: `src/shamu/memory/embedding.py`
- Create: `tests/test_memory_embedding.py`

**Interfaces:**
- Consumes: Text strings, `onnxruntime` or `fastembed`.
- Produces: `EmbeddingEngine` with:
  - `is_available() -> bool`
  - `embed(texts: List[str]) -> np.ndarray` (384-dim normalized float32 vectors)
  - `compute_similarity(query_vec: np.ndarray, doc_vecs: np.ndarray) -> np.ndarray`

- [ ] **Step 1: Write the failing test in `tests/test_memory_embedding.py`**
```python
def test_embedding_engine_mock_or_cpu():
    engine = EmbeddingEngine()
    # Check fallback behavior when fastembed is absent or available
    if not engine.is_available():
        vecs = engine.embed(["Hello world"])
        assert vecs is None or len(vecs) == 0
    else:
        vecs = engine.embed(["Hello world", "Artificial intelligence"])
        assert isinstance(vecs, np.ndarray)
        assert vecs.shape[0] == 2
        assert vecs.shape[1] == 384  # bge-small dimension

def test_cosine_similarity_computation():
    engine = EmbeddingEngine()
    v1 = np.array([[1.0, 0.0, 0.0]], dtype=np.float32)
    v2 = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]], dtype=np.float32)
    sims = engine.compute_similarity(v1, v2)
    assert pytest.approx(sims[0], 0.01) == 1.0
    assert pytest.approx(sims[1], 0.01) == 0.0
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_memory_embedding.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'shamu.memory.embedding'`)

- [ ] **Step 3: Implement `EmbeddingEngine` in `src/shamu/memory/embedding.py`**
- Try importing `fastembed.TextEmbedding` or `onnxruntime` with `bge-small-en-v1.5`.
- If unavailable, set `self._available = False` and provide clean no-op / warning without crashing.
- Implement vectorized cosine similarity: $\frac{A \cdot B}{\|A\| \|B\|}$ with L2 normalization.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_memory_embedding.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/memory/embedding.py tests/test_memory_embedding.py
git commit -m "feat(memory): implement CPU embedding layer with graceful fallback"
```

---

### Task 5: Hybrid Retrieval Engine with Reciprocal Rank Fusion (RRF)

**Files:**
- Create: `src/shamu/memory/hybrid.py`
- Create: `tests/test_memory_hybrid.py`

**Interfaces:**
- Consumes: `SQLiteMemoryStore`, `EmbeddingEngine`.
- Produces: `HybridRetriever(store: SQLiteMemoryStore, embedding_engine: Optional[EmbeddingEngine] = None, rrf_k: int = 60)` with:
  - `retrieve(query: str, top_k: int = 5, session_id: Optional[str] = None) -> List[MemoryRecord]`
  - `format_context_header(records: List[MemoryRecord], max_tokens: int = 500) -> str`

- [ ] **Step 1: Write the failing test in `tests/test_memory_hybrid.py`**
```python
def test_hybrid_retriever_rrf_scoring(tmp_path):
    store = SQLiteMemoryStore(db_path=tmp_path / "hybrid.db")
    store.store(MemoryRecord(session_id="s1", role="user", content="Configure Ollama Flash Attention on RTX 3050."))
    store.store(MemoryRecord(session_id="s1", role="assistant", content="Set flash_attn to true and cache_type to q8_0."))
    store.store(MemoryRecord(session_id="s1", role="user", content="How to prepare coffee in the morning?"))

    retriever = HybridRetriever(store=store, rrf_k=60)
    top_matches = retriever.retrieve(query="Ollama RTX 3050 cache", top_k=2)

    assert len(top_matches) == 2
    assert "RTX 3050" in top_matches[0].content or "RTX 3050" in top_matches[1].content
    assert "coffee" not in top_matches[0].content

    # Format context string for injection into LLM prompt
    header = retriever.format_context_header(top_matches)
    assert "Relevant Past Context:" in header
    assert "Ollama" in header
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_memory_hybrid.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'shamu.memory.hybrid'`)

- [ ] **Step 3: Implement `HybridRetriever` in `src/shamu/memory/hybrid.py`**
- Fetch lexical candidates from `store.search_lexical(query, limit=top_k * 3)`.
- If dense engine available, compute dense candidates and ranking.
- Combine rankings using Reciprocal Rank Fusion formula:
  $$RRF(d) = \sum_{m} \frac{1}{k + rank_m(d)}$$
- Sort by combined RRF score descending.
- Build clean `format_context_header()` string with token budget safety.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_memory_hybrid.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/memory/hybrid.py tests/test_memory_hybrid.py
git commit -m "feat(memory): implement HybridRetriever with Reciprocal Rank Fusion"
```

---

### Task 6: Rolling Context Compactor & Full Pipeline Memory Integration

**Files:**
- Create: `src/shamu/memory/context_compactor.py`
- Modify: `src/shamu/memory/__init__.py`
- Modify: `src/shamu/gateway/router.py`
- Create: `tests/test_context_compactor.py`
- Create: `tests/test_memory_integration.py`

**Interfaces:**
- Consumes: `List[ChatMessage]`, `HybridRetriever`.
- Produces: `ContextCompactor(max_tokens: int = 4000)` with:
  - `compact(messages: List[ChatMessage], store: Optional[SQLiteMemoryStore] = None) -> List[ChatMessage]`
- Updates `ModelGateway` to inject retrieved memory context into prompt and auto-archive compacted turns.

- [ ] **Step 1: Write the failing test in `tests/test_context_compactor.py`**
```python
def test_context_compactor_prunes_oversized_history():
    compactor = ContextCompactor(max_tokens=200)

    # Create 20 conversation turns (approx 600 words > 200 tokens)
    messages = [ChatMessage(role=Role.SYSTEM, content="You are SHAMU.")]
    for i in range(10):
        messages.append(ChatMessage(role=Role.USER, content=f"User turn {i} with some additional filler text for token testing."))
        messages.append(ChatMessage(role=Role.ASSISTANT, content=f"Assistant turn {i} explaining details about task {i}."))

    compacted = compactor.compact(messages)
    # Must preserve System prompt and recent turns while staying under budget
    assert compacted[0].role == Role.SYSTEM
    assert len(compacted) < len(messages)
    assert compacted[-1].content == messages[-1].content
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_context_compactor.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'shamu.memory.context_compactor'`)

- [ ] **Step 3: Implement `ContextCompactor` in `src/shamu/memory/context_compactor.py`**
- Estimate tokens accurately (~1.3 tokens per whitespace-separated word).
- If total tokens $\le \text{max\_tokens}$, return original list unchanged.
- If exceeding:
  - Retain `messages[0]` if `role == Role.SYSTEM`.
  - Retain the latest $N$ turns from the end that fit within the remaining budget.
  - Insert a concise marker message indicating older turns were archived to persistent memory.
- If `store` is provided, archive pruned turns to `SQLiteMemoryStore`.
- Update `src/shamu/memory/__init__.py` with all public exports.

- [ ] **Step 4: Run integration test and full test suite to verify 100% pass**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" -v`
Expected: All tests pass (previous 63 + new Phase 2 tests).

- [ ] **Step 5: Commit**
```bash
git add src/shamu/memory/context_compactor.py src/shamu/memory/__init__.py tests/test_context_compactor.py tests/test_memory_integration.py
git commit -m "feat(memory): implement ContextCompactor and complete Phase 2 integration"
```

