# S.H.A.M.U. — Executive Decisions & Strategic Product Reconciliation

**Document ID:** `01_EXECUTIVE_DECISIONS`  
**Classification:** Strategic Engineering Architecture & Product Governance  
**Author:** Swarm F Lead Architecture Coordinator  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Analysis & Specification  

---

## 1. Executive Summary: Resolving the S.H.A.M.U. Paradox

Across Swarm A, B, C, D, and E, the S.H.A.M.U. project presented a bewildering paradox:
- **On one hand:** S.H.A.M.U. possesses an exceptionally robust, hardened security kernel verified by **477 passing tests** with 0 failures. It features Win32 Job Object CPU/memory containment, NTFS canonicalization with junction bypass prevention, an HMAC-SHA256 tamper-evident append-only audit ledger, and a clean local/cloud LLM gateway with automated failover and token synchronization.
- **On the other hand:** The project owner felt the product was fundamentally incomplete (estimated at "<50%"), and Swarm E scored overall completeness at an alarming **34.38%**, accompanied by an **Integration Completeness score of 0.0%**.

Swarm F was commissioned to reconcile this contradiction, cut through sensationalist labeling, eliminate mathematical distortion, and establish an authoritative, evidence-backed engineering source of truth.

### The Core Finding
S.H.A.M.U. is **neither a broken ruin nor a feature-complete product**. 
1. **The Core Engine is Built:** S.H.A.M.U. possesses a production-grade, hardened agentic kernel. 16 of its 32 planned capabilities are fully implemented at the component level, with another 2 partially built.
2. **The 0.0% Integration Score Was a Methodological Fallacy:** Swarm E evaluated an "Integration Gap Matrix" consisting exclusively of 10 missing/broken interfaces, evaluated only those failures, scored each 0.0, and concluded integration was 0.0%. In doing so, it erased **16 fully functional, cross-subsystem integrations** verified by 477 tests (GUI-to-agent signal slots, orchestrator-to-firewall enforcement, local-to-cloud failover, VAD-STT-TTS pipelines, SQLite WAL FTS5 retrieval). The true integration completeness across all 26 key system boundaries is **~61.5%**.
3. **The User Friction is Concentrated in a Handful of Surface Disconnections:** The user experiences the product as "incomplete" because 4 high-visibility "last-mile" wires were left unconnected:
   - The GUI has no spoken TTS audio output (it receives chunks and splits sentences, but never calls audio playback).
   - The CLI voice loop operates through a separate bypass pipeline (`VoicePipeline`) rather than `AgentOrchestrator`, preventing voice commands from executing tools.
   - The interactive approval manager is not wired to `memory_store`, leaving `search_local_history` disabled.
   - Conversation sessions are ephemeral in memory and do not persist across app restarts.
4. **Scope Creep Must Be Pruned:** Previous proposals (and Swarm E roadmap items) introduced enterprise microservices, Session 0 Windows background services, multi-agent DAG execution engines, and academic invariants (Gravitas). These directly violate S.H.A.M.U.'s core identity: **a lightweight, privacy-first, single-user Windows 11 desktop assistant run by a solo engineer on consumer hardware (6GB VRAM)**.

---

## 2. Definitive Scope Tiers

To eliminate confusion between core product requirements and speculative research proposals, Swarm F establishes the following canonical 4-tier scope framework:

