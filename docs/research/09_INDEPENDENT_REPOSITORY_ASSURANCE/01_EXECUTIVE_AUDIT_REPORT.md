# S.H.A.M.U. — Deliverable 1: Executive Assurance Audit Report

> **Document:** `docs/research/09_INDEPENDENT_REPOSITORY_ASSURANCE/01_EXECUTIVE_AUDIT_REPORT.md`  
> **Project:** S.H.A.M.U. (Personal AI Desktop Assistant for Windows 11)  
> **Auditor:** Chief Engineering Assurance Coordinator & Principal Review Board  
> **Date:** November 14, 2026  
> **Scope:** Independent, adversarial repository-wide engineering assurance  
> **Status:** Stage 1 Audit Complete — Strict Read-Only Verification  

---

## 1. Executive Summary & Verdict

Following an exhaustive, independent, Principal Engineer–level assurance operation deployed across 10 specialized audit agents, the S.H.A.M.U. repository was audited from first principles.

**Final Production-Readiness Verdict:**
### 🔴 NOT READY FOR PRODUCTION (DEVELOPMENT READY ONLY)

While the repository has made substantial progress in foundational security (Windows Job Object suspended process sandboxing, HMAC-SHA256 audit hash-chaining, single-use token approvals, and AST PowerShell filtering), **critical latent architectural defects, operational failures, security bypasses, and unclosed resource leaks prevent this codebase from being signed off as a production-grade Windows assistant**.

The empirical test suite reports **353 passed tests, 0 failures**. However, our adversarial audit determined that this passing suite is deceptive:
1. **Critical Subsystems Run Defunct in Production:** In the desktop GUI runner (`src/shamu/app.py`), the entire persistent memory subsystem (`SQLiteMemoryStore`, `HybridRetriever`, `ContextCompactor`) crashes on startup due to mismatched constructor parameters and invalid method calls. A bare `except Exception: pass` catches this failure silently, leaving the desktop assistant **100% memoryless** at runtime despite passing isolated unit tests.
2. **Artificial Speech & Gateway Tests:** The speech pipeline and gateway test suites rely on 100% artificial monkeypatched mocks. In real operation, `VoicePipeline.listen_and_transcribe()` never pipes audio to `VoiceActivityDetector.process_chunk()`; instead, `record_utterance()` executes a hardcoded `await asyncio.sleep(10.0)`, forcing every voice turn to stall for 10–15 seconds regardless of user speech.
3. **Severe Read-Tool Security Bypass (SEC-VULN-01):** `read_file` is classified as Tier 1 (auto-executed without human confirmation) and `WindowsPathGuard` permits reading any file within `workspace_root`. Because security secrets (`.shamu/master.key`, `.shamu/audit/audit.jsonl`, `.shamu/checkpoints/checkpoints.db`, and `.env`) are co-located in the workspace, an untrusted prompt or indirect prompt injection can autonomously exfiltrate DPAPI-protected keys, environment credentials, and audit logs.
4. **Pervasive Thread & Resource Leaks:** Running pytest under strict warning mode (`-W error`) immediately aborts with unraisable CFFI exceptions and leaked background PortAudio streams, unclosed HTTP persistent client sockets (`httpx.AsyncClient`), and dangling subprocess pipe handles.

```mermaid
pie title Independent Defect Severity Distribution
    "P0 — Critical Blockers (5)" : 5
    "P1 — High Severity Defects (9)" : 9
    "P2 — Medium Defects & Architecture (14)" : 14
    "P3 — Low Polish & Cleanup (10)" : 10
    "P4 — Informational & Enhancements (6)" : 6
```

---

## 2. Major Discoveries by Domain

### A. Security & Privilege Boundaries
- **Autonomous Secret Exfiltration (SEC-VULN-01):** Co-located `.shamu/` directory inside `workspace_root` allows the autonomous Tier 1 `read_file` tool to read the DPAPI master encryption key, audit logs, and `.env` credentials without user approval.
- **Indirect Prompt Injection via Memory (SEC-VULN-02):** Unsanitized external text stored in memory is interpolated directly into the `Role.SYSTEM` message context during recall, allowing external text to hijack the model's highest-privilege instruction tier.
- **Unsandboxed Subprocess Spawning in TTS (SEC-VULN-03):** `src/shamu/speech/tts.py` spawns `powershell.exe` (with `-ExecutionPolicy Bypass`) and `piper.exe` directly via `asyncio.create_subprocess_exec`, completely bypassing `WindowsProcessGuard`, Job Object isolation, and trusted directory allowlists.
- **BSOD Risk via `kill_process` (SEC-VULN-09):** `kill_process` only restricts `pid <= 4 or pid == os.getpid()`. If run elevated, killing Windows critical system processes (`csrss.exe`, `lsass.exe`, `smss.exe`) with PIDs > 4 causes an immediate Windows Blue Screen of Death (`CRITICAL_PROCESS_DIED`).
- **HTML Injection in Approval Dialogs (SEC-VULN-07):** `ApprovalModal` interpolates unescaped `tool_name` and `reason` strings directly into a rich-text HTML `QLabel`, enabling UI spoofing of security warning modals.

