# S.H.A.M.U. — Canonical Product Requirements Specification

**Document ID:** `02_CANONICAL_PRODUCT_REQUIREMENTS`  
**Classification:** Product Management & System Engineering Specification  
**Author:** Swarm F Lead Architecture Coordinator  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Analysis & Specification  

---

## 1. Product Vision & Value Proposition

### 1.1 The Identity of S.H.A.M.U.
**S.H.A.M.U.** (**S**ecure **H**euristic **A**utonomous **M**achine **U**tility) is a **local-first, privacy-respecting, security-hardened personal AI assistant engineered natively for Microsoft Windows 11**.

Unlike enterprise AI agents that depend on centralized cloud infrastructure, transmit user telemetry, or execute arbitrary terminal commands without boundaries, S.H.A.M.U. is designed from the ground up for a **single user on consumer-grade hardware** (specifically optimized for a local 6GB VRAM GPU or modern multi-core CPU).

### 1.2 Core Value Pillars
1. **Absolute Local Privacy:** User conversations, files, audit logs, and memories never leave the local machine unless explicitly routed to a cloud provider via user-configured API keys.
2. **Deterministic Security Containment:** The LLM is strictly treated as an untrusted reasoning core. All actions, file reads, process spawns, and memory queries are intercepted and governed by deterministic kernel security boundaries: Win32 Job Objects, NTFS canonical path checks, an immutable HMAC-SHA256 audit ledger, and user-facing interactive cryptographic token approvals.
3. **Frictionless Desktop Integration:** Integrated into Windows 11 via a lightweight system tray resident, global push-to-talk hotkeys, native Action Center toast notifications, and dark-themed PySide6 desktop UI.
4. **Resilient Hybrid Intelligence:** Seamless dual-engine operation supporting zero-cost local LLMs via Ollama (`qwen2.5:7b`, `llama3.1:8b`) with automatic, transparent failover to high-capability cloud models (OpenRouter) when configured.

---

## 2. Target User Personas & Core Journeys

### 2.1 Primary Persona: Alex (Privacy-Conscious Power User / Software Engineer)
- **Hardware:** Windows 11 Pro laptop, Intel Core i7, 16GB RAM, NVIDIA RTX 3060 (6GB VRAM), SSD.
- **Pain Points:** Wants an intelligent assistant that can automate local workflows, summarize code, draft technical notes, and control desktop tasks, but **refuses** to send proprietary source code or personal data to proprietary cloud services. Dislikes clunky terminal scripts and refuses to run assistants that execute arbitrary uncontained shell commands.
- **Expectation:** Fast hotkey access, voice interaction, low idle resource usage, transparent approval for sensitive actions, and local memory of past conversations.

### 2.2 Core User Journeys

#### Journey 1: Quick Hotkey Query with Voice & Text (GUI)
1. User presses `Ctrl+Shift+Space` anywhere in Windows.
2. S.H.A.M.U. overlay window smoothly gains focus.
3. User holds the Push-to-Talk button (or spacebar) and speaks: *"Summarize the release notes in my downloads folder."*
4. Silero VAD detects end of speech; Faster-Whisper decodes the audio in <300ms on CPU.
5. The Assistant performs lexical/vector search on memory, discovers the downloads path, queries file metadata via `list_directory`, and synthesizes a concise response.
6. The response streams into the GUI chat while streaming audio clauses synthesize through Piper TTS to the default audio output.

#### Journey 2: Guarded Destructive System Operation
1. User asks: *"Kill all hung python test processes consuming high CPU."*
2. ReAct orchestrator parses the intent and calls `kill_process(pid=4920)`.
3. `ExecutionFirewall` classifies process termination as a **Tier 3 (Destructive) Action**.
4. Execution halts; an interactive Windows Approval Modal appears, displaying the target process name, PID, user token, and a 60-second expiration countdown.
5. User clicks **Approve**; the action executes inside a Win32 Job Object; the result is appended to the HMAC-SHA256 audit log; the GUI confirms termination.

#### Journey 3: Proactive Workspace Monitoring (Tray Resident)
1. S.H.A.M.U. is minimized to the system tray (<80MB RAM idle).
2. An in-process background task detects that the user's weekly battery report is ready or a local scheduled reminder has elapsed.
3. S.H.A.M.U. emits a native Windows 11 Action Center toast: *"S.H.A.M.U. Workspace Alert: Weekly system health check completed."*
4. User clicks the toast notification; the GUI restores smoothly to the foreground.

---

## 3. Product Scope Stratification (4-Tier Framework)

