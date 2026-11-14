# S.H.A.M.U. — M1.1 Swarm Verification: Coordinator Plan & Verification Framework

**Document ID:** `01_COORDINATOR_PLAN`  
**Classification:** Authoritative Verification Plan & Swarm Coordination Directive  
**Author:** Chief Engineering Coordinator  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c`  
**M0 Baseline Commit:** `92d3bed6f774dc3631bf2626e42bdf564bcedc21`  
**M1 Target Commit:** `8550113cfa2a5c544e8d35689791eeb09aeb78ec` (`855011366f0054dd4240e61cd6d2c920a14fd4d4`)  
**Date:** 2026-11-14  

---

## 1. Mission and Context

Following the completion of Milestone 1 (Core Integration Repairs), this operation executes an exhaustive, independent, multi-perspective verification of the repository at commit `8550113`. 

The central objective is to determine whether all five M1 integration repairs genuinely work as an integrated whole, uphold all security boundaries, preserve the two-speed/three-tier memory architecture, maintain process and memory limits, and provide an unwavering foundation for Milestone 2.

**Operating Mode:** STRICTLY READ-ONLY. No application code, test files, configuration files, or schemas may be modified during this verification operation.

---

## 2. Baseline Verification

- **Repository Path:** `D:\PROJECTS\S.H.A.M.U`
- **Current Git Branch:** `remediation/swarm-c`
- **M0 Checkpoint Commit:** `92d3bed6f774dc3631bf2626e42bdf564bcedc21` (Verified: safety fixtures, 2GB Job limit, 480 tests passing)
- **M1 Target Commit:** `8550113cfa2a5c544e8d35689791eeb09aeb78ec` (Verified: 13 files changed, 1640 insertions, 44 deletions)
- **Working Tree State:** Clean with respect to tracked files; zero unstaged modifications.

---

## 3. Specialist Roster and Investigation Matrix

The verification is partitioned into eight specialized investigation tracks:

| Specialist Agent | Core Responsibility | Key Code Paths Under Examination |
| :--- | :--- | :--- |
| **Agent 1: Memory Security** | Injection boundaries, `Role.SYSTEM` contamination, prompt injection defense, untrusted context tagging, unvectorized turns. | `src/shamu/memory/hybrid.py`<br>`src/shamu/app.py:168-198`<br>`src/shamu/cli.py:207-238`<br>`src/shamu/memory/context_compactor.py` |
| **Agent 2: Session Persistence** | `active_sessions` schema, atomic transactions, message ordering, ToolCall serialization, duplicate prevention across restarts. | `src/shamu/memory/sqlite_store.py`<br>`src/shamu/types.py`<br>`tests/test_milestone1_integration.py` |
| **Agent 3: Voice & Audio** | GUI/CLI TTS streaming, `SentenceSplitter`, playback queue, thread safety, `TurnReset`, device absence, subprocess cleanup. | `src/shamu/speech/pipeline.py`<br>`src/shamu/speech/tts.py`<br>`src/shamu/app.py:214-250`<br>`src/shamu/cli.py:240-275` |
| **Agent 4: CLI & Orchestration** | CLI startup, firewall injection, hybrid retriever wiring, text/voice orchestration equivalence, tool execution, approvals. | `src/shamu/cli.py`<br>`src/shamu/agent/orchestrator.py`<br>`src/shamu/security/firewall.py` |
| **Agent 5: GUI Integration** | PySide6 lifecycle, `AgentWorker` threading, active session visual card restoration, TTS un-muting, UI responsiveness. | `src/shamu/app.py`<br>`src/shamu/ui/window.py`<br>`src/shamu/ui/modal.py` |
| **Agent 6: Regression & Tests** | 488 passing tests, M1 test suite, mock vs real hardware gaps, negative path coverage, Job Object / ProcessGuard limits. | `tests/`<br>`tests/test_milestone1_integration.py`<br>`tests/test_process_guard.py` |
| **Agent 7: Architecture** | Integration coherence, DRY initialization, abstraction alignment between GUI and CLI, coupling, F.2 blueprint fidelity. | Overall repository architecture and component cross-wiring. |
| **Agent 8: Adversarial Review** | Independent challenge of success claims, security assumptions, test mocks, edge-case failure modes, and conflicting evidence. | Synthesis of all agent findings and independent stress analysis. |

---

## 4. Evidence Classification Standards

All evidence documented throughout this verification must be strictly classified into one of the following five tiers:
1. **Tier 1 — Source Code Inspection:** Direct audit of lines of code, AST constructs, type signatures, and data flows.
2. **Tier 2 — Automated Test Verification:** Execution of deterministic pytest suites with concrete outputs, pass counts, and runtimes.
3. **Tier 3 — Mocked Integration Verification:** Behavior validated using `unittest.mock` or test doubles (must be explicitly identified as simulated).
4. **Tier 4 — Actual Windows Runtime Verification:** Verification running against live Win32 APIs, Windows audio devices, SQLite on disk, and Ollama/OpenRouter endpoints.
5. **Tier 5 — Unverified Claim:** Any assertion lacking empirical test or source backing (treated as an unproven risk).

---

## 5. Conflict Resolution Protocol

In the event of conflicting findings or contradictory evidence between specialists:
1. The coordinator shall isolate the precise file, line number, and runtime condition in dispute.
2. An isolated, non-destructive reproduction script or test case shall be executed to observe ground truth.
3. The resolution shall be grounded in empirical runtime behavior and source code, never by averaging scores or accepting unsubstantiated assertions.
4. If an issue represents a genuine architectural ambiguity, it shall be surfaced in `10_FINDINGS_AND_CORRECTIONS.md` for owner determination.

---

## 6. Execution Sequence & Deliverables Schedule

1. **Step 1:** Establish baseline and commit verification (`01_COORDINATOR_PLAN.md`).
2. **Step 2:** Deep-dive investigations by Agents 1 through 7 (`02` through `08`).
3. **Step 3:** Independent adversarial stress challenge by Agent 8 (`09_ADVERSARIAL_REVIEW.md`).
4. **Step 4:** Consolidation into findings register and remedial blueprints (`10_FINDINGS_AND_CORRECTIONS.md`).
5. **Step 5:** Final gate evaluation and formal verdict (`11_FINAL_ACCEPTANCE_VERDICT.md` & `12_EXECUTION_LOG.md`).
