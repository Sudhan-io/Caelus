# S.H.A.M.U. — Dependency-Driven Implementation Roadmap

**Document ID:** `07_DEPENDENCY_DRIVEN_ROADMAP`  
**Classification:** Engineering Implementation Roadmap & Execution Plan  
**Author:** Swarm F Lead Architecture Coordinator  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Engineering Specification  

---

## 1. Roadmap Architecture & Execution Philosophy

Previous roadmap proposals suffered from severe dependency inversion: they attempted to design multi-agent planning DAGs and background service daemons before connecting basic audio playback or wiring existing memory components.

The Swarm F roadmap is strictly **dependency-driven, sequential, and risk-ordered**. No milestone begins until its predecessor has passed automated test verification.

```
┌────────────────────────────────────────────────────────────────────────┐
│ MILESTONE 1: PLUMBING & INTERFACE RECONNECTION (Immediate P0)          │
│ Focus: Connect existing built components. Zero new architecture.       │
│ Yield: Spoken GUI speech, unified voice orchestrator, working vectors. │
├────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 2: SESSIONS, DESKTOP UX & PACKAGING (P1 Scope)               │
│ Focus: User persistence, interactive desktop controls, and installer.  │
│ Yield: Multi-session chat history, GUI settings drawer, Inno Setup EXE.│
├────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 3: IN-TRAY PROACTIVITY & BACKGROUND TASKS (P2 Scope)         │
│ Focus: Active session tray resident, Action Center toasts, cron tasks. │
│ Yield: Always-available tray assistant with proactive system alerts.   │
├────────────────────────────────────────────────────────────────────────┤
│ MILESTONE 4: ADVANCED AUTONOMY & RESEARCH (P3 / Tier 4 Scope)          │
│ Focus: Guarded UIA screen automation, document RAG, experimental DAGs. │
│ Yield: Full desktop power-user autonomy and deep file intelligence.    │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Milestone 1: Core Plumbing & Subsystem Reconnection (Immediate P0)

### 2.1 Strategic Objective
Eliminate the 5 critical surface disconnections identified in `03_RECONCILED_CAPABILITY_INVENTORY.md`. Reconnect existing, fully built, and tested components to deliver immediate end-to-end functionality without introducing new external dependencies.

### 2.2 Task Breakdown

#### Task 1.1: GUI Spoken Audio Streaming Integration
- **Files Affected:** `src/shamu/gui/app.py:159-222`, `src/shamu/speech/pipeline.py`
- **Work:** Integrate `SentenceSplitter` into `AgentWorker._process_chat()`. As LLM token chunks arrive, split them into grammatical sentence clauses. Feed synthesized audio clauses into `voice_pipeline.speak()` or `audio_output.play_chunk()` when speech is toggled on.
- **Verification:** Start GUI (`python -m shamu.gui`), hold Push-to-Talk, speak a query, confirm audio plays smoothly from speakers while text renders.

#### Task 1.2: Unify CLI Voice Mode Through AgentOrchestrator
- **Files Affected:** `src/shamu/cli.py:188-195`, `src/shamu/speech/pipeline.py:174-228`
- **Work:** Refactor `cli.py` `/voice` mode so that transcribed text is routed directly into `AgentOrchestrator.run_turn()` instead of calling `gateway.stream_chat(tools=None)`. This ensures voice queries possess identical tool-calling and firewall capabilities as text queries.
- **Verification:** Run `shamu-cli /voice`, speak *"What is my CPU usage?"*, verify `system_info` tool executes and response is spoken.

#### Task 1.3: Generate Dense Embeddings During Context Compaction
- **Files Affected:** `src/shamu/memory/compactor.py:146-155`, `src/shamu/memory/sqlite_store.py:208`
- **Work:** Pass `EmbeddingEngine` to `ContextCompactor`. When conversation turns are compacted, generate 384-dimensional dense vectors asynchronously before creating `MemoryRecord`.
- **Verification:** Compact a multi-turn conversation; query SQLite database directly via `sqlite3 memory.db "SELECT count(*) FROM embeddings;"`; confirm row count $> 0$.

#### Task 1.4: Wire HybridRetriever into CLI REPL
- **Files Affected:** `src/shamu/cli.py:350-395`
- **Work:** Instantiate `HybridRetriever` in `cli.py`. Before invoking `orchestrator.run_turn()`, call `retriever.retrieve(prompt)` and prepend the resulting `<untrusted_context>` to the agent prompt.
- **Verification:** Store a distinct fact in memory; launch CLI REPL; query the fact; confirm correct retrieval in debug logs.

#### Task 1.5: Inject MemoryStore into ExecutionFirewall
- **Files Affected:** `src/shamu/gui/app.py:255`, `src/shamu/cli.py:352`
- **Work:** Pass `memory_store=self.memory_store` into `ExecutionFirewall.__init__()`.
- **Verification:** Run LLM query asking to search memory; confirm `BuiltinTools.search_local_history` executes without throwing a `NoneType` exception.

### 2.3 Milestone 1 Exit Criteria
- All 477 existing tests pass cleanly: `pytest tests/ -v`.
- 5 new targeted integration tests pass: `pytest tests/test_milestone1_plumbing.py -v`.
- Workflow Completeness jumps from **41.4% to 57.0%**.

---

## 3. Milestone 2: Sessions, Desktop UX & Packaging (P1 Scope)

### 3.1 Strategic Objective
Transform S.H.A.M.U. from a developer prototype into an intuitive, persistent, and packaged Windows 11 desktop application.

### 3.2 Task Breakdown

#### Task 2.1: Multi-Session Conversation Persistence in SQLite
- **Files Affected:** `src/shamu/memory/sqlite_store.py`, `src/shamu/gui/app.py`, `src/shamu/cli.py`
- **Work:** Add `conversations` (id, title, created_at, updated_at) and `messages` (id, conversation_id, role, content, timestamp) tables in SQLite WAL store. Add a conversation switcher sidebar in the GUI.
- **Verification:** Start chat; close GUI; restart GUI; confirm previous chat history renders in the conversation pane.

#### Task 2.2: GUI Settings Drawer & Model Discovery
- **Files Affected:** `src/shamu/gui/settings_drawer.py`, `src/shamu/gui/window.py`
- **Work:** Create a slide-out `QFrame` settings drawer. Add inputs for:
  - Local Ollama Base URL (with a "Test Connection" button).
  - OpenRouter API Key (encrypted immediately via Windows DPAPI).
  - Audio Input / Output device dropdown selectors.
  - Security Firewall Policy Mode (Strict / Balanced / Permissive).
- **Verification:** Update API key in GUI; verify encrypted payload in `credentials.json` via DPAPI test; verify model list updates dynamically.

#### Task 2.3: Header Model Selector Dropdown
- **Files Affected:** `src/shamu/gui/window.py:65-110`
- **Work:** Add a sleek `QComboBox` to the window header. On application launch, query `GET http://localhost:11434/api/tags` and populate installed local models (`qwen2.5:7b`, `llama3.1:8b`, etc.). Switching models updates `ModelGateway` config instantly.
- **Verification:** Switch model in header; send prompt; confirm request headers reflect selected model name.