```
┌────────────────────────────────────────────────────────────────────────┐
│ TIER 1: MANDATORY CORE ENGINE (P0 — Immediate Plumbing Fixes)          │
│ • GUI Spoken TTS Audio Output (app.py -> TTS)                          │
│ • Unified CLI Voice Orchestration (cli.py -> AgentOrchestrator)        │
│ • Wire memory_store into ExecutionFirewall (enable search_local_history)│
│ • Compaction Dense Embedding Generation (FastEmbed in background)      │
│ • GUI Multi-line Input Field (QPlainTextEdit / Ctrl+Enter)             │
├────────────────────────────────────────────────────────────────────────┤
│ TIER 2: ESSENTIAL COMPLETENESS (P1 — Usability & Persistence)          │
│ • Dialogue Session Persistence in SQLite across reboots                │
│ • Native Windows Settings Drawer (Model URL, DPAPI keys, thresholds)   │
│ • Header Model Selector Dropdown with live Ollama discovery            │
│ • Interactive SQLite Memory Browser (inspect, search, forget facts)    │
│ • Inno Setup Installer & PyInstaller Distribution Packaging           │
├────────────────────────────────────────────────────────────────────────┤
│ TIER 3: ADVANCED CAPABILITIES (P2 — Desktop Automation & Awareness)    │
│ • Windows System Tray Background Resident (active user session)        │
│ • In-Process Proactive Cron Tasks & Win11 Action Center Toasts         │
│ • Automatic Structured Fact Extraction & User Profile Synthesis        │
│ • Windows UI Automation (pywinauto/accessibility) Screen Interaction   │
│ • Local Document Knowledge Base Ingestion (PDF, TXT, DOCX)             │
├────────────────────────────────────────────────────────────────────────┤
│ TIER 4: EXPERIMENTAL RESEARCH (Speculative — Future Roadmap)           │
│ • Formal Multi-Agent Planner / Task DAG Engine (Gravitas)              │
│ • Dedicated Physical Dual-LLM Quarantine Isolation Process             │
│ • Autonomous Unsupervised File Mutation Swarms                         │
│ • Cloud Cross-Device Sync                                              │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Functional Requirements (FR)

### Subsystem 1: Core Orchestration & LLM Gateway
- **FR-01 (Single ReAct Loop):** The assistant must run a single-agent iterative ReAct loop bounded by a maximum of 5 turns (`max_turns=5`) to prevent runaway API spend or infinite loops.
- **FR-02 (Local-First Gateway):** The assistant must attempt generation against local Ollama first (`http://localhost:11434`), streaming SSE tokens in real-time.
- **FR-03 (Automated Failover):** If Ollama is unreachable, times out, or returns a 5xx error, the gateway must fall back to the configured cloud provider (OpenRouter) with synchronized token context and zero user intervention.
- **FR-04 (Token Sync on Failover):** In a turn where failover occurs, the gateway must call `reset_turn()` on the active turn stream to ensure partial token chunks from the failed provider are discarded before cloud streaming begins.

### Subsystem 2: Security & Execution Containment
- **FR-05 (Path Traversal Prevention):** All filesystem operations must resolve through `WindowsPathGuard`. File paths must be canonicalized via `GetFinalPathNameByHandleW` to eliminate symlink and NTFS junction bypasses.
- **FR-06 (Restricted Read/Write Sandboxes):** Filesystem tools must only read and write within explicitly authorized directories (`allowed_paths`). Access to `%WINDIR%`, `%APPDATA%\Microsoft\Credentials`, and sensitive user files must be rejected deterministically.
- **FR-07 (Win32 Job Object Enforcement):** All subprocess executions (PowerShell, CMD, binaries) must be spawned inside Win32 Job Objects enforcing a 512MB memory limit, 15-second timeout, and automated termination of all child/grandchild processes.
- **FR-08 (Interactive Approval Lifecycle):** Tier 2 (write/modify) and Tier 3 (destructive/execute) tool actions must require interactive user approval. Approval tokens must be 32-byte cryptographic hex strings with a 60-second expiration.
- **FR-09 (Tamper-Evident Audit Ledger):** Every tool invocation, parameter payload, security authorization check, and execution result must be logged to an append-only SQLite table with an HMAC-SHA256 signature chained to the previous record hash.

### Subsystem 3: Speech & Audio Interface
- **FR-10 (Low-Latency Push-to-Talk):** The system must support hotkey-driven Push-to-Talk microphone capture with Silero VAD silence short-circuiting.
- **FR-11 (Local CPU STT):** Speech decoding must execute locally via `faster-whisper` (`base.en` or `small.en`) pinned to CPU performance cores with sub-400ms latency.
- **FR-12 (Streaming Spoken Audio Synthesis):** Responses must be split into sentence/clause chunks via `SentenceSplitter` and streamed through Piper TTS or Windows SAPI to the default output device, both in CLI and GUI modes.
- **FR-13 (Unified Voice Pipeline):** Spoken voice input in the CLI and GUI must pass through the full `AgentOrchestrator` ReAct loop, allowing spoken commands to invoke tools with full security enforcement.

