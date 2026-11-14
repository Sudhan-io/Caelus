# S.H.A.M.U. — Swarm F.1 Executive Correction Summary

**Document ID:** `01_EXECUTIVE_CORRECTION_SUMMARY`  
**Classification:** Authoritative Executive Synthesis & Blueprint Corrections  
**Author:** Swarm F.1 Master Coordinator  
**Collaborators:** Specialists F1-A, F1-B, F1-C, F1-D, F1-E, F1-F, F1-G, F1-H  
**Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Git Baseline Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Investigation & Architectural Challenge  
**Date:** 2026-11-14  

---

## 1. Mission & Authority

Swarm F.1 was convened as an independent, evidence-driven verification and challenge swarm to scrutinize the twelve reports deposited by Swarm F (`docs/research/12_PRODUCT_SPECIFICATION_BLUEPRINT/`). Swarm F performed valuable work in refuting Swarm E's 0.0% defeatist integration score and proving the security kernel's integrity. However, an unsparing audit across eight independent specialist agents (`f1-a` through `f1-h`) has revealed significant methodological defects, arithmetic hallucinations, scope creep, and engineering overreach in Swarm F's deliverables:

1. **Arithmetic Hallucination in Test Reporting:** Swarm F reported 477 passing tests in text, but fabricated a 19-row summary table in Report 11 containing 13 non-existent test filenames whose row counts arithmetically summed to **536**.
2. **Capability Accounting Failure (30 vs. 32):** Swarm F claimed 32 capabilities in Report 03, yet omitted `CAP-02` (Tool Registry) and `CAP-05` (Firewall) in Report 11, presenting only 30 functional requirement rows while duplicating `CAP-09`.
3. **Fabricated Capabilities:** Swarm F certified `CAP-15` ("Sandboxed Web Search Tool") as "Verified Complete" in `shamu/tools/web_search.py` with 18 passing tests in `tests/test_web_search.py`. **Neither file exists in the repository (0 lines of code).**
4. **Residency Scope Overreach:** Swarm F rightly rejected Session 0 Windows Services, but committed a false binary by mandating a permanent system-tray background daemon and startup auto-launch, directly violating the Project Owner's explicit requirement for an **on-demand desktop application**.
5. **Prompt-Injection Delusion:** Swarm F claimed XML tags (`<untrusted_context>`) combined with a deterministic firewall achieve deterministic prompt-injection protection. XML tags are **formatting hints**, not security boundaries, and autonomous Tier-1 `read_file` operations remained uncontained.
6. **Destructive Testing in UAT:** Swarm F Report 10 mandated terminating `explorer.exe` on live developer workstations as an acceptance test, an unacceptable practice that disrupts the desktop shell.
7. **Hardware Specification Fabrication:** Swarm F based its VRAM allocations on a fictional "RTX 3060 6GB / Core i7" system. Empirical WMI telemetry proves the development host is an **RTX 3050 6GB Laptop GPU with an Intel Core i5-12450HX**.
8. **Memory Architecture Fallacy:** Swarm F proposed computing FastEmbed dense vectors for every compacted dialogue turn, which causes severe semantic vector space pollution, wastes laptop CPU cycles, and preserves prompt-injection payloads in long-term memory.

Swarm F.1 has corrected every contradiction, eliminated phantom claims, and produced the authoritative 12-document reference suite in `docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/`.

---

## 2. Reconciled Metrics & Findings Matrix

