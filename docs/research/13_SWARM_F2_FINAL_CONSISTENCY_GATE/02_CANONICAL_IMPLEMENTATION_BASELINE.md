# S.H.A.M.U. — Canonical Implementation Baseline

**Document ID:** `02_CANONICAL_IMPLEMENTATION_BASELINE`  
**Classification:** Authoritative Technical Blueprint & System Baseline  
**Author:** Swarm F.2 Independent Consistency Gate  
**Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Git Baseline Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Final Architecture Gate  
**Date:** 2026-11-14  

---

## 1. Product Identity, Core Vision & Preserved Owner Mandate

### 1.1 Product Identity
**S.H.A.M.U.** (**S**ecure **H**euristic **A**utonomous **M**achine **U**tility) is a **local-first, privacy-respecting, security-hardened personal AI desktop assistant engineered natively for Microsoft Windows 11**.

S.H.A.M.U. is designed from the ground up for a **single user on consumer-grade laptop hardware** (specifically optimized for a local 6GB VRAM GPU such as the NVIDIA RTX 3050 Laptop GPU and hybrid multi-core CPUs like the Intel Core i5-12450HX).

### 1.2 Preserved Owner Mandate
The implementation baseline strictly preserves the project owner's non-negotiable operational constraints:
1. **On-Demand Execution:** S.H.A.M.U. operates as an **on-demand desktop companion**. It does **NOT** run continuously in the background by default.
2. **Zero Lingering Resources:** When the user closes the desktop window, the process terminates completely (**0 MB RAM, 0% CPU, 0 lingering threads or handles**).
3. **No Ambient Microphone:** Voice interaction is initiated strictly through an explicit **Push-to-Talk (PTT)** UI listen button or global hotkey. No always-listening wake-word daemon exists.
4. **Decoupled Extensions:** System tray minimization and Windows startup launch are strictly user-configured opt-in toggles (`minimize_to_tray_on_close = False`, `launch_at_startup = False`).
5. **No Session 0 Windows Service:** S.H.A.M.U. executes exclusively in the user's interactive Windows session (Session 1+).

---

## 2. Core Architectural Subsystems

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                              S.H.A.M.U. RUNTIME ARCHITECTURE                           │
├────────────────────────────────────────────────────────────────────────────────────────┤
│                                                                                        │
│   [ User Input: Desktop GUI Window / PTT Button / Global Hotkey / CLI Terminal ]       │
│                                           │                                            │
│                                           ▼                                            │
│   [ Agent Worker / Orchestrator: Bounded 5-Turn ReAct Loop (src/shamu/agent/) ]        │
│          │                                 │                              │            │
│          ▼                                 ▼                              ▼            │
│   ┌──────────────┐                  ┌──────────────┐               ┌──────────────┐    │
│   │ Memory Tier  │                  │ Security Tier│               │ Gateway Tier │    │
│   │              │                  │              │               │              │    │
│   │• Context     │                  │• ToolRegistry│               │• Ollama      │    │
│   │  Compactor   │                  │• Execution   │               │  (Local GPU) │    │
│   │• FTS5 Lexical│                  │  Firewall    │               │• OpenRouter  │    │
│   │  Archive     │                  │• PathGuard   │               │  (Cloud Fall)│    │
│   │• Curated Fact│                  │• ProcessGuard│               │• Priority    │    │
│   │  Vector LTM  │                  │  (2GB Job)   │               │  Router      │    │
│   │• Hybrid RRF  │                  │• ApprovalMgr │               │              │    │
│   └──────────────┘                  └──────────────┘               └──────────────┘    │
│                                                                                        │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 Cognitive Execution Engine
- **Single-Agent Bounded ReAct Loop:** Enforced by `AgentOrchestrator` (`src/shamu/agent/orchestrator.py:35-180`). Maximum 5 hops per user turn (`max_turns=5`).
- **Unified Tool Parsing & Reassembly:** Reassembles fragmented streaming tool deltas (IDs, names, arguments) deterministically across GUI, CLI REPL, and prompt modes.
- **Fail-Closed Final Synthesis:** If the turn limit is reached, tools are disabled and a final assistant synthesis is requested.

