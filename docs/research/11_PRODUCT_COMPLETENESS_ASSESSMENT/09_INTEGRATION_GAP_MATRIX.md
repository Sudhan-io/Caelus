# S.H.A.M.U. — Subsystem Integration Gap Matrix

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/09_INTEGRATION_GAP_MATRIX.md`  
**Author:** Chief Engineering Coordinator, Swarm E  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. System Integration Overview

S.H.A.M.U. contains several excellently engineered isolated subsystems. However, the difference between a collection of tested libraries and a coherent product lies in **end-to-end integration across user workflows**.

This matrix tracks communication boundaries between major subsystems, identifying where wiring is complete, where it is broken, and where it is absent.

```
                    +------------------------------------------+
                    |           PRESENTATION LAYER             |
                    |   PySide6 Desktop GUI  |   Terminal CLI  |
                    +------------+--------------------+--------+
                                 |                    |
                                 | (Missing TTS)      | (Bypasses Orchestrator on Voice)
                                 ▼                    ▼
                    +------------------------------------------+
                    |             AGENT ORCHESTRATOR           |
                    |   Unified Multi-Turn ReAct Loop          |
                    +------------+--------------------+--------+
                                 |                    |
             +-------------------+                    +-------------------+
             | (Missing in CLI)                       | (Broken Wire in App/CLI)
             ▼                                        ▼
+-------------------------+              +-------------------------+
|    MEMORY SUBSYSTEM     |              |     SECURITY FIREWALL   |
| - SQLite WAL Store      |              | - Tool Registry         |
| - Hybrid Retriever      |              | - PathGuard & JobObject |
| - Context Compactor     |              | - Audit Ledger          |
+-------------------------+              +------------+------------+
                                                      |
                                                      ▼
                                         +-------------------------+
                                         |     CONCRETE TOOLS      |
                                         | (search_local_history   |
                                         |  FAILS: no memory_store)|
                                         +-------------------------+
```

---

## 2. Cross-Subsystem Integration Matrix

| Producer Subsystem | Consumer Subsystem | Intended Interface | Real Implementation Status | Diagnostic Finding |
| :--- | :--- | :--- | :---: | :--- |
| **Speech Pipeline** | **Desktop GUI (`app.py`)** | Voice turn-taking with spoken TTS output | **BROKEN / ONE-WAY** | PTT records and transcribes voice into text, but `AgentWorker._process_chat` never invokes `VoicePipeline.speak()`. The GUI assistant never speaks back. |
| **Speech Pipeline** | **Terminal CLI (`cli.py`)** | Spoken conversation through `AgentOrchestrator` | **FRACTURED / DISCONNECTED** | In CLI, `/voice` command completely bypasses `AgentOrchestrator` and calls `gateway.stream_chat()` directly, disabling all tools, memory retrieval, and firewall protection during voice turns. |
| **Dynamic Lexicon** | **Voice Pipeline (`pipeline.py`)** | Vocabulary biasing for Whisper | **DISCONNECTED** | `DynamicLexicon` builds domain prompts, but `pipeline.lexicon` is initialized as `None` in both GUI and CLI. |
| **Memory Store** | **Terminal CLI (`cli.py`)** | Hybrid retrieval of user facts | **MISSING** | `HybridRetriever` is not imported or instantiated in `cli.py`. CLI turns perform zero memory retrieval. |
| **Memory Store** | **Security Firewall (`firewall.py`)** | Memory search tool (`search_local_history`) | **BROKEN WIRING** | `ExecutionFirewall` expects `memory_store` to execute `search_local_history`, but neither `app.py` nor `cli.py` supplies it, causing runtime error on execution. |
| **Context Compactor**| **Embedding Engine (`embedding.py`)** | Dense vectors for archived turns | **DISCONNECTED** | `ContextCompactor` archives pruned turns with `embedding=None`, leaving the `embeddings` table completely empty in production. |
| **Model Gateway** | **Desktop GUI (`app.py`)** | Dynamic model switching & configuration | **MISSING** | GUI lacks model selection widgets or settings drawers. Models are locked to boot JSON. |
| **Model Gateway** | **Agent Orchestrator** | Token accounting & rate-limit backoff | **MISSING** | `stream_chat` omits usage statistics; rate-limit HTTP 429 fails immediately without backoff. |
| **System Tray** | **Windows OS / Notifications** | Proactive desktop toast alerts | **MISSING** | `ShamuTrayIcon` lacks notification APIs; system cannot proactively alert the user. |
| **Agent Core** | **Task State / SQLite** | Conversation session persistence | **MISSING** | No `sessions` or `conversations` tables exist; multi-turn history resets on exit. |

---

## 3. Summary of Critical Integration Disconnects

1. **The Silent GUI Speech Disconnect**: While speech capture works, the GUI has no code path to speak responses aloud.
2. **The CLI Voice Security Bypass**: Voice mode in the CLI circumvents the `AgentOrchestrator` and `ExecutionFirewall`, leaving voice queries without tool capabilities or security auditing.
3. **The Memory Tool Failure**: The only memory tool provided to the LLM (`search_local_history`) fails on invocation because the memory store reference was not passed during firewall instantiation.
4. **The Empty Vector Search Fallback**: Because compactor archives omit embeddings, dense vector search is never populated, silently forcing hybrid retrieval into pure lexical BM25.
5. **The Ephemeral RAM Boundary**: The lack of session tables means S.H.A.M.U. has no cross-session conversational memory, resetting to a blank slate every time the application starts.