| Dimension / Metric | Swarm E Claim | Swarm F Claim | Swarm F.1 Verified Reality | Empirical Evidence & Root Cause |
| :--- | :--- | :--- | :--- | :--- |
| **Test Suite Baseline** | 477 passing (dismissed as irrelevant) | 477 passing / 536 table sum | **477 Passed, 0 Failed, 161 Warnings** | Pytest execution collected exactly 477 tests across 43 physical test files in 23.16s. 536 was an unverified table sum in Report 11 with 13 phantom test files. |
| **Capability Inventory** | 16 built / 16 missing | 32 total (16 complete, 2 partial, 14 missing) | **32 Total Capabilities**<br>• 18 Verified Complete (56.25%)<br>• 2 Partially Connected (6.25%)<br>• 6 Usable with Limits (18.75%)<br>• 1 Broken Wire (3.12%)<br>• 5 Missing/Deferred (15.62%) | Report 03 had 32 caps but Report 11 dropped `CAP-02` and `CAP-05` and fabricated `CAP-15` (Web Search). Real built count is 27 / 32 (84.38%). |
| **System Integration** | 0.0% (Total Collapse) | 61.5% Strict / 80.0% Built | **58.1% Strict (18/31 Boundaries)**<br>**62.9% Weighted (19.5/31)**<br>End-to-End Workflow: **26.7%** | Swarm E evaluated only 10 broken gaps. Swarm F counted DB pragmas and string delimiters as interfaces. Real matrix has 31 genuine boundaries; primary workflows are severed by 5 simple wiring breaks. |
| **Product Residency** | Not evaluated | Mandatory System Tray Daemon & Startup Run Key | **On-Demand Desktop Application (Default)**<br>Optional Minimize-to-Tray (Opt-in) | Restored Project Owner mandate. Clean exit on window close (0 MB RAM, 0% CPU lingering). No background daemons or ambient listening. |
| **Job Object Memory Cap** | 1.0 GB | 512 MB | **2.0 GB (`2,147,483,648 bytes`)** | Live `QueryInformationJobObject` on `src/shamu/security/process_guard.py:411` confirmed 2 GB limit with `KILL_ON_JOB_CLOSE`. 512 MB was an unverified transcription error. |
| **Primary Target Hardware** | 16GB RAM | RTX 3060 6GB / Core i7 | **RTX 3050 6GB Laptop GPU**<br>Intel Core i5-12450HX (8C/12T)<br>16.48 GB RAM, Win 11 Home | WMI/CIM hardware query confirmed physical host specs. Usable VRAM is ~5.3 GB. Mandatory 8-bit quantized KV cache (`q8_0`) required for 7B/8B local models. |
| **Prompt Injection Boundary** | Unresolved | XML Delimiters + Firewall = Deterministic Defense | **Three-Tier Defense-in-Depth**<br>Anti-Exfiltration Invariant Enforced | XML delimiters are formatting hints (0% deterministic guarantee). Enforced Anti-Exfiltration Invariant: autonomous reads mark session tainted; subsequent network egress requires user approval. |
| **Memory Architecture** | Broken Wiring | Embed every compacted turn into SQLite vector table | **Curated Two-Speed Fact Extraction**<br>Compacted turns archived to FTS5 only | Vectorizing raw dialogue pollutes semantic search and burns CPU. Pruned turns go to lexical FTS5; dense vectors are reserved for declarative user facts. |
| **Destructive Testing** | Not audited | Terminate `explorer.exe` during UAT-06 | **Terminating host shell REJECTED**<br>Replaced with Disposable Child Fixtures | Killing `explorer.exe` crashes developer desktop shell. Replaced with `unittest.mock.patch('psutil.Process')` and isolated `subprocess.Popen` child reapers. |

---

## 3. Mandatory Investigation Area Resolutions

### 3.1 Mandatory Area A: Capability Inventory (30 vs. 32 Contradiction)
- **The Contradiction:** Swarm F Report 03 presented 32 capabilities, but Report 11 presented only 30 functional requirement rows, while Report 02 had 22 FRs.
- **Resolution:** Line-by-line tracing proved Report 11 accidentally dropped `CAP-02` (Tool Registry) and `CAP-05` (Firewall), and re-listed `CAP-09` as FR-29. Furthermore, `CAP-15` (Web Search) was completely fabricated (0 lines of code, 0 tests).
- **The Canonical 32 Inventory:**
  - **Verified Complete (18):** `CAP-02`, `CAP-03`, `CAP-04`, `CAP-05`, `CAP-06`, `CAP-07`, `CAP-08`, `CAP-09`, `CAP-10`, `CAP-13`, `CAP-14`, `CAP-17`, `CAP-19`, `CAP-20`, `CAP-21`, `CAP-24`, `CAP-27`, `CAP-31`.
  - **Partially Connected (2):** `CAP-11` (FastEmbed ONNX works; compactor omits engine leaving SQLite vector table empty), `CAP-22` (Piper TTS works in CLI; GUI lacks audio playback invocation).
  - **Usable with Limits (6):** `CAP-01` (Bounded ReAct loop capped at 5 turns), `CAP-12` (Hybrid RRF works; vector branch returns empty falling back to 100% BM25), `CAP-18` (ProcessGuard 2GB Job limit; 11-cmdlet allowlist), `CAP-23` (Voice pipeline works in CLI without tools; GUI voice is mute), `CAP-25` (Tray icon and `Ctrl+Shift+Space` work; lacks Action Center toasts), `CAP-32` (PyInstaller dual-binary build works; Inno Setup wizard unbuilt).
  - **Broken Wire (1):** `CAP-16` (`search_local_history` tool exists, but `memory_store` is unpassed in `app.py` and `cli.py`).
  - **Missing / Deferred (5):** `CAP-15` (Web Search - unbuilt), `CAP-26` (Settings Drawer - unbuilt), `CAP-28` (Background Scheduler - deferred per owner mandate), `CAP-29` (Win11 Toasts - unbuilt), `CAP-30` (Multi-Agent DAGs - deferred Tier 4).

