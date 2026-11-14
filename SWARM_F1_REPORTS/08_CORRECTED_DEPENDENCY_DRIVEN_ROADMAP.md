# S.H.A.M.U. — Corrected Dependency-Driven Implementation Roadmap

**Document ID:** `08_CORRECTED_DEPENDENCY_DRIVEN_ROADMAP`  
**Classification:** Authoritative Implementation Roadmap & Engineering Schedule  
**Author:** Specialist F1-G (Roadmap, Dependency Analysis & Hardware Feasibility)  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Architectural Correction & Execution Blueprint  
**Date:** 2026-11-14  

---

## 1. Executive Summary & Audit of Previous Roadmaps

### 1.1 The Critical Flaws of Previous Proposals
Previous roadmaps suffered from two distinct failure modes:
1. **Academic Over-Engineering (Swarm E / Gravitas):** Attempted to introduce enterprise distributed architectures, Session 0 Windows background services, and multi-agent topological Directed Acyclic Graph (DAG) task planners before basic voice input could trigger a tool or save conversation turns.
2. **Presumption of Background Residency & Inverted Dependencies (Swarm F Report 07):**
   - **Violation of Owner Intent:** Swarm F Report 07 placed "In-Tray Proactivity & Background Tasks" as a mandatory core milestone (Milestone 3), configuring auto-start and system-tray residency by default. This directly contradicted the project owner's mandate: **S.H.A.M.U. must operate on-demand when the user actively uses the laptop, must not run continuous background daemons by default, and must strictly initiate voice via explicit push-to-talk/listen buttons**.
   - **Architectural Coupling:** Swarm F coupled "Automatic Structured Fact Extraction" to system tray idle residency, failing to recognize that memory extraction is an on-demand post-turn or compaction capability.
   - **Premature Packaging:** Inno Setup packaging was scheduled in Milestone 2 alongside data schema changes, prior to stabilizing core user settings, error boundaries, or hardware governors.
   - **Omission of Test Safety Baseline:** Ignored destructive test behaviors (such as test cases terminating host OS processes) and lacked audio hardware crash resilience in the initial plumbing phase.

### 1.2 The Corrected Roadmap Philosophy
The Corrected Dependency-Driven Roadmap is governed by five foundational rules:
1. **Zero-Inversion Dependency Ordering:** No component is built or integrated until its underlying storage, contract, and execution prerequisites are stable and verified by automated tests.
2. **Core vs. Extension Decoupling:** The Core Engine is strictly an **On-Demand Desktop Application** (run when launched, clean exit on window close, 0 MB RAM, 0% CPU lingering). System tray residency, autostart, background cron scheduling, and proactive notifications are relegated to strictly **opt-in Optional Extensions**.
3. **Consumer Hardware Feasibility:** All components are budgeted against an entry/mid-tier Windows 11 laptop with an NVIDIA RTX 3060 (6GB VRAM) and 16GB system RAM. Single-model GPU residency is enforced; Whisper STT and FastEmbed are pinned to CPU.
4. **Prioritize Broken Existing Subsystems:** Fix the 5 critical surface disconnections and audio resilience before adding any net-new capabilities.
5. **Rigorous Quality & Rollback Gates:** Every milestone contains explicit entry criteria, verifiable acceptance criteria, automated verification commands, and documented rollback strategies.

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        CORE APPLICATION PIPELINE (M0 -> M4)                            │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 0: Baseline Hardening & Test Harness Safety (P0 Prerequisites)              │
│ Focus: Eliminate destructive test fixtures, establish safe mocks, verify 477 tests.   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 1: Core Plumbing & Surface Reconnection (P0 Immediate Remediation)          │
│ Focus: Connect 5 broken wires: GUI TTS, CLI voice orchestrator, embeddings, RRF, store │
│ Yield: Functional two-way spoken & tool-enabled assistant in both GUI and CLI.         │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 2: Multi-Session Persistence & Memory Management (P1 Core Usability)         │
│ Focus: SQLite multi-session schema, conversation switching, on-demand fact extraction. │
│ Yield: Persistent chat sessions and interactive SQLite memory inspection/browser.      │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 3: Desktop UX, Model Discovery & Hardware Tuning (P1 Polish)                 │
│ Focus: Settings drawer (Ollama URL, DPAPI keys), header model selector, clean exit.    │
│ Yield: Full in-app configurability, live Ollama discovery, zero lingering processes.  │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 4: Packaging, Distribution & Production Hardening (P1 Release Gate)         │
│ Focus: PyInstaller build hardening, Inno Setup installer, uninstaller, AV hash signup. │
│ Yield: Standalone, installable Windows 11 desktop assistant (v0.2.0-beta).            │
└────────────────────────────────────────────────────────────────────────────────────────┘
                                            │
                                            ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        OPTIONAL EXTENSIONS (USER OPT-IN ONLY)                          │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 5 (EXTENSION A): System Tray & Convenience Resident (P2 Scope — Opt-In)      │
