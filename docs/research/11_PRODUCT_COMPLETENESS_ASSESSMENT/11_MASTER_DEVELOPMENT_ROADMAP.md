# S.H.A.M.U. — Master Development Roadmap

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/11_MASTER_DEVELOPMENT_ROADMAP.md`  
**Author:** Chief Engineering Coordinator, Swarm E  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Actionable Blueprint  

---

## 1. Roadmap Phasing Strategy

To advance S.H.A.M.U. from its current ~34% product completeness to a complete, dependable personal AI assistant, work must proceed across 4 dependency-ordered milestones:

```
+-------------------------------------------------------------------------+
| MILESTONE 1: PLUMBING & CROSS-SUBSYSTEM INTEGRATION (Target: 55%)       |
| Fix wiring: spoken GUI TTS, CLI memory retrieval, memory tool wiring,   |
| multi-line input, and embedding generation on compactor archival.       |
+-------------------------------------------------------------------------+
                                    │
                                    ▼
+-------------------------------------------------------------------------+
| MILESTONE 2: DIALOGUE PERSISTENCE & USER CONTROL (Target: 70%)          |
| Conversation session persistence across restarts, desktop settings,    |
| model selector dropdown, and interactive memory management browser.    |
+-------------------------------------------------------------------------+
                                    │
                                    ▼
+-------------------------------------------------------------------------+
| MILESTONE 3: BACKGROUND INTELLIGENCE & NOTIFICATIONS (Target: 85%)      |
| Background daemon loop, cron scheduler, Windows toast notifications,   |
| and autonomous task execution contracts.                                |
+-------------------------------------------------------------------------+
                                    │
                                    ▼
