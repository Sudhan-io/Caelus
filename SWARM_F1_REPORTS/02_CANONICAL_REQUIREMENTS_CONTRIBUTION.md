# S.H.A.M.U. — Canonical Requirements Specification (Contribution to 02)

**Document ID:** `02_CANONICAL_REQUIREMENTS_CONTRIBUTION`  
**Classification:** Requirements Specification Module (For integration into `02_CANONICAL_REQUIREMENTS_AND_CAPABILITY_INVENTORY.md`)  
**Author:** Specialist F1-A — Product Requirements & Scope Verification  
**Collaborator:** Specialist F1-B — Capability Inventory & Implementation Evidence  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Date:** 2026-11-14  

---

## 1. Product Identity, Core Vision & Preserved Owner Mandate

### 1.1 The Identity of S.H.A.M.U.
**S.H.A.M.U.** (**S**ecure **H**euristic **A**utonomous **M**achine **U**tility) is a **local-first, privacy-respecting, security-hardened personal AI desktop assistant engineered natively for Microsoft Windows 11**.

S.H.A.M.U. is designed from the ground up for a **single user on consumer-grade laptop hardware** (specifically optimized for a local 6GB VRAM GPU such as the NVIDIA RTX 3050/3060 and hybrid multi-core CPUs like the Intel Core i5-12450HX).

### 1.2 Preserved Owner Mandate (Mandatory Area D)
To eliminate recurring speculative drift and unnecessary background bloat, the canonical product baseline strictly enforces the owner's core operating principles:
1. **On-Demand Execution:** S.H.A.M.U. does **NOT** run continuously in the background by default. It operates when the user actively uses their laptop.
2. **Push-to-Talk Voice Only:** Voice interaction is initiated **strictly on-demand** via an explicit UI Listen button (`ptt_btn`) or user-triggered Push-to-Talk hotkey.
3. **No Wake-Word Daemons:** There is **NO always-listening wake-word background daemon** (no continuous acoustic listening stream).
4. **No Permanent Background Daemons:** S.H.A.M.U. leaves **0 persistent background daemons, 0 MB RAM, and 0% CPU** when closed by the user. System-tray background residency is supported purely as an **opt-in user configuration**.

---

## 2. Target User Personas & Canonical User Journeys

### 2.1 Primary Persona: Alex (Privacy-Conscious Power User / Software Engineer)
- **Host Hardware:** Windows 11 Pro laptop, Intel Core i5/i7 (hybrid P/E cores), 16GB RAM, NVIDIA RTX 3050/3060 (6GB VRAM), NVMe SSD.
- **Needs:** Fast, local-first code analysis, file summarization, guarded command execution, and conversational memory without sending proprietary code or private personal data to third-party cloud services.
- **Expectations:** Instant desktop launch, clear UI controls, transparent approval dialogs before any write/execution action, zero unprompted background battery drain.

### 2.2 Canonical User Journeys

#### Journey 1: Focused On-Demand Desktop Interaction (Text & Voice)
1. User launches S.H.A.M.U. via desktop shortcut, Start Menu, or terminal command `shamu`.
2. PySide6 dark-mode chat window appears smoothly in <1.5s.
3. User either types a multi-line query (e.g. code snippet or system question) and presses `Enter`, or clicks the 🎤 Listen button (or holds Push-to-Talk hotkey) and speaks.
4. If voice is used: audio capture streams 16kHz PCM; Silero VAD detects speech end; Faster-Whisper decodes utterance in <350ms on CPU P-cores.
5. `AgentOrchestrator` executes bounded ReAct loop; streaming tokens display in real-time in the UI; synthesized audio clauses stream simultaneously through Piper TTS.
6. User finishes task and closes window (`Alt+F4` or "X"); application executes clean teardown, flushes SQLite checkpoints, and terminates process (0 MB RAM).