### Subsystem 4: Memory & Persistence
- **FR-14 (Hybrid Retrieval):** Memory queries must combine BM25 lexical keyword search (SQLite FTS5) with dense vector search (FastEmbed `BAAI/bge-small-en-v1.5`, 384 dimensions) using Reciprocal Rank Fusion ($k=60$).
- **FR-15 (Untrusted Memory Containment):** All retrieved memories and external search context must be wrapped in `<untrusted_context integrity="untrusted">` delimiters to prevent indirect prompt injection attacks.
- **FR-16 (Context Compaction):** When conversation context exceeds 75% of the model window, the `ContextCompactor` must prune early turns, generate dense vector embeddings, and archive them into the persistent SQLite database.
- **FR-17 (Multi-Session Persistence):** User conversation threads must persist in a dedicated `conversations` table in SQLite, allowing users to restore previous chat sessions across application reboots.

### Subsystem 5: Desktop GUI & System Integration
- **FR-18 (Responsive PySide6 Desktop UI):** The GUI must provide a sleek, dark-themed interface, asynchronous chat streaming via QThread worker signals, and smooth auto-scrolling.
- **FR-19 (Multi-line Input):** The user chat input field must support multi-line text input (`QPlainTextEdit`), where `Enter` sends the message and `Shift+Enter` (or `Ctrl+Enter`) creates a new line.
- **FR-20 (Active User Session System Tray):** Minimizing or closing the GUI must park the process in the Windows System Tray with <80MB RAM idle and 0.0% CPU usage.
- **FR-21 (Native Toast Notifications):** S.H.A.M.U. must emit native Windows 11 Action Center toast notifications for background task alerts and reminders.
- **FR-22 (Runtime Model & Key Configuration):** The user must be able to view and switch active models and configure API keys (encrypted via Windows DPAPI) directly through a GUI Settings Drawer without editing configuration files manually.

---

## 5. Non-Functional Requirements (NFR)

| Metric | Target | Rationale |
| :--- | :--- | :--- |
| **NFR-01: Idle Memory Footprint** | `< 80 MB RAM` | System tray background resident must not drain host memory on 16GB laptops. |
| **NFR-02: Local Model VRAM Footprint** | `< 5.5 GB VRAM` | Must fit comfortably within consumer 6GB VRAM GPUs (e.g. RTX 3060) alongside OS compositor. |
| **NFR-03: STT Latency** | `< 400 ms` | Faster-Whisper CPU decoding must deliver immediate transcription upon PTT release. |
| **NFR-04: Streaming TTS TTFT** | `< 350 ms` | Time-to-First-Audio for synthesized speech clause must ensure conversation flows naturally. |
| **NFR-05: Subprocess Ceiling** | `512 MB / 15s` | Win32 Job Objects must kill misbehaving, looping, or malicious child scripts. |
| **NFR-06: Database Concurrency** | SQLite WAL Mode | Write-Ahead Logging ensures zero database locking between background indexing and UI queries. |
| **NFR-07: Secret Protection** | Windows DPAPI | API keys must be encrypted with machine/user DPAPI keys, never stored in plain text. |
| **NFR-08: Crash Isolation** | Zero GUI Freeze | All model inference, network calls, and tool runs must occur on asynchronous worker threads. |
| **NFR-09: Codebase Health** | 100% Pass Rate | All existing 477 tests and all newly added regression tests must pass cleanly. |
| **NFR-10: Packaging Simplicity** | Single Setup EXE | PyInstaller bundle wrapped in an Inno Setup installer for standard Windows installation. |

---

## 6. Explicit Non-Goals (Out of Scope)

The following items are formally out of scope for S.H.A.M.U.:
1. **Linux / macOS Support:** No cross-platform abstractions that dilute native Windows 11 integration (Win32 Job Objects, DPAPI, Action Center).
2. **Session 0 Background Services:** No Windows Service daemon running isolated from the user's active desktop session.
3. **Enterprise Multi-Tenancy:** No web login, multi-user accounts, database clusters, or cloud-hosted SaaS models.
4. **Autonomous Code Modification Swarms:** S.H.A.M.U. will not autonomously rewrite its own source code or mutate host system files without explicit user approval.
5. **Complex Multi-Agent DAG Planners:** No speculative multi-agent architectures that introduce token waste and unpredictable autonomous drift on local 8B models.
