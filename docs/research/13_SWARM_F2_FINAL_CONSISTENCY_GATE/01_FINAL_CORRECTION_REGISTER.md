# S.H.A.M.U. — Swarm F.2 Final Correction Register

**Document ID:** `01_FINAL_CORRECTION_REGISTER`  
**Classification:** Authoritative Discrepancy Reconciliation & Architecture Lock  
**Author:** Swarm F.2 Independent Consistency Gate  
**Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Git Baseline Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Final Architecture Gate  
**Date:** 2026-11-14  

---

## 1. Executive Statement

Swarm F.2 is the final architectural consistency and reconciliation gate for S.H.A.M.U. Its sole mission is to eliminate all remaining ambiguities, resolve internal contradictions across previous audit reports (Swarms A through F.1), and lock down an unshakeable, evidence-backed baseline before any code implementation begins.

This register itemizes every resolved contradiction, citing exact source files, line numbers, test execution outputs, and architectural requirements.

---

## 2. Itemized Master Correction Register

### 2.1 Contradiction 1: Memory Architecture Contradiction (Compaction vs. Embeddings vs. Declarative Facts)
- **The Conflict:** 
  - Swarm F Report 03 (`03_RECONCILED_CAPABILITY_INVENTORY.md:43`) and F.1 Roadmap M1 (`08_CORRECTED_DEPENDENCY_DRIVEN_ROADMAP.md:88`) asserted: *"compactor does not compute embeddings during archival (`embedding=None`), leaving SQLite vector table empty; fix by passing `embedding_engine` to `ContextCompactor` in M1"*.
  - Conversely, Swarm F.1 Report 07 (`07_MEMORY_VOICE_AND_DESKTOP_ARCHITECTURE.md:45-115`) demonstrated that vectorizing every compacted conversation turn causes severe semantic space pollution, burns laptop CPU cycles, and preserves prompt injection payloads in long-term memory.
- **Empirical Codebase Reality:**
  - In `src/shamu/memory/context_compactor.py:70-73`, `ContextCompactor.__init__(self, store: Optional[MemoryStore], config: MemoryConfig)` accepts only `store` and `config`. It has no `embedding_engine` parameter.
  - In `src/shamu/memory/context_compactor.py:147-155`, pruned turns are created as `MemoryRecord(id=rec_id, content=f"[{p.role.value}] {content_text}", category="conversation_history", ...)` with `embedding=None`.
  - In `src/shamu/memory/sqlite_store.py:226-244`, `store_batch()` inserts records with `embedding=None` into the `memories` table and indexes them in `memories_fts` (FTS5 BM25). Only records with explicit float vectors are inserted into the `embeddings` table.
  - In `tests/test_memory_integration.py:97-101`, the regression test explicitly verifies that pruned messages are archived to SQLite for **lexical search** (`store.search_lexical("intermediate topic")`). Vector search is tested exclusively for curated declarative facts (`store.store(r, embedding=emb)`).
- **Authoritative F.2 Resolution:**
  - **Adopt a Single Three-Tier Memory Architecture:**
    1. **Working Conversation Context:** In-memory `ChatMessage` buffer within `AgentWorker` / `AgentOrchestrator`, bounded by token budget.
    2. **Searchable Conversation Archive:** Pruned turns transactionally archived to SQLite with `category="conversation_history"` and indexed in FTS5 BM25 (`memories_fts`), **without vector embeddings**.
    3. **Curated Long-Term Declarative Memory:** Explicit user facts stored via `store(record, embedding=emb)` in `memories` + `embeddings` tables, retrieved via `HybridRetriever` (Reciprocal Rank Fusion of FTS5 + cosine similarity).
  - **Roadmap M1 Scope Correction:** M1 does **NOT** modify `ContextCompactor` to compute embeddings for raw turns. Compactor correctly archives turns with `embedding=None` to FTS5. The true wiring fix in M1 is connecting `search_local_history` in `ExecutionFirewall` so the agent can query the store, and wiring the CLI/GUI to retrieve curated facts.

---