#### Task 2.4: Interactive SQLite Memory Browser UI
- **Files Affected:** `src/shamu/gui/memory_browser.py`, `src/shamu/gui/window.py`
- **Work:** Add a "Memories" view in the GUI allowing users to inspect stored facts, view similarity scores, search via keyword, and delete obsolete memories.
- **Verification:** Add memory record; open Memory Browser; search for record; click "Delete"; confirm record removed from SQLite database.

#### Task 2.5: Inno Setup Windows Installer Script
- **Files Affected:** `installer/shamu_setup.iss`, `shamu.spec`
- **Work:** Author an Inno Setup script that takes PyInstaller output (`dist/SHAMU/`), creates Start Menu shortcuts, registers an uninstaller in Windows Add/Remove Programs, and sets up the tray autostart registry entry.
- **Verification:** Compile installer via `iscc installer/shamu_setup.iss`; install on clean Windows VM; verify application launches and uninstalls cleanly.

### 3.3 Milestone 2 Exit Criteria
- Session persistence verified across 10 application restart cycles.
- Settings drawer allows complete configuration without touching `config.json`.
- Windows installer executable (`SHAMU_Setup_v0.2.0.exe`) builds without errors.

---

## 4. Milestone 3: In-Tray Proactivity & Background Tasks (P2 Scope)

### 4.1 Strategic Objective
Enable S.H.A.M.U. to run quietly in the Windows notification tray, performing periodic maintenance and emitting proactive alerts via the native Windows 11 Action Center.

### 4.2 Task Breakdown