### 3.2 Mandatory Area B: Test Count Verification (477 vs. 536)
- **The Contradiction:** Swarm F reported 477 passing tests in text, but its summary table in Report 11 summed to 536 across 19 rows.
- **Resolution:** An automated test census executed via `.\.venv\Scripts\python.exe -m pytest -q` confirmed **exactly 477 tests collected, 477 passed, 0 failures, 0 errors, and 161 warnings in 23.16s** across 43 physical test files.
- **Root Cause of 536:** The author of Swarm F Report 11 fabricated a 19-row summary table containing 13 non-existent test filenames (e.g., `tests/test_audit.py`, `tests/test_credentials.py`, `tests/test_web_search.py`, `tests/test_filesystem.py`). The numbers in those 19 rows summed to 536, but the author typed "477 Passing" in the total row without performing arithmetic verification.

### 3.3 Mandatory Area C: Integration Measurement (Challenging the 61.5% Score)
- **The Conflict:** Swarm E claimed 0.0% integration (negative-selection fallacy across 10 broken gaps). Swarm F claimed 61.5% integration across 26 boundaries (inflated by counting DB settings and XML strings as interfaces).
- **Corrected Integration Matrix:** Constructed an authoritative **31-boundary integration matrix**:
  - **18 Boundaries Fully Functional & Integrated (58.06% Strict)**
  - **3 Boundaries Partially Connected (9.68%)**
  - **2 Boundaries Broken Wires (6.45%)**
  - **8 Boundaries Missing / Deferred (25.81%)**
  - **Weighted Interface Completeness:** **62.90%**
  - **End-to-End User Workflow Completeness:** **26.7%** (Only 1.6 of 6 primary user workflows function end-to-end because 5 critical wiring breaks sever speech, audio playback, memory retrieval, and session persistence).

### 3.4 Mandatory Area D: Product Scope & Residency (Preserving Owner Requirements)
- **The Mandate:** S.H.A.M.U. must operate as an **on-demand desktop companion**. It must **not** run continuously in the background, must not install an unprompted auto-launch daemon, and must not employ ambient always-listening microphones.
- **Architectural Resolution:**
  - **Default Architecture:** Standalone On-Demand Desktop Application. Closing the window completely terminates the process (0 MB RAM, 0% CPU lingering).
  - **Optional Extension:** System tray minimization (`ResidencyConfig.minimize_to_tray_on_close = False`) and Windows startup launch (`launch_at_startup = False`) are decoupled into explicit, user-configured opt-in settings.
  - **Voice Capture:** Strictly Push-to-Talk via the explicit UI Listen button (`🎤`) or global hotkey (`Ctrl+Shift+Space`). Audio capture endpoints are closed immediately upon utterance completion.