### 2.2 Contradiction 2: Workflow Completeness Scoring (26.7% vs. 83.3% vs. 100%)
- **The Conflict:** Swarm F.1 Report 04 reported a baseline workflow completeness of 26.7%, but in subsequent sections claimed both "83.3% operational" and "100% operational" after five wiring fixes without a reconciled mathematical framework.
- **Authoritative F.2 Mathematical Reconciliation:**
  - The framework evaluates **6 primary user workflows**:
    - `WF-01`: Desktop GUI Text Chat with Tools (Baseline: 60% — text/tools work, but `search_local_history` crashes and sessions wipe on exit).
    - `WF-02`: Terminal CLI Chat with Failover (Baseline: 70% — text and cloud failover work; memory retrieval omitted).
    - `WF-03`: Push-to-Talk Voice Query in GUI (Baseline: 30% — PTT capture and STT work; GUI assistant is completely mute).
    - `WF-04`: Spoken Tool Execution in CLI (Baseline: 0% — CLI `/voice` bypasses `AgentOrchestrator`, stripping all tools).
    - `WF-05`: Semantic Long-Term Memory Recall (Baseline: 0% — unpassed store in firewall, empty vector table, ephemeral sessions).
    - `WF-06`: Proactive Background Task Alerts (Baseline: 0% — unbuilt background scheduler; permanently disabled by owner mandate).
  - **Baseline Score:**
    $$\text{Baseline Workflow Completeness} = \frac{0.60 + 0.70 + 0.30 + 0.00 + 0.00 + 0.00}{6} = \frac{1.60}{6} = \mathbf{26.7\%}$$
  - **The 5 Immediate Wiring Fixes:**
    1. Wire `memory_store` into `ExecutionFirewall` (`BND-16`).
    2. Stream generated TTS chunks to `sounddevice` playback in GUI `AgentWorker` (`BND-28`).
    3. Route CLI `/voice` mode through `AgentOrchestrator` (`BND-29`).
    4. Connect active conversation sessions to SQLite persistence (`BND-23`).
    5. Wire curated fact memory into retrieval flow (`BND-18`).
  - **Post-Wiring Operational Score across All 6 Workflows:**
    - With WF-01 through WF-05 elevated to 100% (1.00) and WF-06 remaining 0% (deferred/disabled per on-demand mandate):
      $$\text{Total System Score} = \frac{1.00 + 1.00 + 1.00 + 1.00 + 1.00 + 0.00}{6} = \frac{5.00}{6} = \mathbf{83.33\%}$$
  - **Post-Wiring Operational Score across In-Scope On-Demand Workflows:**
    - Across the 5 core in-scope on-demand workflows:
      $$\text{In-Scope Core Score} = \frac{1.00 + 1.00 + 1.00 + 1.00 + 1.00}{5} = \frac{5.00}{5} = \mathbf{100.0\%}$$

---

### 2.3 Contradiction 3: Test Count Verification (477 vs. 536)
- **The Conflict:** Swarm F Report 11 (`11_EVIDENCE_AND_TRACEABILITY.md:66-87`) printed a 19-row summary table whose individual module counts summed to **536**, yet the table footer claimed "477 Passing".
- **Empirical Execution Evidence:**
  - Command: `.\.venv\Scripts\python.exe -m pytest -v --tb=short`
  - Result: **477 collected, 477 passed, 0 failed, 0 errors, 160 warnings in 23.10s**.
  - Physical Test Files: Exactly **43 test files** in `tests/`.
- **Root Cause & Authoritative Resolution:**
  - Swarm F Report 11 fabricated a summary table containing 13 non-existent test file paths (e.g., `tests/test_audit.py`, `tests/test_credentials.py`, `tests/test_web_search.py`, `tests/test_filesystem.py`). The numbers in that table were fictional and summed to 536.
  - The true, certified baseline is **477 passing tests**.

---

### 2.4 Contradiction 4: Capability Inventory Reconciliation (30 vs. 32 Contradiction)
- **The Conflict:** Swarm F Report 03 listed 32 capabilities, while Report 11 listed only 30 functional requirement rows, dropping core security capabilities.
- **Root Cause & Authoritative Resolution:**
  - Swarm F Report 11 accidentally dropped `CAP-02` (**Dynamic Tool Registry**, `src/shamu/security/tool_registry.py`) and `CAP-05` (**Execution Security Firewall**, `src/shamu/security/firewall.py`), and duplicated `CAP-09` as `FR-29`.
  - Furthermore, `CAP-15` (**Sandboxed Web Search Tool**) was fabricated in Swarm F (0 lines of code, 0 tests).
  - The canonical inventory comprises **exactly 32 capabilities** (`CAP-01` through `CAP-32`).
  - **Status Breakdown:** 18 Verified Complete, 2 Partially Connected, 6 Usable with Limits, 1 Broken Wire, 5 Missing/Deferred. Built subsystems: 27 / 32 (84.38%). Operational at runtime: 24 / 32 (75.00%).

---