#### Journey 2: Guarded Destructive System Operation with Cryptographic Approval
1. User asks: *"Kill all hung python test processes consuming high CPU."*
2. ReAct orchestrator parses intent, identifies PID, and calls `kill_process(pid=4920)`.
3. `ExecutionFirewall` classifies process termination as a **Tier 3 (Destructive) Action**.
4. Execution halts; an interactive Windows Approval Modal appears, displaying the target process name, PID, user token, and a 60-second expiration countdown.
5. User clicks **Approve**; the action executes inside a Win32 Job Object; the result is appended to the HMAC-SHA256 audit log; the GUI confirms termination.

#### Journey 3: Optional Resident Mode with Instant Hotkey Summon (User Opt-In)
1. User enables `"Minimize to system tray on close"` in GUI Settings Drawer.
2. When the user clicks the window "X", S.H.A.M.U. hides its window to the Windows notification tray (<80MB RAM idle).
3. Audio capture device is completely closed; microphone is not listening.
4. User presses `Ctrl+Shift+Space`; window instantly unhides (<100ms) with active focus ready for input.
5. Right-clicking tray icon offers "Show SHAMU", "Push to Talk", and "Quit SHAMU" (clean shutdown).

---

## 3. Product Scope Stratification (4-Tier Framework)

```
┌────────────────────────────────────────────────────────────────────────┐
│ TIER 1: MANDATORY CORE ENGINE (P0 — Immediate Plumbing Fixes)          │
│ • GUI Spoken TTS Audio Playback (app.py -> Piper/SAPI)                 │
│ • Unified CLI Voice Orchestration (cli.py -> AgentOrchestrator)        │
│ • Inject memory_store into ExecutionFirewall (enable search_history)   │
│ • Dense Embedding Generation during Compaction (FastEmbed background)  │
│ • Multi-line Chat Input Field (QPlainTextEdit / Enter to send)         │
├────────────────────────────────────────────────────────────────────────┤
│ TIER 2: DESKTOP COMPLETENESS (P1 — Usability & State Persistence)      │
│ • Multi-Session Dialogue Persistence in SQLite (conversations table)   │
│ • Native Windows Settings Drawer (Model URL, DPAPI keys, thresholds)   │
│ • Header Model Selector Dropdown with live Ollama discovery            │
│ • Interactive SQLite Memory Browser (inspect, search, forget facts)    │
│ • Standalone Windows Packaging (PyInstaller + Inno Setup installer)    │
├────────────────────────────────────────────────────────────────────────┤
│ TIER 3: DESKTOP AUTOMATION & OPTIONAL RESIDENCY (P2 — User-Driven)     │
│ • Optional System Tray Minimization Toggle (residency.minimize_to_tray)│
│ • Guarded Win32 UI Automation (inspect active window, window focus)    │
│ • Windows Task Scheduler Bridge (for user-scheduled on-demand reminders│
│ • Local Document Knowledge Base Ingestion (PDF, TXT, DOCX)             │
│ • Automatic Structured Fact Extraction during compaction               │
├────────────────────────────────────────────────────────────────────────┤
│ TIER 4: SPECULATIVE ROADMAP (Explicit Non-Goals / Out of Scope)         │
│ • Always-Running Windows Services (Session 0) — REJECTED               │
│ • Ambient Always-Listening Wake-Word Daemons — REJECTED                │
│ • Continuous Unsupervised System Monitoring Daemons — REJECTED         │
│ • Complex Multi-Agent Task DAG Engines (Gravitas) — DEFERRED           │
│ • Dedicated Physical Dual-LLM Process Quarantine — DEFERRED            │
│ • Cross-Device Cloud Synchronization — DEFERRED                        │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Reconciled Functional Requirements (FR) Specification

### Subsystem 1: Core Orchestration & Hybrid Gateway
- **FR-01 (Bounded Single-Agent ReAct Loop):** The assistant must run a single-orchestrator iterative ReAct loop bounded by a maximum of 5 turns (`max_turns=5`) to prevent runaway API spend or infinite loops.
- **FR-02 (Local-First Model Gateway):** The assistant must attempt generation against local Ollama first (`http://localhost:11434`), streaming SSE tokens in real-time.
- **FR-03 (Automated Cloud Failover):** If Ollama is unreachable, times out, or returns a 5xx error, the gateway must fall back to the configured cloud provider (OpenRouter) with synchronized token context and zero user intervention.
- **FR-04 (Token Sync on Failover):** In a turn where failover occurs, the gateway must call `reset_turn()` on the active turn stream to ensure partial token chunks from the failed provider are discarded before cloud streaming begins.

