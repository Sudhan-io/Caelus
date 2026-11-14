# S.H.A.M.U. — LLM Gateway & Memory Subsystem Assessment

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/04_LLM_AND_MEMORY_ASSESSMENT.md`  
**Author:** Chief Engineering Coordinator (Specialist Agents E2 & E3 Audit Reports)  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. LLM Gateway & Provider Ecosystem Assessment

### 1.1 Implemented Providers
- **Local Ollama (`OllamaProvider`)**: Uses `/v1/chat/completions`. Features full streaming SSE chunks, fragmented multi-tool call reassembly by index (`tool_call_builders`), inference parameter injection (`num_ctx`, `keep_alive`, `flash_attention`, `cache_type_k/v`), and persistent connection pooling.
- **Cloud OpenRouter (`OpenRouterProvider`)**: Uses `https://openrouter.ai/api/v1/chat/completions`. Features dual-source authentication (Windows DPAPI via `keyring` or environment variable `OPENROUTER_API_KEY`), required headers (`HTTP-Referer`, `X-Title`), index-isolated tool streaming, and status code mapping.

### 1.2 Gateway Deficiencies & Missing Capabilities
- **Native SDKs Missing**: No direct provider adapters exist for OpenAI, Anthropic, Google Gemini, Groq, or Azure. All cloud traffic depends entirely on OpenRouter as a single proxy.
- **Mid-Stream Failover UI Sync**: **IMPLEMENTED**. When the local provider drops mid-stream, `ModelGateway.stream_chat()` emits `turn_reset` and `clear_partial` signals to the UI bridge, purging partial tokens and corrupt tool calls before cloud fallback tokens stream into view.
- **Dynamic Model Switching**: **PLACEHOLDER**. Models are statically locked to configuration values (`local_model`, `fallback_model`). There is no dynamic model routing based on task complexity or prompt classification.
- **Model Capability Awareness**: The gateway blindly passes `tools` payloads to endpoints without verifying whether the model architecture supports tool calling.
- **Context Window Asymmetry**: Local is fixed to `num_ctx=4096`, while cloud context limits are uninspected. `ContextCompactor` unilaterally prunes context at 4,000 tokens, discarding the 1M+ token capacity of models like Gemini 2.5 Flash.
- **Token Accounting & Costs**: Streaming turns (`stream_chat`) do not request token usage metadata. Zero token accounting, pricing data, or cost tracking exists.
- **Rate-Limit Backoff**: HTTP 429 immediately raises `ProviderUnavailableError`; no exponential backoff or retry logic exists.

---

## 2. Memory, Personalization & Knowledge Assessment

### 2.1 Storage & Retrieval Mechanics
- **SQLite Storage (`SQLiteMemoryStore`)**: **IMPLEMENTED**. High-grade thread-safe WAL mode, `busy_timeout=30s`, FTS5 BM25 lexical search, and binary BLOB vector storage. Microbenchmarks achieve 1.55ms vector search across 1,200 records.
- **Dense Embeddings (`EmbeddingEngine`)**: **IMPLEMENTED**. FastEmbed ONNX `BAAI/bge-small-en-v1.5` with L2 normalization and async threadpool offloading.
- **Hybrid Retrieval (`HybridRetriever`)**: **IMPLEMENTED**. Combines BM25 and cosine similarity via normalized Reciprocal Rank Fusion ($k=60$).
- **Anti-Prompt Injection Envelopes**: **IMPLEMENTED**. Retrieved memories are wrapped in `<retrieved_context integrity="untrusted">` with delimiter breakout escaping, preventing untrusted records from gaining system execution authority.

### 2.2 Critical Integration Gaps & Broken Workflows
- **Zero Autonomous Fact Extraction**: S.H.A.M.U. never extracts structured facts, entity relationships, or user preferences. Memory ingestion only occurs when conversation history overflows the 4,000-token budget and dumps raw turns into SQLite.
- **Zero Embeddings in Production Database**: `ContextCompactor` archives pruned turns with `embedding=None`. Because embeddings are never computed during compaction, the `embeddings` table remains completely empty in real usage, forcing `HybridRetriever` to silently degrade to pure lexical BM25 keyword matching.
- **Memory Search Tool Crash**: `search_local_history` fails immediately on invocation because `memory_store` is not passed to `ExecutionFirewall` during application startup in `app.py` or `cli.py`.
- **CLI Memory Disconnect**: `HybridRetriever` is neither imported nor instantiated in `cli.py`. CLI turns perform zero memory retrieval.
- **No User Management Interface**: Users have zero UI widgets in the GUI or commands in the CLI to browse, search, edit, or delete stored memories.
- **No Document Ingestion (RAG)**: Zero PDF loaders, text chunkers, or codebase vector indexers exist.