```
┌────────────────────────────────────────────────────────────────────────┐
│ TIER 1: MANDATORY CORE ENGINE (P0 — Immediate Plumbing)                │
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

## 3. The 4 Critical Owner Decisions (Requiring Explicit Approval)

Before any code modification or implementation phase begins, the project owner (**Sudhan D**) must decide on the following 4 strategic forks:

### Decision Gate 1: Background Operation & System Residency Model
- **Option A (Recommended — Active User Session System Tray):** `SHAMU.exe` runs in the logged-in user desktop session. Closing the window minimizes it to the Windows notification tray (Taskbar icon). In-process `asyncio` background tasks handle scheduled reminders and system monitoring. Notifications use native Windows 11 Action Center toasts. Resource footprint: <80MB RAM, 0.0% CPU when idle. Audio input/output (WASAPI) and UI automation work natively without privilege barriers.
- **Option B (Pure On-Demand Run-and-Exit):** S.H.A.M.U. runs strictly when the user launches it via CLI or GUI shortcut and terminates completely on window close. No background intelligence, no scheduled proactive reminders, zero background memory footprint.
- **Option C (Dedicated Windows Service — REJECTED):** Running as a Windows Service (`services.msc`). Swarm F firmly **rejects** Option C. Windows Session 0 isolation blocks physical microphone/speaker access, prevents COM UI Automation, blocks interactive desktop approval modals, and causes audio driver initialization failures.
- **Decision Required:** **Approve Option A (Active User Session System Tray) or Option B (Pure On-Demand).**

### Decision Gate 2: Autonomous Execution Model
- **Option A (Recommended — Bounded ReAct Tool-Calling Loop):** Retain the existing, proven single-orchestrator ReAct loop with a hard limit of 5 iterative hops (`max_turns=5`), explicit pre-tool approval modals for Tier 2/3 actions, and fail-safe human override. This matches the current tested codebase.
- **Option B (Complex Multi-Agent Task DAG Engine):** Build an autonomous planner that decomposes prompts into topological execution graphs, spawns sub-agents, and performs multi-step autonomous workflows (as proposed in the speculative Gravitas specification). *Warning:* Highly unpredictable, complex token overhead, and poses high hallucination risk on local 8B models.
- **Decision Required:** **Confirm Option A (Bounded ReAct Loop) as the canonical release target.**

### Decision Gate 3: Prompt Injection Containment Architecture
- **Option A (Recommended — In-Process Delimiters & Security Boundaries):** Maintain the existing architecture where external web search and retrieved memories are enclosed in cryptographically isolated untrusted XML delimiters (`<untrusted_context source="...">`), coupled with the deterministic `ExecutionFirewall`, `WindowsPathGuard`, and `WindowsProcessGuard`.
- **Option B (Dual-LLM Physical Process Quarantine):** Implement a separate physical sandbox process running a dedicated "Filter LLM" that sanitizes all external untrusted text before passing it to the primary reasoning LLM. *Tradeoff:* Doubts feasibility on consumer hardware with 6GB VRAM (cannot load two models simultaneously without thrashing).
- **Decision Required:** **Confirm Option A (Delimiter Isolation + Deterministic Firewall) for single-GPU desktop release.**

### Decision Gate 4: Desktop Automation Privilege & Scope
- **Option A (Recommended — Guarded Local Automation):** Desktop automation is strictly scoped to reading active window titles, keyboard shortcuts, launching approved binaries via Job Objects, and scoped filesystem operations within user-whitelisted directories.
- **Option B (Full Unrestricted Desktop Autonomy):** Arbitrary mouse clicking, full-screen optical character recognition (OCR), unrestricted arbitrary keystroke injection, and arbitrary process management across all desktop software.
- **Decision Required:** **Approve Option A (Guarded Local Automation) to preserve system integrity and user trust.**

---

## 4. Reconciled Contradictions Table

| Contradiction Issue | Swarm E Assessment | Swarm F Reconciled Truth | Code Evidence |
| :--- | :--- | :--- | :--- |
| **Implemented Capability Count** | Report 02 says **15**, Report 10 says **16**. | Exactly **16 Implemented, 2 Partial, 14 Missing** out of 32 capabilities. Report 10 counted `ContextCompactor` as implemented; Report 02 counted it as partial because archival lacks dense embeddings. | `shamu/memory/compactor.py:42-88` |
| **Integration Completeness** | **0.0%** (Scorecard claimed zero integration). | **61.5%** (16 verified working interfaces out of 26 total). Swarm E evaluated only a 10-item gap list, inducing complete negative selection bias. | Tests in `tests/test_firewall.py`, `tests/test_gateway.py`, etc. (477 passing) |
| **CLI Voice Mode Status** | Labeled as a severe **"Security Bypass"**. | **Architectural Integration Omission**, not a security vulnerability. AST confirms `stream_chat(tools=None)` is called; LLM has zero tool access and cannot execute commands. | `shamu/cli.py:188-190`, `shamu/speech/pipeline.py:198` |
| **Background Intelligence Architecture** | Recommended dedicated Windows Service or Linux-style daemon. | **Windows System Tray App in Active User Session**. Session 0 Windows Services cannot access WASAPI audio, microphone, or UI Automation. | Windows Vista/11 Session 0 Architecture Rules |
| **Search Local History Tool** | Labeled as completely non-existent. | Fully implemented in `BuiltinTools.search_local_history()`, but blocked at runtime because `memory_store` is not passed to `ExecutionFirewall` in `app.py`. | `shamu/tools/builtin.py:112`, `shamu/gui/app.py:108` |
| **Test Baseline vs Product Completeness** | 477 tests treated as proof of production readiness or dismissed as irrelevant. | 477 tests prove that the **implemented kernel is bulletproof**, but do not test missing end-to-end user workflows (TTS audio output, voice tool execution). | Pytest Suite Results |

---

## 5. Architectural Non-Goals (Explicitly Out of Scope)

To maintain focus and prevent engineering derailment, the following items are formally designated as **NON-GOALS**:
1. **Linux / macOS Cross-Platform Porting:** S.H.A.M.U. is an unapologetic, native Windows 11 desktop assistant. Deep integrations with Win32 Job Objects, DPAPI, NTFS Alternate Data Streams, and Windows Action Center toasts must not be compromised for generic cross-platform abstraction layers.
2. **Multi-Tenant Server Deployments:** S.H.A.M.U. is not a multi-tenant cloud service. It does not require user authentication tables, JWTs, role-based access control (RBAC), or distributed Docker containers.
3. **Session 0 Windows Background Services:** No background services that run isolated from the user's desktop session.
4. **Heavyweight Distributed Microservices:** No Kubernetes, Redis, or Celery. All coordination occurs in-process via Python 3.12 `asyncio` and Qt signals.
5. **Direct Arbitrary Shell Execution Without Job Object Quotas:** Under no circumstances will the assistant execute unrestricted command strings outside the containment firewall.

---

## 6. Document Roadmap

The remaining 11 deliverables in `docs/research/12_PRODUCT_SPECIFICATION_BLUEPRINT/` establish the full specification:
- **`02_CANONICAL_PRODUCT_REQUIREMENTS.md`**: User journeys, personas, functional and non-functional specifications.
- **`03_RECONCILED_CAPABILITY_INVENTORY.md`**: Granular 32-capability audit across Component, Integration, and Workflow dimensions.
- **`04_TARGET_ARCHITECTURE_BLUEPRINT.md`**: Target system architecture, subsystem boundaries, data contracts, and Mermaid diagrams.
- **`05_INTEGRATION_AND_WORKFLOW_MATRIX.md`**: Comprehensive 26-interface matrix mapping exact inputs, outputs, and gap remediations.
- **`06_PRODUCT_COMPLETENESS_MEASUREMENT.md`**: Defensible scoring model deconstructing Swarm E's mathematical anomalies.
- **`07_DEPENDENCY_DRIVEN_ROADMAP.md`**: 4-milestone engineering roadmap with hard dependencies and estimated complexity.
- **`08_ARCHITECTURAL_DECISIONS_AND_TRADEOFFS.md`**: Formal Architecture Decision Records (ADRs) for critical design choices.
- **`09_RISKS_AND_OPEN_QUESTIONS.md`**: Complete risk register covering hardware, security, and developer capacity.
- **`10_DEFINITION_OF_DONE.md`**: Acceptance criteria, automated test gates, and manual release checklists.
- **`11_EVIDENCE_AND_TRACEABILITY.md`**: Bi-directional traceability mapping requirements to code, tests, and findings.
- **`12_FINAL_SWARM_F_REPORT.md`**: Formal executive closure and handover.