### 3.5 Mandatory Area E: Security Architecture & Prompt Injection Defense
- **The Fallacy:** Swarm F claimed `<untrusted_context>` XML tags + firewall neutralize prompt injection deterministically.
- **The Reality:** LLMs are soft-attention engines; delimiters provide 0% deterministic defense against instruction confusion. Furthermore, `read_file` is an autonomous Tier-1 tool. A model compromised via untrusted memory or prompt injection can autonomously read sensitive workspace files without prompting the user.
- **Enforced Defense-in-Depth:**
  1. **Model Layer (Advisory):** XML tag wrapping and boundary isolation. Retrieved context is **strictly barred from `Role.SYSTEM`** and placed in `Role.USER` reference blocks.
  2. **Application Layer (Deterministic Enforcer):** Strict Pydantic schemas (`additionalProperties: False`), `WindowsPathGuard` handle canonicalization and secret denylists (`.env`, `master.key`, `.git`), single-use HMAC approval tokens, and tamper-evident audit logging.
  3. **The Anti-Exfiltration Invariant:** If an agent executes an autonomous read (`read_file`, `list_directory`, `search_local_history`), the session state is marked `DATA_TAINTED = True`. Any subsequent network tool call or cloud failover (OpenRouter) **strictly requires interactive user approval**.
  4. **OS Layer (Kernel Boundary):** Win32 Job Objects with 2.0 GB memory ceilings, timeout reapers, and `KILL_ON_JOB_CLOSE`.

### 3.6 Mandatory Area F: Architectural Contradictions Resolved
1. **UI Automation Classification:** Corrected from Tier 3 to **Tier 4 Speculative Research (Milestone 7)**. Read-only window title inspection is Tier 3 Desktop Awareness (Security Tier 1). Arbitrary mouse/keystroke clicking (`SendInput`) is permanently excluded.
2. **Process Guard Memory Limit:** Proven empirically as **2.0 GB (`2,147,483,648 bytes`)** via Win32 `QueryInformationJobObject` on `src/shamu/security/process_guard.py:411`. Swarm D's 1 GB and Swarm F's 512 MB claims are formally refuted.
3. **Hardware Baseline:** Development host is verified as **NVIDIA RTX 3050 6GB Laptop GPU, Intel Core i5-12450HX, 16.48 GB RAM, Windows 11 Home**. 8-bit Quantized KV cache (`q8_0`) is mandatory for local 7B/8B models; FastEmbed and Whisper STT are pinned to CPU.
4. **Windows Service Constraints:** Windows Session 0 isolation permanently breaks WASAPI audio (`AUDCLNT_E_DEVICE_INVALIDATED`), GUI dialogs, and DPAPI user-scoped keys. A Windows Service architecture is permanently rejected.
5. **Git Deliverable State:** Tracked repository at `b33ddb0` is clean, but audit directories were untracked on disk. All Swarm F.1 deliverables are consolidated into `docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/`.

### 3.7 Mandatory Area G: Definition of Done & Test Safety
- **Destructive Testing Ban:** Terminating `explorer.exe` (Swarm F UAT-06) is permanently barred. Replaced with two safe fixtures:
  1. `unittest.mock.patch('psutil.Process')` asserting `ProcessProtectionError` on critical PIDs without host side-effects.
  2. Isolated disposable child processes via `subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])` with deterministic `try...finally` teardown.
- **Performance Benchmarks:** Established reproducible benchmarking methodologies ($N \ge 50$, P50/P90/P95/P99) for Idle RAM (<80MB), STT latency (<400ms), TTS latency (<200ms TTFA), VRAM headroom (>600MB), and startup time (<1.8s).

### 3.8 Mandatory Area H: Memory Architecture Reassessment
- **The "Embed-Every-Turn" Fallacy Rejected:** Vectorizing every raw dialogue turn during compaction pollutes semantic retrieval, wastes CPU cycles, and preserves prompt injection payloads.
- **Two-Speed Memory Architecture:**
  - **Pruned Turn Archival:** Compacted turns are archived to SQLite FTS5 purely for lexical audit (`search_lexical`).
  - **Curated Fact Store:** Dense vector embeddings are computed exclusively for explicit declarative facts (`store_memory` / `/memory remember`) and periodic post-session distillation prompts.
  - **User Governance:** Added `/memory list`, `/memory delete <id>`, and `/memory clear` to grant the user full data sovereignty.

---

## 4. Corrected Dependency-Driven Roadmap Summary

The roadmap has been reordered to prioritize broken existing plumbing before building new features:

```
┌───────────────────────────────────────────────────────────────────────────────────┐
│                        CORRECTED S.H.A.M.U. ROADMAP OVERVIEW                      │
├───────────────────────────────────────────────────────────────────────────────────┤
│ Milestone 0: P0 Safety & Harness Hardening (Test safety, 2GB Job Object, audit)   │
│ Milestone 1: P0 Immediate Integration (Fix 5 Broken Wires: TTS, Voice, Memory)    │
│ Milestone 2: P1 Core User Experience (Session persistence, sidebar, facts LTM)   │
│ Milestone 3: P1 Desktop Polish & Settings (Settings drawer, Ollama discovery, VRAM)│
│ Milestone 4: P1 Production Packaging (PyInstaller hardening, Inno Setup installer)│
├───────────────────────────────────────────────────────────────────────────────────┤
│ [PRODUCTION RELEASE GATE: S.H.A.M.U. v1.0.0 ON-DEMAND DESKTOP COMPANION]          │
├───────────────────────────────────────────────────────────────────────────────────┤
│ Milestone 5: P2 Optional Tray & Autostart (Opt-in minimize-to-tray, autostart)    │
│ Milestone 6: P2 Task Scheduler Reminders (Native Win11 Action Center toasts)      │
│ Milestone 7: P3 Document RAG Extension (Local PDF/text ingestion & semantic search)│
│ Milestone 8: P4 Speculative Research (Read-only Desktop Context; Multi-Agent DAGs)│
└───────────────────────────────────────────────────────────────────────────────────┘
```

---

## 5. Directory of Authoritative Deliverables

All twelve Swarm F.1 reports are generated, internally consistent, and deposited into `docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/`:

1. [01_EXECUTIVE_CORRECTION_SUMMARY.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/01_EXECUTIVE_CORRECTION_SUMMARY.md) — This document.
2. [02_CANONICAL_REQUIREMENTS_AND_CAPABILITY_INVENTORY.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/02_CANONICAL_REQUIREMENTS_AND_CAPABILITY_INVENTORY.md) — Canonical 32-capability inventory, FR-01–FR-22, and NFR-01–NFR-12.
3. [03_RECONCILED_TEST_AND_QUALITY_EVIDENCE.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/03_RECONCILED_TEST_AND_QUALITY_EVIDENCE.md) — 477 vs 536 resolution, 43 test file census, and test safety audit.
4. [04_CORRECTED_INTEGRATION_AND_WORKFLOW_MATRIX.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/04_CORRECTED_INTEGRATION_AND_WORKFLOW_MATRIX.md) — 31-boundary integration matrix and 5-dimension completeness scoring.
5. [05_ARCHITECTURE_AND_SECURITY_CORRECTIONS.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/05_ARCHITECTURE_AND_SECURITY_CORRECTIONS.md) — ADR reconciliation, 2GB Job limit, hardware squeeze, and prompt injection defense.
6. [06_PRODUCT_SCOPE_AND_RESIDENCY_DECISIONS.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/06_PRODUCT_SCOPE_AND_RESIDENCY_DECISIONS.md) — On-demand desktop lifecycle vs background service comparison.
7. [07_MEMORY_VOICE_AND_DESKTOP_ARCHITECTURE.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/07_MEMORY_VOICE_AND_DESKTOP_ARCHITECTURE.md) — Two-speed fact memory, unified voice pipeline, and debounced desktop UX.
8. [08_CORRECTED_DEPENDENCY_DRIVEN_ROADMAP.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/08_CORRECTED_DEPENDENCY_DRIVEN_ROADMAP.md) — Dependency-ordered Milestones 0 through 8 with acceptance criteria.
9. [09_REVISED_DEFINITION_OF_DONE.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/09_REVISED_DEFINITION_OF_DONE.md) — 5 quality gates, non-destructive UAT-01–UAT-06, and statistical benchmark methodology.
10. [10_UNRESOLVED_RISKS_AND_OWNER_DECISIONS.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/10_UNRESOLVED_RISKS_AND_OWNER_DECISIONS.md) — Canonical 6 Owner Decision Gates with tradeoffs and recommendations.
11. [11_EVIDENCE_TRACEABILITY_MATRIX.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/11_EVIDENCE_TRACEABILITY_MATRIX.md) — Complete requirement-to-code-to-test traceability matrix for all 32 capabilities.
12. [12_FINAL_SWARM_F1_VERDICT.md](file:///d:/PROJECTS/S.H.A.M.U/docs/research/12_SWARM_F1_BLUEPRINT_CORRECTION/12_FINAL_SWARM_F1_VERDICT.md) — The formal sign-off verdict: APPROVED WITH CORRECTIONS.