### Subsystem 2: Security & Execution Containment
- **FR-05 (Path Traversal & Symlink Prevention):** All filesystem operations must resolve through `WindowsPathGuard`. File paths must be canonicalized via `GetFinalPathNameByHandleW` to eliminate symlink and NTFS junction bypasses.
- **FR-06 (Restricted Read/Write Sandboxes):** Filesystem tools must only read and write within explicitly authorized directories (`allowed_paths`). Access to `%WINDIR%`, `%APPDATA%\Microsoft\Credentials`, and sensitive user files must be rejected deterministically.
- **FR-07 (Win32 Job Object Enforcement):** All subprocess executions (PowerShell, CMD, binaries) must be spawned inside Win32 Job Objects enforcing a 512MB memory limit, 15-second timeout, and automated termination of all child/grandchild processes.
- **FR-08 (Interactive Approval Lifecycle):** Tier 2 (write/modify) and Tier 3 (destructive/execute) tool actions must require interactive user approval. Approval tokens must be 32-byte cryptographic hex strings with a 60-second expiration.
- **FR-09 (Tamper-Evident Audit Ledger):** Every tool invocation, parameter payload, security authorization check, and execution result must be logged to an append-only SQLite table with an HMAC-SHA256 signature chained to the previous record hash.

### Subsystem 3: Speech & Audio Interface
- **FR-10 (On-Demand Push-to-Talk Speech Capture):** The system must support audio capture initiated **strictly on-demand** via an explicit UI Listen button (`ptt_btn`) or a user-initiated Push-to-Talk hotkey with Silero VAD silence short-circuiting. The system shall **NOT** implement or run any continuous, always-listening wake-word background daemon.
- **FR-11 (Local CPU STT):** Speech decoding must execute locally via `faster-whisper` (`base.en` or `small.en`) pinned to CPU performance cores with sub-400ms latency.
- **FR-12 (Streaming Spoken Audio Synthesis):** Responses must be split into sentence/clause chunks via `SentenceSplitter` and streamed through Piper TTS or Windows SAPI to the default output device, both in CLI and GUI modes.
- **FR-13 (Unified Voice Pipeline):** Spoken voice input in the CLI and GUI must pass through the full `AgentOrchestrator` ReAct loop, allowing spoken commands to invoke tools with full security enforcement.

### Subsystem 4: Memory & Persistence
- **FR-14 (Hybrid Retrieval):** Memory queries must combine BM25 lexical keyword search (SQLite FTS5) with dense vector search (FastEmbed `BAAI/bge-small-en-v1.5`, 384 dimensions) using Reciprocal Rank Fusion ($k=60$).
- **FR-15 (Untrusted Memory Containment):** All retrieved memories and external search context must be wrapped in `<untrusted_context integrity="untrusted">` delimiters to prevent indirect prompt injection attacks.
- **FR-16 (Context Compaction & Vector Archival):** When conversation context exceeds 75% of the model window, the `ContextCompactor` must prune early turns, generate dense vector embeddings, and archive them into the persistent SQLite database.
- **FR-17 (Multi-Session Persistence):** User conversation threads must persist in a dedicated `conversations` table in SQLite, allowing users to restore previous chat sessions across application reboots.