### B. Core Architecture & Gateway Reliability
- **Silent Memory Death in GUI (W-01):** `ShamuApp.__init__` instantiates `SQLiteMemoryStore(db_path=self.cfg.memory.sqlite_path)` (attribute does not exist; expected `config`). The ensuing crash cascades through `HybridRetriever` and `ContextCompactor`, silently setting all memory objects to `None`. In `_process_chat`, `await self.retriever.hybrid_retrieve` raises `AttributeError` (method is `retrieve`), silently swallowed by `except Exception: pass`.
- **Triple Code Duplication (W-02):** The 80+ line streaming multi-turn tool calling loop, delta reassembly, tool response formatting, and error handling are copy-pasted across `app.py` (`AgentWorker._process_chat`), `cli.py` (`ShamuREPL.execute_turn`), and `cli.py` (single-prompt mode). Fixes applied to one are routinely omitted in the others.
- **Overloaded God Class (W-03):** `ExecutionFirewall` combines policy evaluation, path containment, approval orchestration, two-phase HMAC audit logging, AND concrete tool executions (`kill_process`, `focus_application`, file I/O, Win32 window management).
- **Conflicting Schemas & Dead Code (W-04):** Two conflicting `PermissionTier` enums exist (`TIER_1_READ_ONLY` in `tool_registry.py` vs `TIER_1_AUTO` in `firewall.py`). Dead models (`SpeechConfigModel` in `types.py` and `audit.py`) clutter the codebase.

### C. Runtime Concurrency & Lifecycle
- **QThread Destruction Crash on Exit:** `AgentWorker.stop()` puts `None` on its queue and waits only 1000ms. If an active generation or tool call is awaiting, the timeout expires and Qt destroys the active QThread (`QThread: Destroyed while thread is still running`), causing unhandled access violations on Windows.
- **Unclosed Persistent Resources:** Neither GUI nor CLI executes a clean shutdown lifecycle. `httpx.AsyncClient` persistent connection pools in Ollama and OpenRouter providers, PortAudio microphone input streams, and SQLite database connections leak on exit.
- **Mid-Stream Failover UI Desynchronization:** When the gateway triggers failover (`reset_turn=True`), `UIBridge` and `MainWindow` lack reset handling, resulting in duplicated text and partial tool execution calls.

### D. Speech & Zero-Daemon Memory
- **Broken VAD Turn-Taking Latency:** `VoicePipeline.listen_and_transcribe()` calls `self.vad.reset()`, but never feeds incoming audio chunks into `VoiceActivityDetector.process_chunk()`. `PushToTalkCapture.record_utterance()` executes a hardcoded `await asyncio.sleep(timeout_sec)`, forcing a 10–15 second dead stall on every voice query before transcription begins.
- **Subprocess Spawning Thrashing in TTS:** In SAPI5 fallback, a fresh `powershell.exe` process is spawned for every single clause (10–15 times per assistant turn), reloading .NET assemblies and causing 300–600ms latency spikes per sentence.
- **Unindexed $O(N)$ Vector Search Scan:** `SQLiteMemoryStore.search_vector()` loads all vectors from SQLite into RAM on every query, computes dot products in Python, and executes an N+1 query loop to fetch metadata (209ms for 1,000 records).

### E. Test Engineering & Quality Assurance
- **Tautological & Mocked Tests:** `tests/test_speech_pipeline.py`, `tests/test_stt.py`, `tests/test_tts.py`, and `tests/test_e2e_gateway.py` are 100% mocked. No actual PortAudio hardware negotiation, Whisper STT model inference, or Piper synthesis is validated end-to-end.
- **Background Thread Pollution:** `PushToTalkCapture` has `auto_start_stream=True` by default and is never closed in test teardown, leaving native PortAudio C threads running in the background and firing unraisable CFFI exceptions.

---

## 3. High-Priority Remediation Roadmap

Remediation must be executed in disciplined, verified stages:

```mermaid
flowchart TD
    subgraph Stage1["Batch 1 (P0: System Blockers & Critical Security)"]
        B1_1["SEC-VULN-01: Relocate .shamu/ to User Profile & Protect Secrets"]
        B1_2["W-01: Fix GUI Memory Store & Retriever Wiring (app.py)"]
        B1_3["SP-01: Wire Silero VAD into Audio Capture (Eliminate 15s Stall)"]
        B1_4["SEC-VULN-03: Sandbox TTS Subprocesses in Job Objects"]
        B1_5["SEC-VULN-09: Guard Critical Windows System PIDs in kill_process"]
    end

    subgraph Stage2["Batch 2 (P1: High-Impact Stability & Architecture)"]
        B2_1["W-02: Extract Unified AgentCore Engine (DRY Orchestration)"]
        B2_2["W-04: Consolidate PermissionTier Enums & Purge Dead Code"]
        B2_3["RC-01: Implement Deterministic QThread / Asyncio Shutdown"]
        B2_4["SEC-VULN-02: Ground Memory Injection to Prevent Prompt Injection"]
        B2_5["MEM-01: Pre-normalize Vectors & Eliminate N+1 SQLite Loop"]
    end

    subgraph Stage3["Batch 3 (P2: Performance & Hardening)"]
        B3_1["TTS-01: In-Process COM SAPI5 SpVoice (Eliminate PowerShell Spawns)"]
        B3_2["UI-01: HTML Escape Modal Labels & Add Virtualized Chat History"]
        B3_3["QA-01: Clean Up PortAudio Stream Leaks in Test Fixtures"]
        B3_4["PKG-01: Rebuild Stale PyInstaller Spec with win32ctypes & Assets"]
    end

    Stage1 --> Stage2 --> Stage3
```

---

## 4. Sign-Off Criteria for Production Readiness

Before S.H.A.M.U. can be certified as **PRODUCTION READY**:
1. All P0 and P1 vulnerabilities must be remediated with passing negative/regression tests.
2. The desktop GUI must demonstrate active semantic memory recall without initialization crashes.
3. End-to-end voice latency must achieve sub-500ms Time-to-First-Audio with automatic VAD silence termination.
4. The test suite must pass with **zero warnings** under strict `-W error` mode.
5. The standalone PyInstaller executable must extract and execute on a clean Windows 11 machine without external Python installations.