### 2.2 Security Kernel & Sandbox
- **Execution Firewall:** `ExecutionFirewall` (`src/shamu/security/firewall.py:45-210`) intercepts all tool calls. Enforces 3 permission tiers:
  - **Tier 1 (Autonomous):** Read-only, safe operations (`read_file`, `list_directory`). Confined by PathGuard.
  - **Tier 2 (Interactive Approval):** State-modifying, low/medium-risk operations (`write_file`). Single-use HMAC cryptographic token required.
  - **Tier 3 (Double-Confirmation Approval):** High-risk, destructive operations (`powershell_exec`, `kill_process`). 30-second countdown, explicit confirmation checkbox.
- **Win32 Job Object Process Guard:** `WindowsProcessGuard` (`src/shamu/security/process_guard.py:411`) spawns processes with `CREATE_SUSPENDED` (0x04), attaches them to a Win32 Job Object with a **2.0 GB memory ceiling** (`JOB_OBJECT_LIMIT_JOB_MEMORY`), limits execution to a strict 11-cmdlet PowerShell AST allowlist under `ConstrainedLanguage`, enforces a 15.0s timeout reaper, and terminates process trees on close (`KILL_ON_JOB_CLOSE`).
- **Path Guard:** `WindowsPathGuard` (`src/shamu/security/path_guard.py:25-110`) uses Win32 `GetFinalPathNameByHandleW` via `os.path.realpath()` to eliminate NTFS junction escapes and enforces secret denylists (`.env`, `master.key`, `.git`).
- **Tamper-Evident Audit Ledger:** `AuditLedger` (`src/shamu/security/audit_ledger.py`) logs every tool request, approval, and execution in an append-only SQLite database with HMAC-SHA256 chained hashing and DPAPI master key encryption.

### 2.3 Model Gateway & Provider Failover
- **Priority Routing:** `ModelGateway` (`src/shamu/gateway/router.py`) routes queries primarily to local Ollama (`qwen2.5-coder:7b` / `llama3.1:8b`).
- **Cloud Fallover:** If Ollama is offline, times out, or fails, the gateway automatically falls back to OpenRouter (`anthropic/claude-3.5-sonnet` or `openai/gpt-4o`).
- **Token Synchronization:** On failover, `reset_turn=True` resets the streaming buffer to prevent corrupted token concatenations.

### 2.4 Three-Tier Memory Architecture
- **Tier 1: Working Context Buffer:** Active conversation history managed in memory and pruned by `ContextCompactor` (`src/shamu/memory/context_compactor.py`) when exceeding the token budget (default: 4,096 tokens).
- **Tier 2: Searchable Conversation Archive:** Pruned dialogue turns are archived transactionally to `SQLiteMemoryStore` (`src/shamu/memory/sqlite_store.py`) with `category="conversation_history"` and indexed in SQLite FTS5 (`memories_fts`) for lexical BM25 retrieval. **Vectors are not computed for raw turns.**
- **Tier 3: Curated Declarative Long-Term Memory:** Explicit user facts (e.g., hardware specs, preferences, persistent instructions) are embedded using FastEmbed ONNX (`BAAI/bge-small-en-v1.5`, 384 dimensions) and stored in SQLite `embeddings`. Retrieved via `HybridRetriever` (`src/shamu/memory/hybrid.py`) using Reciprocal Rank Fusion ($k=60$).
- **Prompt Injection Defense:** Retrieved memories are wrapped in `<untrusted_context>` blocks and **strictly barred from `Role.SYSTEM`**, residing exclusively in `Role.USER` reference blocks.

### 2.5 Unified Speech Subsystem
- **Audio Capture:** `PushToTalkCapture` (`src/shamu/speech/audio_capture.py`) records 16kHz mono PCM via `sounddevice` with a 200ms pre-speech ring buffer. Audio endpoints open only while PTT is pressed.
- **Voice Activity Detection:** `VoiceActivityDetector` (`src/shamu/speech/vad.py`) runs Silero VAD ONNX with recurrent LSTM state tensors to short-circuit trailing silence (600ms threshold).
- **Speech-to-Text:** `FasterWhisperSTT` (`src/shamu/speech/stt.py`) executes CTranslate2 CPU INT8 inference with `cpu_threads=4` without modifying process CPU affinity.
- **Speech Synthesis:** `TextToSpeech` (`src/shamu/speech/tts.py`) synthesizes audio via Piper ONNX sandboxed in `WindowsProcessGuard`, split into sentences via `SentenceSplitter`, with Windows SAPI5 fallback.
- **Unified Pipeline:** Spoken queries are routed directly through `AgentOrchestrator`, providing speech turns with full tool-calling, firewall, and memory capabilities.