### Subsystem 5: Desktop GUI & System Integration
- **FR-18 (Responsive PySide6 Desktop UI):** The GUI must provide a sleek, dark-themed interface, asynchronous chat streaming via QThread worker signals, and smooth auto-scrolling.
- **FR-19 (Multi-line Input):** The user chat input field must support multi-line text input (`QPlainTextEdit`), where `Enter` sends the message and `Shift+Enter` (or `Ctrl+Enter`) creates a new line.
- **FR-20 (On-Demand Desktop Lifecycle with Optional System Tray Minimization):** By default, closing the GUI terminates the application cleanly (0 MB RAM, 0% CPU). System tray minimization on close is supported strictly as a user-configurable setting (`residency.minimize_to_tray_on_close: false` by default).
- **FR-21 (Foreground Task & Action Center Toast Notifications):** S.H.A.M.U. shall emit native Windows 11 Action Center toasts for: (a) completion of long-running user-initiated tasks while the GUI is unfocused/minimized, (b) security authorization requests requiring immediate user attention, and (c) user-configured alarms scheduled via Windows Task Scheduler.
- **FR-22 (Runtime Model & Key Configuration):** The user must be able to view and switch active models and configure API keys (encrypted via Windows DPAPI) directly through a GUI Settings Drawer without editing configuration files manually.

---

## 5. Reconciled Non-Functional Requirements (NFR) Specification

| NFR ID | Metric / Requirement | Canonical Target | Verification Method |
| :--- | :--- | :--- | :--- |
| **NFR-01** | **Closed & Idle Memory Footprint** | `0 MB Closed` / `< 90 MB Idle Open` | Process terminated on exit. In-tray idle measured via `psutil`. |
| **NFR-02** | **Local Model VRAM Footprint** | `< 5.5 GB VRAM` | Fits within 6GB VRAM on RTX 3050/3060 laptops alongside DWM. |
| **NFR-03** | **Speech-to-Text Latency** | `< 400 ms` | Faster-Whisper CPU decoding for 3s utterance on Intel P-cores. |
| **NFR-04** | **Streaming Spoken Audio TTFA** | `< 350 ms` | Time-to-First-Audio for synthesized speech clause via Piper. |
| **NFR-05** | **Subprocess Sandbox Ceiling** | `512 MB / 15s` | Win32 Job Object memory ceiling and CPU timeout. |
| **NFR-06** | **Database Concurrency & Safety** | SQLite WAL Mode + `busy_timeout` | Write-Ahead Logging with 5000ms timeout prevents locks. |
| **NFR-07** | **Host Secret Protection** | Windows DPAPI | API keys encrypted with machine/user DPAPI via `keyring`. |
| **NFR-08** | **UI Thread Isolation** | Zero UI Freezes | All LLM streaming, network, and tool execution on QThread. |
| **NFR-09** | **Test Suite Integrity Gate** | 100% Pass Rate (477+ tests) | All automated unit and integration tests passing with 0 errors. |
| **NFR-10** | **Packaging & Distribution** | Standalone Windows Executable | PyInstaller bundle with Inno Setup installer. |
| **NFR-11** | **Zero Background Residency Mandate** | 0 Threads / 0 Handles Closed | Clean OS process termination with no lingering daemons. |
| **NFR-12** | **Microphone Hardware Isolation** | Zero Microphone Leakage | Audio hardware endpoint opened strictly during PTT capture. |

---

## 6. Architectural Non-Goals (Explicitly Out of Scope)

The following items are formally designated as **NON-GOALS**:
1. **Always-Running Windows Services (Session 0):** Rejected due to Session 0 isolation breaking audio and UI.
2. **Ambient Always-Listening Wake-Word Daemons:** Rejected to protect user privacy, battery, and owner requirements.
3. **Continuous Unsupervised System Polling Daemons:** Rejected in favor of on-demand execution.
4. **Linux / macOS Support:** Native Windows 11 only (Win32 Job Objects, DPAPI, Action Center).
5. **Multi-Tenant Server Deployments:** Single-user local desktop application only.
6. **Complex Multi-Agent Task DAG Engines (Gravitas):** Speculative token waste on local 8B models; bounded ReAct loop is canonical.
7. **Dedicated Physical Dual-LLM Process Quarantine:** Exceeds 6GB VRAM budget; delimiter containment is canonical.