│ Focus: Minimize to tray on close, global hotkey (Ctrl+Shift+Space), idle power park.   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 6 (EXTENSION B): Scheduled Reminders & Win11 Action Center (P2 Scope — Opt-In│
│ Focus: In-process cron scheduler, native WinRT notifications, user reminders.          │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 7 (EXTENSION C): Local Document Knowledge Base (RAG) (P3 Scope — Advanced)   │
│ Focus: Local PDF/text chunking, FastEmbed vector indexing, agent document retrieval.   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 8 (RESEARCH D): Guarded UI Automation & Multi-Agent DAGs (P4 Scope — Research│
│ Focus: Scoped accessibility tree automation, experimental topological planner.         │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Core Milestone Specifications

### 2.1 Milestone 0: Baseline Hardening & Test Harness Safety (P0 Prerequisites)

#### Objective
Eliminate destructive test fixtures that threaten host system stability (e.g. tests attempting to terminate `explorer.exe` or kill real OS processes), isolate all test execution to ephemeral sandboxes, and verify that all 477 legitimate baseline tests pass cleanly without environment side effects.

#### Dependencies
- Baseline Git branch `remediation/swarm-c` (commit `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`).
- Python 3.12 virtual environment (`.venv`) with all locked dependencies installed.

#### Deliverables
1. **Safe Process Test Fixtures (`tests/conftest.py`, `tests/test_firewall.py`):** Replace any live system process termination checks with disposable mock child processes spawned under controlled Win32 Job Objects.
2. **Process Guard Memory Limit Alignment:** Reconcile `src/shamu/security/process_guard.py:411` (`JobMemoryLimit = 2GB`) with architecture documentation and test assertions.
3. **Reproducible Baseline Verification Script (`scripts/verify_baseline.py`):** Standalone script running the test suite, verifying test counts (exact 477 tests across 43 test modules), and generating an execution integrity log.

#### Acceptance Criteria
- Exactly 477 tests collected and passed with 0 failures: `.venv\Scripts\pytest tests/ -v`.
- Zero termination calls made against host OS processes (`explorer.exe`, `svchost.exe`, `csrss.exe`, etc.).
- Test execution completes in $<30\text{ seconds}$ on standard developer laptop.
- Working tree remains strictly clean after test execution (no orphaned temp files outside `tempfile.TemporaryDirectory`).

#### Verification
```powershell
.venv\Scripts\pytest tests/ -v --durations=10
python scripts/verify_baseline.py
```

#### Risks & Rollback Strategy
- **Risk:** Loosening test assertions or over-mocking could hide real Win32 API bugs.
- **Rollback Strategy:** Revert test fixture modifications via `git checkout tests/` and isolate child process tests using dedicated `subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])` targets.

---

### 2.2 Milestone 1: Core Plumbing & Surface Reconnection (P0 Immediate Remediation)

#### Objective
Eliminate the 5 critical surface disconnections identified in previous audits without introducing new architectural layers. Connect existing, fully built, and tested components to deliver immediate end-to-end functionality for both text and voice across GUI and CLI, while hardening audio hardware error resilience.

#### Dependencies
- Milestone 0 completed and verified (477 passing tests).

#### Deliverables
1. **GUI Spoken TTS Playback Integration (`src/shamu/gui/app.py:159-222`):**
   - Connect `SentenceSplitter` to `AgentWorker._process_chat()`.
   - Feed completed sentence clauses into `voice_pipeline.speak()` or `audio_output.play_chunk()` when speech output is toggled on.
2. **Unified CLI Voice Orchestration (`src/shamu/cli.py:188-195`):**
   - Route transcribed audio text directly into `AgentOrchestrator.run_turn()` instead of calling `gateway.stream_chat(tools=None)`.
   - Ensure voice queries possess identical tool execution authority, PathGuard protection, and firewall gating as typed queries.
3. **Dense Embedding Generation During Compaction (`src/shamu/memory/compactor.py:146-155`):**
   - Pass `EmbeddingEngine` to `ContextCompactor`.
   - Asynchronously generate 384-dimensional dense vectors using FastEmbed ONNX on CPU prior to creating `MemoryRecord`.
   - Populate the SQLite `embeddings` table.
4. **Wire HybridRetriever into CLI REPL (`src/shamu/cli.py:350-395`):**
   - Instantiate `HybridRetriever` in CLI startup.
   - Invoke `retrieve(prompt)` before turn execution and inject untrusted context XML block into orchestrator prompt.
5. **Inject `memory_store` into `ExecutionFirewall` (`src/shamu/gui/app.py:255`, `src/shamu/cli.py:352`):**
   - Pass `memory_store=self.memory_store` during firewall initialization, unblocking `BuiltinTools.search_local_history`.
6. **Audio Stream Reconnection & Crash Resilience (`src/shamu/speech/audio_capture.py`, `tts.py`):**
   - Wrap PortAudio streams with automatic retry on `AUDCLNT_E_DEVICE_INVALIDATED`.
   - Fall back to Windows SAPI text-to-speech if Piper ONNX fails or crashes.
7. **GUI Multi-line Input Field (`src/shamu/gui/window.py`):**
   - Replace single-line `QLineEdit` with `QPlainTextEdit` supporting `Shift+Enter` for newlines and `Enter` / `Ctrl+Enter` to send.

#### Acceptance Criteria
- Holding Push-to-Talk in GUI, speaking a question, produces spoken audio output from speakers while text renders.
- Speaking *"What is my CPU usage?"* in `shamu-cli /voice` invokes the `system_info` tool through the firewall and speaks the result.
- Dialogue compaction stores $>0$ rows in SQLite `embeddings` table (`SELECT count(*) FROM embeddings` $>0$).
- CLI REPL successfully recalls stored facts via hybrid retrieval.
- Querying local history in GUI/CLI executes `search_local_history` without throwing `NoneType` attribute errors.
- Disconnecting headphones mid-speech does not crash the application; it logs a warning and falls back to default speakers or SAPI.
- All 477 baseline tests pass + 8 new targeted integration tests pass (`tests/test_milestone1_plumbing.py`).

#### Verification
```powershell
.venv\Scripts\pytest tests/test_milestone1_plumbing.py -v
python -m shamu.cli /voice --test-run
```

#### Risks & Rollback Strategy
- **Risk:** FastEmbed vector generation on CPU introduces latency during turn compaction.
- **Mitigation:** Run embedding generation in background `asyncio` task or thread pool worker (`asyncio.to_thread`).
- **Rollback Strategy:** Revert `compactor.py` and fall back to pure BM25 FTS5 retrieval while debugging ONNX runtime integration.

---

### 2.3 Milestone 2: Multi-Session Persistence & Memory Management (P1 Core Usability)

#### Objective
Transform S.H.A.M.U. from an ephemeral single-session session into a persistent desktop assistant with multi-conversation history, structured fact extraction, and full user inspection/deletion of stored memory, all operating strictly within an on-demand lifecycle.

#### Dependencies
- Milestone 1 completed and verified.

#### Deliverables
1. **Multi-Session SQLite WAL Schema (`src/shamu/memory/sqlite_store.py`):**
   - Add `conversations` table: `id (TEXT PRIMARY KEY), title (TEXT), created_at (REAL), updated_at (REAL), metadata (TEXT)`.
   - Add `messages` table: `id (TEXT PRIMARY KEY), conversation_id (TEXT), role (TEXT), content (TEXT), tool_calls (TEXT), timestamp (REAL)`.
   - Enable foreign keys and WAL pragma: `PRAGMA foreign_keys = ON; PRAGMA journal_mode = WAL;`.
2. **Conversation Management in GUI (`src/shamu/gui/conversation_sidebar.py`, `window.py`):**
   - Collapsible left sidebar listing past conversations grouped by date (Today, Yesterday, Last 7 Days, Older).
   - "New Chat" button, conversation renaming, conversation deletion (cascading purge of messages).
   - Session search bar filtering conversation titles.
3. **On-Demand Fact Extraction & User Profile Synthesis (`src/shamu/memory/extractor.py`):**
   - Extract stable user facts (e.g. project preferences, tool configurations) during conversation compaction or post-turn analysis.
   - Decoupled completely from system tray or background daemons: runs in-process during active user sessions.
4. **Interactive Memory Browser UI (`src/shamu/gui/memory_browser.py`):**
   - Dedicated dialog/tab allowing users to browse all indexed facts, view similarity scores, search via keyword, manually edit, or delete obsolete facts.
   - Compliance with privacy-first principle: user has total sovereignty over local stored memory.
5. **Multi-Session CLI Commands (`src/shamu/cli.py`):**
   - Support `/sessions`, `/new`, `/switch <id>`, `/delete <id>`, `/export <id>`.

#### Acceptance Criteria
- Conversation history persists across 10 complete application restart cycles.
- Switching between 5 active conversations in GUI restores complete message history and context window without UI lag ($<100\text{ms}$).
- Deleting a conversation removes all associated messages and vector references from SQLite.
- Fact extraction accurately captures explicit facts (*"I am working on S.H.A.M.U."*) into the `user_profile` table.
- Memory Browser displays stored facts and permits one-click deletion of any record.
- SQLite concurrent access tested under 50 simultaneous read/write cycles without `database is locked` errors.

#### Verification
```powershell
.venv\Scripts\pytest tests/test_session_persistence.py tests/test_memory_browser.py -v
```

#### Risks & Rollback Strategy
- **Risk:** SQLite database migration corruption when updating existing `.shamu/memory.db`.
- **Mitigation:** Implement automated schema versioning (`PRAGMA user_version`) and create a `.bak` backup copy before executing any DDL `ALTER TABLE` operations.
- **Rollback Strategy:** Automatic restore from `.bak` file if migration fails.

---

### 2.4 Milestone 3: Desktop UX, Model Discovery & Hardware Tuning (P1 Polish)

#### Objective
Deliver a polished, native Windows 11 desktop application that provides seamless local model discovery, secure credential storage via Windows DPAPI, strict hardware governance, and a verified clean on-demand process lifecycle.

#### Dependencies
- Milestone 2 completed and verified.

#### Deliverables
1. **GUI Settings Drawer (`src/shamu/gui/settings_drawer.py`):**
   - Slide-out panel providing configuration controls:
     - Local Ollama Base URL input with an active "Test Connection" button.
     - OpenRouter / Cloud API Key input, immediately encrypted via Windows DPAPI and stored in `credentials.json`.
     - Audio Input (Microphone) and Output (Speaker) device dropdowns dynamically populated via PortAudio.
     - Execution Firewall Policy mode toggle (Strict / Balanced / Permissive).
2. **Header Model Selector Dropdown (`src/shamu/gui/window.py`):**
   - Top-bar `QComboBox` that asynchronously queries `GET http://localhost:11434/api/tags` on startup.
   - Populates installed local models (e.g. `qwen2.5:7b`, `llama3.1:8b`, `deepseek-r1:8b`).
   - Dynamic model switching: selecting a model instantly updates `ModelGateway` configuration for subsequent turns.
3. **Hardware Governor & VRAM Protection (`src/shamu/config.py`, `gateway/ollama.py`):**
   - Detects available GPU VRAM on startup using `pynvml` or `ctypes` call to DXGI / NVML.
   - If available VRAM $<6\text{GB}$, issues a visual warning in the UI if an unquantized or $>8\text{B}$ parameter model is selected.
   - Hardens CPU pinning for Whisper STT (INT8) and FastEmbed (ONNX) to guarantee 100% of GPU VRAM is reserved for the LLM.
4. **Verified Clean Process Lifecycle (`src/shamu/gui/app.py`):**
   - Closing the main window (`closeEvent`) triggers an immediate, deterministic cleanup:
     - Gracefully terminates background worker threads (`AgentWorker.quit()`, `wait(2000)`).
     - Releases PortAudio audio input/output stream handles.
     - Closes SQLite database connections.
     - Explicitly terminates process via `sys.exit(0)`.
   - **Zero lingering background processes, 0 MB RAM, 0% CPU footprint upon exit.**

#### Acceptance Criteria
- Complete configuration changes can be performed entirely within the GUI without touching `config.json`.
- Cloud API keys cannot be read in plaintext from disk (verified DPAPI ciphertext in `credentials.json`).
- Switching models in the header dropdown takes effect immediately on the next prompt.
- Hardware governor alerts user if attempting to load models exceeding the 6GB VRAM ceiling.
- Exiting the GUI leaves 0 active Python or SHAMU processes in Windows Task Manager: `Get-Process SHAMU, python | Where-Object {$_.Path -like "*S.H.A.M.U*"} == $null`.

#### Verification
```powershell
.venv\Scripts\pytest tests/test_gui_settings.py tests/test_lifecycle_cleanup.py -v
```

#### Risks & Rollback Strategy
- **Risk:** Local Ollama service is unreachable or not running, hanging the GUI startup.
- **Mitigation:** Query Ollama with a strict 1.5-second timeout and display a non-blocking "Ollama Offline" indicator with retry button.
- **Rollback Strategy:** Fall back to cached model list in `config.json` if connection fails.

---

### 2.5 Milestone 4: Packaging, Distribution & Production Hardening (P1 Release Gate)

#### Objective
Package S.H.A.M.U. into a hardened, standalone Windows 11 executable and installer that installs cleanly, adheres strictly to default on-demand execution, and establishes automated release engineering checks.

#### Dependencies
- Milestone 3 completed and verified.

#### Deliverables
1. **Hardened PyInstaller Specification (`shamu.spec`):**
   - Bundle all required Win32 DLLs (`av.libs`, PortAudio, ONNX runtime, PySide6 plugins).
   - Exclude unnecessary testing dependencies, cache files, and private workspace paths.
   - Configure metadata, application icon, and version resource strings.
2. **Inno Setup Windows Installer Script (`installer/shamu_setup.iss`):**
   - Author professional Windows installer packaging `dist/SHAMU/`.
   - Create Start Menu shortcut and optional Desktop shortcut.
   - Register clean uninstaller in Windows "Installed apps" (`Add/Remove Programs`).
   - Store user database and logs in `%LOCALAPPDATA%\SHAMU` or user-chosen directory.
   - **Strictly DO NOT configure Windows startup registry run keys by default.**
3. **Automated End-to-End Release Validation Harness (`scripts/build_and_validate.ps1`):**
   - Clean build, run full 477+ test suite against bundled binary, perform smoke test on clean directory.
4. **Antivirus False-Positive Mitigation Dossier:**
   - Document SHA-256 binary hash generation.
   - Provide automated script to submit release hashes to Microsoft Security Intelligence (WDSI) portal.

#### Acceptance Criteria
- PyInstaller compiles `dist/SHAMU/SHAMU.exe` without missing symbol warnings.
- Inno Setup compiles `SHAMU_Setup_v0.2.0.exe` without errors.
- Clean installation on a secondary Windows 11 machine succeeds and launches GUI in $<3\text{ seconds}$.
- Application installs to `%LOCALAPPDATA%\Programs\SHAMU` without requiring Administrator privileges.
- Uninstaller completely removes all application binaries and shortcuts.
- Uninstaller prompts user: *"Do you wish to keep your conversation database and memory files?"*, preserving or deleting per choice.

#### Verification
```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_and_validate.ps1
```

#### Risks & Rollback Strategy
- **Risk:** Windows Defender SmartScreen blocks initial installation of unsigned binary.
- **Mitigation:** Document code-signing certificate setup (Azure Trusted Signing) and provide clear SmartScreen bypass instructions for developer testing.
- **Rollback Strategy:** Distribute as portable `.zip` archive alongside `.exe` installer.

---

## 3. Optional Extensions (Strictly User Opt-In)

The following capabilities are classified as **Optional Extensions**. They MUST NOT be included in default on-demand builds or enabled without explicit user authorization in settings.

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                              OPTIONAL EXTENSIONS MATRIX                                │
├──────────────────────────┬───────────┬───────────────┬─────────────────────────────────┤
│ Extension Module         │ Tier      │ Default State │ User Activation Mechanism       │
├──────────────────────────┼───────────┼───────────────┼─────────────────────────────────┤
│ System Tray Convenience  │ Ext A     │ DISABLED      │ Settings -> "Minimize to Tray"  │
│ Windows Autostart        │ Ext A     │ DISABLED      │ Settings -> "Launch on Startup" │
│ Scheduled Background Rem.│ Ext B     │ DISABLED      │ Settings -> "Enable Reminders"  │
│ Local Document RAG       │ Ext C     │ DISABLED      │ Settings -> "Index Folder"      │
│ Guarded UI Automation    │ Ext D     │ DISABLED      │ Settings -> "Enable Exper. UIA" │
└──────────────────────────┴───────────┴───────────────┴─────────────────────────────────┘
```

### 3.1 Milestone 5 (Extension A): System Tray & Convenience Resident (P2 Scope — Opt-In)
- **Objective:** Allow users who prefer instant availability to configure S.H.A.M.U. to minimize to the Windows notification tray instead of exiting.
- **Prerequisites:** Milestone 4 completed.
- **Deliverables:**
  - Checkbox in Settings: *"Minimize to system tray on window close"* (Default: UNCHECKED).
  - Checkbox in Settings: *"Launch minimized on Windows startup"* (Default: UNCHECKED).
  - System Tray icon (`QSystemTrayIcon`) with context menu: Open, Mute Microphone, Settings, Clean Exit.
  - Global hotkey listener (`Ctrl+Shift+Space`) that operates only when tray mode is active.
  - Idle resource parking: when minimized to tray, release audio capture streams, park thread pools, maintaining $<80\text{MB}$ RAM and strictly $0.0\%$ CPU.
- **Acceptance Criteria:** Exiting with setting unchecked terminates process immediately; with setting checked, icon docks in tray; pressing hotkey restores window in $<150\text{ms}$; idle CPU strictly $0.0\%$.

### 3.2 Milestone 6 (Extension B): Scheduled Reminders & Win11 Action Center (P2 Scope — Opt-In)
- **Objective:** Provide lightweight local reminder capabilities when the application is resident.
- **Prerequisites:** Milestone 5 (Tray Resident) enabled.
- **Deliverables:**
  - Lightweight in-process `asyncio` task scheduler for user reminders.
  - Windows Runtime (`winrt`) native Action Center toast integration with actionable buttons.
- **Acceptance Criteria:** Reminders trigger native Windows 11 toast alerts with sound; clicking alert restores chat context.

### 3.3 Milestone 7 (Extension C): Local Document Knowledge Base (RAG) (P3 Scope — Advanced)
- **Objective:** Enable semantic search across local PDF, Markdown, and text documents.
- **Prerequisites:** Milestone 2 (Memory Architecture) completed.
- **Deliverables:** Document chunking parser, background FastEmbed indexing on CPU, agent tool `search_documents`.
- **Acceptance Criteria:** Indexes 100 pages of text in $<30\text{s}$ on CPU; retrieves relevant snippets via hybrid BM25 + dense search; enforces PathGuard directory restrictions.

### 3.4 Milestone 8 (Research D): Guarded UI Automation & Multi-Agent DAGs (P4 Scope — Speculative)
- **Objective:** Research accessibility-tree desktop automation and experimental multi-agent task planning.
- **Prerequisites:** Milestone 4 completed.
- **Deliverables:** Isolated research branch; prototypes evaluated strictly under Tier 3 double-confirmation modals.
- **Acceptance Criteria:** Prototypes remain strictly quarantined in research branches; zero impact on main production codebase.

---

## 4. Comprehensive Master Milestone Roadmap Table

| Milestone | Objective | Dependencies | Deliverables | Acceptance Criteria | Verification | Risks |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **M0: Baseline Hardening** | Isolate test harness, eliminate OS process termination, verify 477 tests | Baseline Git commit `b33ddb` | Safe test fixtures, reconciled Job limits, baseline script | 477/477 tests pass cleanly, 0 touches to live host processes | `pytest tests/ -v` | Loosening test assertions; rollback to isolated mock processes |
| **M1: Core Plumbing** | Reconnect 5 surface disconnections, audio stream resilience, multi-line input | Milestone 0 | GUI TTS playback, CLI voice orchestrator, dense embeddings, CLI RRF, firewall store, SAPI fallback | Spoken GUI audio, voice tool calling, `embeddings` rows $>0$, history search works, 485 tests pass | `pytest tests/test_milestone1_plumbing.py -v` | CPU latency on embeddings; audio device disconnects |
| **M2: Multi-Session Persistence** | Persistent SQLite multi-conversation storage, on-demand fact extraction, memory browser | Milestone 1 | SQLite WAL schema, GUI sidebar switcher, fact extractor, Memory Browser UI | Sessions persist across 10 restarts, fact deletion works, zero DB lockups | `pytest tests/test_session_persistence.py tests/test_memory_browser.py -v` | SQLite migration errors; mitigate via auto-backup `.bak` |
| **M3: Desktop UX & Discovery** | Polished settings, dynamic Ollama model discovery, clean on-demand lifecycle | Milestone 2 | Settings drawer, header model selector, DPAPI keys, clean `closeEvent` exit | GUI configurability, live model tags, 0 lingering processes on exit | `pytest tests/test_gui_settings.py tests/test_lifecycle_cleanup.py -v` | Ollama offline timeout; handle with 1.5s non-blocking poll |
| **M4: Packaging & Distribution** | Standalone PyInstaller build, Inno Setup installer, default on-demand config | Milestone 3 | `shamu.spec`, `installer/shamu_setup.iss`, automated release script | Installs cleanly on clean Win11 VM, clean uninstallation, no autostart | `powershell scripts/build_and_validate.ps1` | SmartScreen AV false positives; submit hashes to WDSI |
| **M5 (Ext A): Tray Resident** | Optional system tray minimization, global hotkey (Ctrl+Shift+Space) | Milestone 4 | Settings opt-in toggle, `QSystemTrayIcon`, hotkey hook, low-power park | Default is OFF; when enabled, hides to tray with $<80\text{MB}$ RAM, 0% CPU | `pytest tests/test_tray_opt_in.py -v` | Battery drain if polling; enforce event-driven sleep |
| **M6 (Ext B): Scheduled Reminders**| In-process cron scheduler, Win11 Action Center toasts | Milestone 5 | Asyncio task scheduler, WinRT toast manager, reminder UI | Native toasts render with sound, clicking toast restores chat | `pytest tests/test_scheduler.py -v` | Missed alerts if app closed; clearly notify user |
| **M7 (Ext C): Local Document RAG** | Ingest and semantically search local text/PDF documents | Milestone 2 | Text chunker, FastEmbed indexer, `search_documents` tool | 100 pages indexed in $<30\text{s}$ on CPU, hybrid search returns hits | `pytest tests/test_rag.py -v` | High RAM on large files; stream chunks incrementally |
| **M8 (Research D): Advanced Autonomy**| Scoped UI automation, experimental multi-agent DAG planner | Milestone 4 | Isolated research branch, accessibility prototypes | Zero regression on main branch; gated behind Tier 3 modals | Isolated test suite | Hallucination on 8B models; keep in experimental branch |

---

## 5. Hardware Feasibility & Budget Constraints

To prevent memory crashes, token degradation, and CPU starvation, all development must adhere strictly to the following hardware allocation matrix:

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│              TARGET HARDWARE BUDGET (NVIDIA RTX 3060 6GB / 16GB SYSTEM RAM)            │
├───────────────────────┬────────────┬──────────────────┬────────────────────────────────┤
│ Subsystem             │ Compute    │ Memory Budget    │ Engineering Enforcement       │
├───────────────────────┼────────────┼──────────────────┼────────────────────────────────┤
│ Local LLM (7B/8B Q4)  │ GPU (CUDA) │ 4.8 – 5.5GB VRAM │ Single model residency only!   │
│ Whisper STT (Base/Sm) │ CPU Cores  │ 150 – 250MB RAM  │ faster-whisper INT8 (0 VRAM)   │
│ FastEmbed Embeddings  │ CPU Cores  │ 100 – 140MB RAM  │ ONNX Runtime CPU (0 VRAM)      │
│ Piper TTS / SAPI      │ CPU Cores  │ 50 – 80MB RAM    │ ONNX CPU / SAPI COM (0 VRAM)   │
│ S.H.A.M.U. Qt / Core  │ CPU Cores  │ 120 – 180MB RAM  │ PySide6 + SQLite WAL           │
├───────────────────────┼────────────┼──────────────────┼────────────────────────────────┤
│ TOTAL SYSTEM LOAD     │ GPU + CPU  │ ~5.2GB VRAM      │ Leaves 800MB VRAM for Win11 DWM│
│                       │            │ ~650MB Sys RAM   │ Leaves 15GB RAM for OS & Apps  │
└───────────────────────┴────────────┴──────────────────┴────────────────────────────────┘
```

### Critical Hardware Rules
1. **Never Allocate GPU VRAM to Auxiliary Models:** Whisper STT and FastEmbed MUST run on CPU. Allocating CUDA to Whisper or embeddings causes Ollama to offload LLM layers to system RAM, dropping generation speed from 40 tokens/s to 3 tokens/s.
2. **Reject Dual-LLM Quarantine Architectures:** Running a secondary "Quarantine LLM" simultaneously with the primary reasoning LLM exceeds 6GB VRAM, resulting in fatal Out-Of-Memory exceptions or extreme context thrashing.
3. **Respect Windows Desktop Window Manager (DWM):** Windows 11 DWM reserves between 400MB and 900MB of GPU VRAM for desktop composition. Any local model configuration demanding $>5.2\text{GB}$ VRAM will spill into shared system memory.

---

## 6. Implementation Schedule & Resource Estimates

| Milestone Stage | Scope Focus | Complexity | Estimated Effort | Target Velocity |
| :--- | :--- | :--- | :--- | :--- |
| **Milestone 0** | Test Safety & Baseline Hardening | Low | 1–2 Days | Immediate P0 |
| **Milestone 1** | 5 Surface Plumbing Reconnections & Audio Resilience | Medium | 3–5 Days | Sprint 1 |
| **Milestone 2** | Multi-Session Persistence & Memory Management | Medium | 1–2 Weeks | Sprint 2 |
| **Milestone 3** | Desktop UX, Model Discovery & Clean Lifecycle | Medium | 1–2 Weeks | Sprint 3 |
| **Milestone 4** | Packaging, Distribution & Production Hardening | Medium-High | 1 Week | Sprint 4 (Release Candidate) |
| **Milestones 5–6**| Optional Extensions A & B (Tray & Reminders) | Medium | 2 Weeks | Post-v0.2.0 Release |
| **Milestone 7** | Optional Extension C (Local Document RAG) | High | 2–3 Weeks | Feature Release |
| **Milestone 8** | Research D (UI Automation & Multi-Agent DAGs) | High (Research) | Ongoing | Experimental Branch |