---

## 3. Canonical 32-Capability Master Inventory

The following table establishes the immutable 32-capability census for S.H.A.M.U.:

| Capability ID | Capability Name | Requirement ID | Component Status | Integration Status | Workflow Status | Primary Source / Symbol | Primary Test Evidence | Priority | Dependencies |
| :--- | :--- | :--- | :---: | :---: | :---: | :--- | :--- | :---: | :--- |
| **CAP-01** | Bounded ReAct Agent Loop | `FR-01` | **Verified** | **Connected** | **Usable with limits** | `src/shamu/agent/orchestrator.py` | `test_agent_orchestrator.py` | **P0** | CAP-02, 05, 08 |
| **CAP-02** | Dynamic Tool Registry & Schema | `FR-02` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/tool_registry.py` | `test_tool_registry.py` | **P0** | None |
| **CAP-03** | Interactive Action Approval Modal | `FR-03` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/approval_manager.py` | `test_approval_manager.py` | **P0** | None |
| **CAP-04** | Cryptographic Audit Ledger | `FR-04` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/audit_ledger.py` | `test_audit_ledger.py` | **P0** | CAP-09 |
| **CAP-05** | Execution Firewall & Gateway | `FR-05` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/firewall.py` | `test_firewall.py` | **P0** | CAP-02, 03, 04, 31 |
| **CAP-06** | Local Model Inference (Ollama) | `FR-06` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/gateway/ollama_provider.py` | `test_ollama_provider.py` | **P0** | None |
| **CAP-07** | Cloud Model Failover (OpenRouter) | `FR-07` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/gateway/openrouter_provider.py` | `test_openrouter_provider.py` | **P0** | CAP-09 |
| **CAP-08** | Model Gateway & Router | `FR-08` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/gateway/router.py` | `test_gateway_failover.py` | **P0** | CAP-06, 07 |
| **CAP-09** | DPAPI Secret Encryption | `FR-09` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/audit_ledger.py:52` | `test_secret_protection.py` | **P0** | None |
| **CAP-10** | SQLite Memory Store (WAL, FTS5) | `FR-10` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/memory/sqlite_store.py` | `test_memory_sqlite.py` | **P0** | None |
| **CAP-11** | Dense Vector Embeddings | `FR-11` | **Verified** | **Partially Connected** | **Partially Usable** | `src/shamu/memory/embedding.py` | `test_memory_embedding.py` | **P0** | None |
| **CAP-12** | Hybrid Retrieval Engine (RRF) | `FR-12` | **Verified** | **Partially Connected** | **Usable with limits** | `src/shamu/memory/hybrid.py` | `test_memory_hybrid.py` | **P0** | CAP-10, 11 |
| **CAP-13** | Context Compaction & Archival | `FR-13` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/memory/context_compactor.py` | `test_context_compactor.py` | **P0** | CAP-10 |
| **CAP-14** | Sandboxed Filesystem Tools | `FR-14` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/firewall.py:228` | `test_path_guard.py` | **P0** | CAP-31 |
| **CAP-15** | Sandboxed Web Search Tool | `FR-15` | **Missing** | **Not connected** | **Unavailable (Unbuilt)** | *Unimplemented in codebase* | *No test file* | **P2** | CAP-05 |
| **CAP-16** | Search Local History Tool | `FR-16` | **Verified** | **Broken Wire** | **Broken Wire** | `src/shamu/security/firewall.py:348` | `test_firewall.py` | **P0** | CAP-10 |
| **CAP-17** | System Telemetry Tool | `FR-17` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/firewall.py:382` | `test_firewall.py` | **P1** | None |
| **CAP-18** | Process Guard & PowerShell AST | `FR-18` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/security/process_guard.py` | `test_process_guard.py` | **P0** | CAP-31 |
| **CAP-19** | Push-To-Talk Audio Capture | `FR-19` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/speech/audio_capture.py` | `test_audio_capture.py` | **P0** | None |
| **CAP-20** | Silero VAD Frame Short-Circuit | `FR-20` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/speech/vad.py` | `test_vad.py` | **P0** | None |
| **CAP-21** | Faster-Whisper Local STT | `FR-21` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/speech/stt.py` | `test_stt.py` | **P0** | None |
| **CAP-22** | Sandboxed Piper Local TTS | `FR-22` | **Verified** | **Partially Connected** | **Partially Usable** | `src/shamu/speech/tts.py` | `test_tts.py` | **P0** | CAP-18 |
| **CAP-23** | Integrated Voice Pipeline | `FR-23` | **Verified** | **Partially Connected** | **Usable with limits** | `src/shamu/speech/pipeline.py` | `test_speech_pipeline.py` | **P0** | CAP-19, 20, 21, 22 |
| **CAP-24** | PySide6 Desktop Chat Interface | `FR-24` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/ui/window.py`, `app.py` | `test_ui_window.py` | **P0** | CAP-01 |
| **CAP-25** | System Tray & Global Hotkey | `FR-25` | **Verified** | **Connected** | **Usable with limits** | `src/shamu/ui/tray.py`, `hotkey.py` | `test_tray.py`, `test_hotkey.py` | **P1** | None |
| **CAP-26** | Settings & Configuration UI | `FR-26` | **Missing** | **Not connected** | **Unavailable (Unbuilt)** | *Unimplemented in codebase* | *No test file* | **P1** | None |
| **CAP-27** | Terminal Interactive CLI REPL | `FR-27` | **Verified** | **Connected** | **Complete & verified** | `src/shamu/cli.py` | `test_cli.py` | **P0** | CAP-01, 08 |
| **CAP-28** | Background Tasks & Scheduler | `FR-28` | **Missing** | **Not connected** | **Deferred (Opt-in)** | *Unimplemented in codebase* | *No test file* | **P2** | None |
| **CAP-29** | Win11 Action Center Toasts | `FR-29` | **Missing** | **Not connected** | **Unavailable (Unbuilt)** | *Unimplemented in codebase* | *No test file* | **P2** | None |
| **CAP-30** | Multi-Agent Task Delegation | `FR-30` | **Missing** | **Not connected** | **Deferred (Tier 4)** | *Unimplemented in codebase* | *No test file* | **P4** | CAP-01 |
| **CAP-31** | Win32 Job Object & Path Kernel | `FR-31` | **Verified** | **Connected** | **Complete & verified** | `process_guard.py`, `path_guard.py` | `test_process_guard.py` | **P0** | None |
| **CAP-32** | Standalone Windows Packaging | `FR-32` | **Verified** | **Connected** | **Usable with limits** | `shamu.spec` | *Manual build* | **P1** | None |

---

## 4. Hardware Squeeze & Resource Budgets

### 4.1 Target Machine Profile
- **GPU:** NVIDIA GeForce RTX 3050 6GB Laptop GPU (6,144 MiB VRAM). Usable VRAM after Windows DWM allocation: **~5,340 MB**.
- **CPU:** 12th Gen Intel Core i5-12450HX (8C/12T: 4 Performance cores up to 4.4 GHz, 4 Efficient cores up to 3.1 GHz).
- **RAM:** 16.48 GB DDR5.
- **OS:** Microsoft Windows 11 Home Single Language (Build 26300, 64-bit).

### 4.2 Resource Allocation Invariants
1. **GPU Exclusivity:** GPU VRAM is reserved **exclusively for Ollama local LLM execution**.
2. **Quantized KV Cache:** Mandatory 8-bit quantized KV cache (`q8_0`, ~420 MB at 8k context) ensures 7B/8B Q4 models fit within 5,120 MB VRAM without spilling into system RAM.
3. **CPU Pinning:**
   - Faster-Whisper STT is pinned strictly to **CPU INT8** (`cpu_threads=4`).
   - FastEmbed ONNX embeddings are pinned strictly to **CPU**.
   - Piper TTS synthesis is pinned strictly to **CPU** within a 2GB Job Object.
4. **On-Demand Footprint:**
   - When active in GUI: <500 MB RAM.
   - When idle: <80 MB RAM.
   - When closed: **0 MB RAM, 0% CPU**.