+-------------------------------------------------------------------------+
| MILESTONE 4: ADVANCED AUTONOMY & MULTIMODAL PERCEPTION (Target: 100%)   |
| DAG-based task planning, independent state verification, screenshot/    |
| vision tool, and document ingestion (RAG).                              |
+-------------------------------------------------------------------------+
```

---

## 2. Granular Task Breakdown

### Milestone 1: Plumbing & Cross-Subsystem Integration (P0 — Immediate)

1. **Task 1.1: Wire Spoken Assistant TTS Output in Desktop GUI**
   - *Objective*: Allow the assistant to speak responses aloud via TTS in GUI voice turns.
   - *Files*: `src/shamu/app.py`, `src/shamu/ui/window.py`
   - *Complexity*: LOW | *Priority*: P0
   - *Acceptance Criteria*: When user interacts via microphone, assistant response streams text to UI and routes synthesized audio through `VoicePipeline.speak()`.

2. **Task 1.2: Unify CLI Voice Mode Through `AgentOrchestrator`**
   - *Objective*: Eliminate voice mode security bypass in CLI.
   - *Files*: `src/shamu/cli.py`
   - *Complexity*: MEDIUM | *Priority*: P0
   - *Acceptance Criteria*: Spoken prompts in CLI execute through `AgentOrchestrator.run_turn()`, preserving tool execution, memory retrieval, and audit logging.

3. **Task 1.3: Wire `memory_store` to `ExecutionFirewall`**
   - *Objective*: Fix runtime crash of `search_local_history` tool.
   - *Files*: `src/shamu/app.py`, `src/shamu/cli.py`
   - *Complexity*: LOW | *Priority*: P0
   - *Acceptance Criteria*: Calling `search_local_history` executes without `ToolExecutionError` and returns relevant memory records.

4. **Task 1.4: Wire `HybridRetriever` to Terminal CLI**
   - *Objective*: Establish memory retrieval parity between GUI and CLI.
   - *Files*: `src/shamu/cli.py`
   - *Complexity*: LOW | *Priority*: P0
   - *Acceptance Criteria*: CLI interactive turns retrieve top-3 facts and inject them into system context.

5. **Task 1.5: Generate Embeddings on Context Compactor Archival**
   - *Objective*: Ensure dense vectors populate the database so vector search functions.
   - *Files*: `src/shamu/memory/context_compactor.py`
   - *Complexity*: MEDIUM | *Priority*: P0
   - *Acceptance Criteria*: Archived turns are stored with valid dense float arrays; `embeddings` table contains vectors.

6. **Task 1.6: Upgrade Desktop GUI to Multi-Line Input**
   - *Objective*: Enable typing multi-line prompts and pasting indented code blocks.
   - *Files*: `src/shamu/ui/window.py`
   - *Complexity*: LOW | *Priority*: P1
   - *Acceptance Criteria*: Replaces `QLineEdit` with `QPlainTextEdit` supporting Shift+Enter for newlines and Enter to send.

---

### Milestone 2: Dialogue Persistence & Desktop Chrome (P1 — Near-Term)

1. **Task 2.1: SQLite Conversation Session Persistence**
   - *Objective*: Save, list, and resume multi-turn conversations across application restarts.
   - *Files*: `src/shamu/memory/sqlite_store.py`, `src/shamu/app.py`, `src/shamu/cli.py`
   - *Complexity*: MEDIUM | *Priority*: P1
   - *Acceptance Criteria*: Dialogue history persists across reboots; user can browse and switch conversation threads.

2. **Task 2.2: Desktop GUI Settings Drawer & Model Switcher**
   - *Objective*: Allow users to configure models, API keys, and speech parameters directly from the UI.
   - *Files*: `src/shamu/ui/window.py`, `src/shamu/ui/settings.py` (New)
   - *Complexity*: MEDIUM | *Priority*: P1
   - *Acceptance Criteria*: Settings drawer allows selecting Ollama models, cloud models, entering OpenRouter keys into DPAPI, and choosing audio devices.

3. **Task 2.3: Interactive Memory Management Browser**
   - *Objective*: Allow users to view, search, edit, and delete stored memories.
   - *Files*: `src/shamu/ui/memory_view.py` (New), `src/shamu/cli.py`
   - *Complexity*: MEDIUM | *Priority*: P1
   - *Acceptance Criteria*: GUI dialog and CLI `/memory` command list stored memories with search and deletion actions.

---

### Milestone 3: Background Intelligence & Proactive Autonomy (P2 — Mid-Term)

1. **Task 3.1: Background Task Execution Daemon & Scheduler**
   - *Objective*: Enable S.H.A.M.U. to run scheduled and background tasks independently of user turns.
   - *Files*: `src/shamu/daemon/scheduler.py` (New)
   - *Complexity*: HIGH | *Priority*: P2
   - *Acceptance Criteria*: Supports cron-style expressions and delayed tasks executing unattended in the background.

2. **Task 3.2: Native Windows Toast Notifications**
   - *Objective*: Proactively alert the user when background operations complete or system thresholds trigger.
   - *Files*: `src/shamu/ui/tray.py`, `src/shamu/ui/notifications.py` (New)
   - *Complexity*: MEDIUM | *Priority*: P2
   - *Acceptance Criteria*: Assistant triggers actionable Windows 11 toast notifications with click-to-open callbacks.

3. **Task 3.3: GitHub Actions CI/CD Pipeline**
   - *Objective*: Continuous integration testing and release automation.
   - *Files*: `.github/workflows/ci.yml` (New)
   - *Complexity*: LOW | *Priority*: P1
   - *Acceptance Criteria*: Automated test runner on Windows matrix validating all 477+ tests and building PyInstaller executables on commit.

---

### Milestone 4: Advanced Autonomy & Multimodal Perception (P3 — Vision Realization)

1. **Task 4.1: DAG-Based Task Planner & Decomposer**
   - *Objective*: Plan multi-step tasks into structured execution graphs before acting.
   - *Files*: `src/shamu/agent/planner.py` (New)
   - *Complexity*: HIGH | *Priority*: P3
   - *Acceptance Criteria*: Assistant decomposes complex requests into dependent subtasks with progress tracking.

2. **Task 4.2: Independent State Verification Layer**
   - *Objective*: Programmatically assert real OS and filesystem state changes after tool executions.
   - *Files*: `src/shamu/agent/verifier.py` (New)
   - *Complexity*: HIGH | *Priority*: P3
   - *Acceptance Criteria*: Rejects hallucinated tool success if actual system state does not match expected postconditions.

3. **Task 4.3: Screen Capture & Multimodal Vision Ingestion**
   - *Objective*: Enable the assistant to observe and analyze active desktop screens and images.
   - *Files*: `src/shamu/tools/vision.py` (New), `src/shamu/types.py`
   - *Complexity*: HIGH | *Priority*: P3
   - *Acceptance Criteria*: Assistant can capture active window screenshots and query vision-capable VLM models.