#### Task 4.1: Active User Session System Tray Resident
- **Files Affected:** `src/shamu/gui/tray.py`, `src/shamu/gui/app.py`
- **Work:** Configure `QSystemTrayIcon` behavior so closing the main window (`closeEvent`) hides the window to the tray rather than terminating the process. Add tray menu items: *"Open Assistant"*, *"Preferences"*, *"Mute Audio"*, *"Exit S.H.A.M.U."*. Ensure idle memory stays below 80MB RAM.
- **Verification:** Close window; verify icon remains in tray; check Task Manager RAM footprint; press `Ctrl+Shift+Space`; confirm instant window restoration.

#### Task 4.2: In-Process Asyncio Task Scheduler
- **Files Affected:** `src/shamu/scheduler/task_scheduler.py`, `src/shamu/scheduler/cron.py`
- **Work:** Implement a lightweight, in-process task scheduler integrated into the Qt/asyncio event loop. Supports cron-like schedules (e.g. `every(30).minutes`, `daily_at("09:00")`) for background tasks (memory compaction, local system health check, user reminders).
- **Verification:** Register a 1-minute test task; verify task executes exactly at interval without blocking UI.

#### Task 4.3: Native Windows 11 Action Center Toast Notifications
- **Files Affected:** `src/shamu/gui/notifications.py`, `src/shamu/gui/tray.py`
- **Work:** Integrate Windows Runtime (`winrt`) toast notification APIs. Allow background tasks to emit native Windows 11 Action Center banners with interactive action buttons (*"View"*, *"Dismiss"*).
- **Verification:** Trigger test toast; confirm toast appears in Windows 11 Action Center; click toast; confirm S.H.A.M.U. GUI opens to relevant thread.

#### Task 4.4: Automatic Structured Fact Extraction & Profile Synthesis
- **Files Affected:** `src/shamu/memory/extractor.py`, `src/shamu/agent/orchestrator.py`
- **Work:** During background idle periods, analyze recent conversation turns to extract stable user preferences, project paths, and facts (e.g. *"User prefers dark mode"*, *"Default project is S.H.A.M.U."*). Store extracted facts in a dedicated `user_profile` table.
- **Verification:** Mention a fact in chat; allow compactor/extractor to run; query profile; confirm fact is recorded.

### 4.3 Milestone 3 Exit Criteria
- Application parks in system tray with $<80\text{MB}$ RAM idle.
- Background scheduler triggers reminders on time.
- Windows 11 Action Center toasts render natively with sound.

---

## 5. Milestone 4: Advanced Autonomy & Research (Tier 4 Scope)

### 5.1 Strategic Objective
Explore advanced desktop interaction capabilities and research-grade agent architectures after the core consumer assistant is fully stabilized.

### 5.2 Task Breakdown
- **Task 4.1 (Guarded UI Automation):** Implement accessibility tree inspection via `uiautomation` / `pywinauto` to read active window titles and control desktop applications under Tier 3 approval modals.
- **Task 4.2 (Local Document Knowledge Base):** Build an ingestion pipeline for local PDFs, Markdown docs, and codebases using local chunking and FastEmbed vectors.
- **Task 4.3 (Experimental Gravitas Task DAGs):** Prototype an isolated multi-agent task planner in an experimental branch, benchmarking token usage and reliability against the baseline ReAct loop.

---

## 6. Comprehensive Roadmap Schedule & Complexity Matrix

| Milestone | Target Scope | Engineering Complexity | Est. Duration | Automated Verification Command |
| :--- | :--- | :--- | :--- | :--- |
| **M1: Core Plumbing** | 5 Critical Wiring Fixes (TTS, Voice Orchestrator, Embeddings, CLI RRF, Firewall Store) | Low (Plumbing existing code) | 3–5 Days | `pytest tests/ -v` |
| **M2: Sessions & UX** | SQLite Sessions, Settings Drawer, Model Selector, Inno Setup Installer | Medium (UI & Schema) | 1–2 Weeks | `pytest tests/test_gui_*.py tests/test_installer.py` |
| **M3: Tray Proactivity** | System Tray Resident, Asyncio Scheduler, Win11 Toasts, Fact Extraction | Medium-High (Windows WinRT) | 2–3 Weeks | `pytest tests/test_tray.py tests/test_scheduler.py` |
| **M4: Advanced Autonomy** | UI Automation, Document RAG Ingestion, Experimental DAGs | High (Research & Prototyping) | 4+ Weeks | `pytest tests/test_automation.py` |
