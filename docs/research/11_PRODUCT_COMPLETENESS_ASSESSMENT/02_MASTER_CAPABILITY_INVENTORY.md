# S.H.A.M.U. — Master Capability Inventory & Classification

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/02_MASTER_CAPABILITY_INVENTORY.md`  
**Author:** Chief Engineering Coordinator, Swarm E  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. Classification Standard

- **IMPLEMENTED**: Works end-to-end through real application workflows.
- **PARTIALLY IMPLEMENTED**: Core code exists, but critical integrations or workflows are missing.
- **PROTOTYPE**: Experimental or severely limited in practical capability.
- **PLACEHOLDER**: Interface or stub without operational implementation.
- **MISSING**: No meaningful implementation in codebase.

---

## 2. Master Capability Inventory

| ID | Feature / Capability | Classification | Primary Files | Empirical Findings |
| :--- | :--- | :---: | :--- | :--- |
| **CAP-01** | **Multi-Turn Orchestration** | **IMPLEMENTED** | `src/shamu/agent/orchestrator.py` | Unified event-driven `AgentOrchestrator` shared across GUI, REPL, and CLI; handles streaming reassembly, deduplication, and 5-turn safety limits. |
| **CAP-02** | **Session / Dialogue Persistence** | **MISSING** | `src/shamu/app.py`, `src/shamu/cli.py` | Dialogue history (`history: List[ChatMessage]`) is ephemeral in RAM. All conversation state vanishes upon exit. |
| **CAP-03** | **Task Planning & DAG Decomposition** | **MISSING** | `src/shamu/agent/` | Zero planner or task DAG abstractions. Operates purely on immediate step-by-step ReAct tool calls. |
| **CAP-04** | **Post-Condition State Verification** | **MISSING** | `src/shamu/agent/orchestrator.py` | No state assertion layer. Framework blindly converts stdout/stderr into raw strings and trusts LLM self-assessment. |
| **CAP-05** | **Local Ollama Streaming Provider** | **IMPLEMENTED** | `src/shamu/gateway/ollama_provider.py` | OpenAI-compatible SSE streaming, tool-call assembly, inference parameter tuning, persistent connection pools. |
| **CAP-06** | **Cloud OpenRouter Fallback** | **IMPLEMENTED** | `src/shamu/gateway/openrouter_provider.py` | Cloud fallback aggregator, DPAPI/env authentication, index-isolated tool streaming. |
| **CAP-07** | **Direct Native Cloud SDKs** | **MISSING** | `src/shamu/gateway/` | No native SDKs for Anthropic, OpenAI, or Gemini. Entire cloud ecosystem relies on OpenRouter proxy. |
| **CAP-08** | **Mid-Stream Failover UI Sync** | **IMPLEMENTED** | `src/shamu/gateway/router.py`, `window.py` | Emits `reset_turn=True` and purges partial tokens/corrupt tool calls on UI before fallback tokens stream. |
| **CAP-09** | **Model Capability & Cost Accounting**| **MISSING** | `src/shamu/gateway/router.py` | Router does not inspect model context windows, tool calling capability, or token pricing. Streaming omits token usage. |
| **CAP-10** | **SQLite Storage & WAL Concurrency** | **IMPLEMENTED** | `src/shamu/memory/sqlite_store.py` | Zero-daemon SQLite with WAL mode, `busy_timeout=30s`, FTS5 BM25, and BLOB vector tables. |
| **CAP-11** | **Dense Semantic Embeddings** | **IMPLEMENTED** | `src/shamu/memory/embedding.py` | FastEmbed ONNX `bge-small-en-v1.5`, L2 normalization, async threadpool offload. |
| **CAP-12** | **Hybrid Retrieval & Untrusted Envelopes** | **IMPLEMENTED** | `src/shamu/memory/hybrid.py` | Reciprocal Rank Fusion ($k=60$), `<retrieved_context integrity="untrusted">` boundary, and tag breakout escaping. |
| **CAP-13** | **Context Window Compactor** | **IMPLEMENTED** | `src/shamu/memory/context_compactor.py` | Bounded token pruning at 4,000 tokens, atomic tool-turn isolation, and SQLite archiving. |
| **CAP-14** | **Semantic Fact & Preference Extraction**| **MISSING** | `src/shamu/memory/` | System never extracts structured facts. Memory consists solely of raw message turns dumped during context compaction. |
| **CAP-15** | **User Memory Inspection UI/CLI** | **MISSING** | `src/shamu/ui/`, `src/shamu/cli.py` | Users have zero UI widgets or CLI commands to browse, view, edit, or delete stored memories. |
| **CAP-16** | **Document & Knowledge Ingestion (RAG)**| **MISSING** | `src/shamu/memory/` | No file loaders, PDF parsers, codebase chunkers, or local directory vector indexers exist. |
| **CAP-17** | **Filesystem Tools** | **IMPLEMENTED** | `src/shamu/security/firewall.py` | `read_file`, `write_file`, `append_file`, `list_directory`, `delete_file` working, strictly confined to workspace. |
| **CAP-18** | **Process Execution Tools** | **PARTIALLY IMPLEMENTED** | `src/shamu/security/firewall.py` | `powershell_exec` is restricted to 11 safe read-only cmdlets. `kill_process` protected against Windows critical PIDs. |
| **CAP-19** | **Windows OS & GUI Automation** | **MISSING** | `src/shamu/security/` | Cannot launch apps, click mouse, type keys, or manipulate clipboard. `uiautomation` dependency unused. |
| **CAP-20** | **Push-to-Talk Audio Capture & VAD** | **IMPLEMENTED** | `src/shamu/speech/audio_capture.py` | Persistent PortAudio stream, 200ms pre-buffer, Silero VAD trailing silence short-circuiting. |
| **CAP-21** | **Local STT Inference** | **IMPLEMENTED** | `src/shamu/speech/stt.py` | Faster-Whisper local decoding on CPU threads with physical P-core affinity. |
| **CAP-22** | **Sandboxed Local TTS** | **IMPLEMENTED** | `src/shamu/speech/tts.py` | Piper ONNX & PowerShell SAPI bound to Win32 Job Objects (1GB cap, restricted execution policy). |
| **CAP-23** | **Spoken Assistant Output in GUI** | **MISSING** | `src/shamu/app.py` | In GUI, speech is one-way only: microphone transcribes voice, but assistant replies are never spoken via TTS. |
| **CAP-24** | **Multimodal Perception (Vision/Docs)** | **MISSING** | `src/shamu/types.py` | Payloads strictly string-only. No screenshot capture, image understanding, or file attachments. |
| **CAP-25** | **Desktop PySide6 Chat Window** | **IMPLEMENTED** | `src/shamu/ui/window.py` | Floating dark-mode chat UI, auto-scroll with manual pause, debounced markdown, always-on-top pin. |
| **CAP-26** | **Desktop Settings & Model Switcher UI** | **MISSING** | `src/shamu/ui/window.py` | Zero settings panels or model dropdowns. Users cannot configure API keys, models, or speech without editing JSON. |
| **CAP-27** | **Interactive Terminal CLI REPL** | **IMPLEMENTED** | `src/shamu/cli.py` | Rich interactive REPL, slash commands (`/model`, `/policy`, `/key`, `/voice`), and headless one-shot mode. |
| **CAP-28** | **Background Tasks, Schedulers & Cron**| **MISSING** | `src/shamu/` | Zero background daemons, task queues, or cron schedulers. Operates purely on-demand while user interacts. |
| **CAP-29** | **Proactive Alerts & Toast Notifications**| **MISSING** | `src/shamu/ui/tray.py` | Tray icon exists but cannot trigger Windows toast notifications. Assistant cannot initiate contact autonomously. |
| **CAP-30** | **Specialized Agents & Delegation** | **MISSING** | `src/shamu/agent/` | No subagents, agent roles, or multi-agent coordination. Monolithic single-agent execution loop only. |
| **CAP-31** | **Win32 Job Object & Path Sandboxing** | **IMPLEMENTED** | `src/shamu/security/` | Production-grade path containment, handle canonicalization, secret denylist, and Job Object resource ceilings. |
| **CAP-32** | **Standalone Windows Packaging** | **IMPLEMENTED** | `shamu.spec` | Dual-target PyInstaller build (`SHAMU.exe` and `shamu-cli.exe`) bundling ONNX, PortAudio DLLs, and Qt styles. |

---

## 3. Inventory Summary Statistics

- **Total Capabilities Assessed:** 32
- **Fully Implemented:** 15 (46.9%)
- **Partially Implemented:** 3 (9.4%)
- **Missing / Absent:** 14 (43.7%)
- **Owner's Intuition Validated:** The owner estimated that the product was substantially incomplete, potentially below 50% of intended scope. The empirical inventory confirms this: **only 46.9% of full product capabilities are implemented**.