### 2.5 Contradiction 5: Security Architecture & `DATA_TAINTED` Status
- **The Conflict:** Swarm F.1 Report 05 proposed a `DATA_TAINTED` anti-exfiltration invariant to prevent autonomous read tools from leaking data through subsequent network egress.
- **Empirical Codebase Reality:**
  - Full codebase grep (`Select-String -Pattern "DATA_TAINTED|tainted"`) confirms **zero occurrences** in `src/shamu/` and `tests/`.
- **Authoritative Resolution:**
  - `DATA_TAINTED` is classified as a **PROPOSED ARCHITECTURAL REQUIREMENT (FR-SEC-01)**, not an implemented security feature.
  - **Actual Credential Storage Confirmed:**
    1. Win32 DPAPI: `src/shamu/security/audit_ledger.py:63, 83` implements true DPAPI via `ctypes.windll.crypt32.CryptProtectData` and `CryptUnprotectData` for `.shamu/master.key`.
    2. Keyring: `src/shamu/config.py:144, 162` delegates to Windows Credential Manager via `keyring.get_keyring()` for API keys.
    3. Environment Variables: `src/shamu/config.py:150-155` checks process environment variables (`OPENROUTER_API_KEY`) prior to keyring.
  - **Prompt Injection Demarcation:** Delimiters (`<untrusted_context>`) are **formatting hints**, not security boundaries. Retrieved memory context is strictly excluded from `Role.SYSTEM`.

---

### 2.6 Contradiction 6: Product Scope & Residency Mandate
- **The Conflict:** Swarm F mandated a permanent system-tray resident daemon and auto-launch in the Windows `Run` registry key.
- **Authoritative Resolution:**
  - Restored Project Owner Mandate: S.H.A.M.U. is an **On-Demand Desktop Application**.
  - On window close, the application exits cleanly (**0 MB RAM, 0% CPU, 0 lingering threads or handles**).
  - System tray minimization and startup launch are strictly user-configured opt-in toggles (`minimize_to_tray_on_close = False`, `launch_at_startup = False`).
  - Ambient always-listening microphone daemons are permanently banned.

---

### 2.7 Contradiction 7: Process Guard Memory Cap (512 MB vs. 1 GB vs. 2 GB)
- **The Conflict:** Swarm D claimed 1 GB; Swarm F claimed 512 MB.
- **Empirical Kernel Reality:**
  - Inspection of `src/shamu/security/process_guard.py:411` and Win32 `QueryInformationJobObject` confirms:
    $$\text{JobMemoryLimit} = 2,147,483,648\text{ bytes } (\mathbf{2.0\text{ GB}}), \quad \text{LimitFlags} = \mathbf{0x2200} \text{ (KILL\_ON\_JOB\_CLOSE | JOB\_MEMORY)}$$
- **Authoritative Resolution:** The actual Win32 Job Object memory cap is **2.0 GB**. 512 MB was an unverified transcription error from an early research memo.

---

### 2.8 Contradiction 8: Hardware Specifications Baseline
- **The Conflict:** Swarm F blueprints assumed an "RTX 3060 6GB / Intel Core i7" system.
- **Empirical Host Reality:**
  - WMI/CIM telemetry confirms the physical development host:
    - **GPU:** `NVIDIA GeForce RTX 3050 6GB Laptop GPU` (6,144 MiB GDDR6, ~5.3 GB usable after DWM allocation).
    - **CPU:** `12th Gen Intel(R) Core(TM) i5-12450HX` (8 Cores / 12 Threads: 4 P-cores, 4 E-cores).
    - **RAM:** 16.48 GB DDR5.
    - **OS:** Microsoft Windows 11 Home Single Language (Build 26300).
- **Authoritative Resolution:** All VRAM budgeting is locked to **RTX 3050 6GB Laptop GPU**. Mandatory 8-bit quantized KV cache (`q8_0`) is required for local 7B/8B models; FastEmbed and Whisper STT are pinned to CPU.

---

### 2.9 Contradiction 9: Destructive Acceptance Testing Ban
- **The Conflict:** Swarm F Report 10 (UAT-06) instructed testers to terminate `explorer.exe` on live developer workstations.
- **Authoritative Resolution:** Terminating `explorer.exe` on a live Windows host is permanently banned. Replaced with two safe fixtures:
  1. `unittest.mock.patch('psutil.Process')` asserting `ProcessProtectionError` on critical PIDs without host side-effects.
  2. Isolated disposable child processes via `subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])` with deterministic `try...finally` teardown.
