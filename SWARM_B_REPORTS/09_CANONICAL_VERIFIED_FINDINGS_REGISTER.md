# S.H.A.M.U. — Swarm B Deliverable 09: Master Canonical Verified Findings Register

**Document:** `SWARM_B_REPORTS/09_CANONICAL_VERIFIED_FINDINGS_REGISTER.md`  
**Author:** Master Coordinator, Swarm B  
**Commit Baseline:** `218dbca`  
**Date:** November 14, 2026  
**Status:** Canonical & Empirically Verified  

---

## 1. Executive Summary

Swarm B audited, cross-examined, and empirically tested all findings produced by Swarm A. This document establishes the **single authoritative findings register** for S.H.A.M.U., reconciling previous contradictory IDs and severity ratings.

### Verified Findings Summary:
- **P0 — Critical Blockers:** 3 Findings (GUI Memory Death, Secret Exfiltration, Disconnected VAD)
- **P1 — High Severity Defects:** 5 Findings (Host BSOD in `kill_process`, TTS Subprocess Sandbox Bypass, Triplicated Cognitive Loop, Test Suite Thread Leaks, Model Stream Drop UI Desync)
- **P2 — Medium Severity Defects:** 5 Findings (Modal HTML Injection, SQLite Missing Busy Timeout & Handle Leak, PyInstaller Missing Dependencies, $O(N)$ Unindexed Vector Search, Memory Injection into System Prompt)
- **False Positives / Rejected:** 1 Finding (`SEC-VULN-08`: Symlink / Junction Traversal in PathGuard)

---

## 2. Canonical Findings Register

| Canonical ID | Historical Swarm A IDs | Severity | Title | Affected Component | Swarm B Verification Status |
| :--- | :--- | :---: | :--- | :--- | :---: |
| **`CANON-P0-01`** | `FINDING-P0-01`, `W-01`, `B1_2` | **P0** | Silent Failure & Complete Inoperability of GUI Memory | `src/shamu/app.py:368-382, 140` | **VERIFIED** |
| **`CANON-P0-02`** | `FINDING-P0-02`, `SEC-VULN-01`, `B1_1` | **P0** | Autonomous Secret Exfiltration via Tier-1 `read_file` | `src/shamu/security/path_guard.py:110` | **VERIFIED** |
| **`CANON-P0-03`** | `FINDING-P0-03`, `SP-01`, `B1_3` | **P0** | Disconnected Silero VAD Causing Unconditional 10–15s Stalls | `src/shamu/speech/pipeline.py:145`, `audio_capture.py:129` | **VERIFIED** |
| **`CANON-P1-01`** | `FINDING-P1-02`, `SEC-VULN-09`, `SEC-VULN-03`, `B1_5` | **P1** | Host Kernel Crash / BSOD via `kill_process` on System PIDs | `src/shamu/security/firewall.py:504` | **VERIFIED** |
| **`CANON-P1-02`** | `FINDING-P1-01`, `SEC-VULN-03`, `SEC-VULN-02`, `B1_4` | **P1** | Subprocess Sandboxing Bypass in Speech Subsystem (`tts.py`) | `src/shamu/speech/tts.py:49, 92` | **VERIFIED** |
| **`CANON-P1-03`** | `FINDING-P1-03`, `W-02`, `B2_1` | **P1** | Triplicated Cognitive Loop & Divergent Tool Calling Logic | `src/shamu/app.py:165`, `cli.py:186, 443` | **VERIFIED** |
| **`CANON-P1-04`** | `FINDING-P1-04`, `QA-01` | **P1** | Test Suite Strict Mode Failure & Leaked PortAudio C Threads | `tests/test_audio_capture.py`, `sounddevice.py` | **VERIFIED** |
| **`CANON-P1-05`** | `FINDING-P1-06`, `RC-02` | **P1** | Mid-Stream Model Failover UI Desynchronization | `src/shamu/gateway/router.py:77`, `ui/window.py` | **VERIFIED** |
| **`CANON-P2-01`** | `FINDING-P2-01`, `SEC-VULN-07`, `SEC-VULN-04`, `B3_2` | **P2** | Rich-Text HTML Injection in Confirmation Modals | `src/shamu/ui/modal.py:56-62` | **VERIFIED** |
| **`CANON-P2-02`** | `FINDING-P1-05` (Partially Inaccurate) | **P2** | SQLite Missing `busy_timeout` & Leaked Checkpoint Connection | `src/shamu/security/audit_ledger.py:279` | **PARTIALLY VERIFIED** |
| **`CANON-P2-03`** | `FINDING-P2-03`, `PKG-01`, `B3_4` | **P2** | Missing `win32ctypes` & Dual-Executable Gaps in `shamu.spec` | `shamu.spec:12-60` | **VERIFIED** |
| **`CANON-P2-04`** | `FINDING-P2-04`, `MEM-01`, `B2_5` | **P2** | $O(N)$ Unindexed Vector Scan & N+1 Query Loop in Memory | `src/shamu/memory/sqlite_store.py:384-412` | **VERIFIED** |
| **`CANON-P2-05`** | `SEC-VULN-02`, `B2_4` | **P2** | Memory Retrieval Injected Directly into `Role.SYSTEM` | `src/shamu/app.py:143-146` | **VERIFIED** |
| **`CANON-DIS-01`** | `SEC-VULN-08` | **N/A** | Symlink / Junction Traversal in `WindowsPathGuard` | `src/shamu/security/path_guard.py:71` | **FALSE POSITIVE** |

---

## 3. Detailed Finding Profiles

### `CANON-P0-01`: Complete Silent Failure of GUI Memory Subsystem
- **Severity**: P0 (Critical Blocker)
- **Confidence**: High (Empirically verified)
- **Component**: `src/shamu/app.py:368-382`, `src/shamu/app.py:140`
- **Root Cause**: Invalid constructor parameter `db_path` passed to `SQLiteMemoryStore`, missing parameter to `HybridRetriever`, invalid parameter types to `ContextCompactor`. Swallowed by `except Exception: pass`. Method call `hybrid_retrieve` does not exist (method is `retrieve`).
- **Impact**: Desktop GUI operates 100% memoryless in production.
- **Remediation**: Pass `self.cfg.memory` to `SQLiteMemoryStore`, `(store, engine, config)` to `HybridRetriever`, `(store, config)` to `ContextCompactor`, and call `self.retriever.retrieve(user_text, limit=3)`.

---

### `CANON-P0-02`: Autonomous Secret Exfiltration via Tier-1 `read_file`
- **Severity**: P0 (Critical Blocker)
- **Confidence**: High (Empirically verified)
- **Component**: `src/shamu/security/path_guard.py:110-125`, `src/shamu/security/tool_registry.py:77-88`
- **Root Cause**: `read_file` executes autonomously without human confirmation. `PathGuard` permits all files inside `workspace_root`. Sensitive application secrets (`.shamu/master.key`, `.shamu/audit/audit.jsonl`, `.env`) are co-located in the workspace without a path denylist.
- **Impact**: Prompt injection or untrusted prompt dumps cryptographic master keys, DPAPI keys, and cloud API tokens.
- **Remediation**: Add a strict denylist in `WindowsPathGuard` (`.shamu`, `.env`, `.git`, `master.key`, `id_rsa`) and relocate `.shamu` to `%LOCALAPPDATA%\SHAMU`.

---

### `CANON-P0-03`: Disconnected Voice Activity Detection Causing 10–15s Stalls
- **Severity**: P0 (Critical Blocker)
- **Confidence**: High (Empirically verified)
- **Component**: `src/shamu/speech/pipeline.py:144-151`, `src/shamu/speech/audio_capture.py:125-132`
- **Root Cause**: `record_utterance()` executes `await asyncio.sleep(timeout_sec)`. Audio chunks are never piped to `VoiceActivityDetector.process_chunk()`.
- **Impact**: Every voice interaction hangs for the full 10-15s timeout before transcription begins.
- **Remediation**: Stream audio chunks to `vad.process_chunk()` in real time and terminate recording immediately on `vad.is_speech_ended()`.

---

### `CANON-P1-01`: Host Kernel Crash / BSOD in `kill_process` Tool
- **Severity**: P1 (High)
- **Confidence**: High (Empirically verified)
- **Component**: `src/shamu/security/firewall.py:504`
- **Root Cause**: Only blocks `pid <= 4`. Windows critical system processes (`csrss.exe`, `lsass.exe`, `smss.exe`, `services.exe`) have PIDs > 4.
- **Impact**: If SHAMU runs elevated, killing these PIDs triggers an immediate kernel bugcheck `CRITICAL_PROCESS_DIED`.
- **Remediation**: Add process name check against `PROTECTED_SYSTEM_BINARIES = {"csrss.exe", "lsass.exe", "smss.exe", "services.exe", "wininit.exe"}`.

---

### `CANON-P1-02`: Subprocess Sandboxing Bypass in Speech Subsystem (`tts.py`)
- **Severity**: P1 (High)
- **Confidence**: High (Empirically verified)
- **Component**: `src/shamu/speech/tts.py:49, 92`
- **Root Cause**: `tts.py` spawns `powershell.exe -ExecutionPolicy Bypass` and `piper.exe` directly via `asyncio.create_subprocess_exec` without registering them with `WindowsProcessGuard` or Win32 Job Objects.
- **Impact**: Subprocesses escape memory ceilings, CPU limits, and automatic process tree termination.
- **Remediation**: Route process launches through `WindowsProcessGuard` with Win32 Job Object limits, or migrate to in-process Win32 SAPI COM.

---

### `CANON-P1-03`: Triplicated Cognitive Loop & Divergent Tool Calling Logic
- **Severity**: P1 (High)
- **Confidence**: High (Empirically verified)
- **Component**: `src/shamu/app.py:165-270`, `src/shamu/cli.py:186-285`, `src/shamu/cli.py:443-535`
- **Root Cause**: The multi-turn streaming tool loop, JSON reassembly, and error dispatching logic are copy-pasted across three separate files.
- **Impact**: High architectural debt; bug fixes applied in one driver are routinely missing in others.
- **Remediation**: Extract `AgentOrchestrator` into `src/shamu/agent/orchestrator.py` as a single shared domain service.

---

### `CANON-P1-04`: Test Suite Strict Mode Failure & Leaked PortAudio C Threads
- **Severity**: P1 (High)
- **Confidence**: High (Empirically verified)
- **Component**: `tests/test_audio_capture.py`, `src/shamu/speech/audio_capture.py`
- **Root Cause**: `PushToTalkCapture` leaves PortAudio C threads running in the background after test teardown. Running `pytest -W error` fails immediately with unraisable CFFI exceptions and unclosed process pipes.
- **Impact**: CI/CD cannot enforce strict warning hygiene; background thread pollution causes flaky test runs.
- **Remediation**: Implement strict `close()` in test fixtures and filter NumPy 2.5 DeprecationWarnings.

---

### `CANON-P1-05`: Mid-Stream Model Failover UI Desynchronization
- **Severity**: P1 (High)
- **Confidence**: High (Empirically verified)
- **Component**: `src/shamu/gateway/router.py:77`, `src/shamu/ui/window.py`
- **Root Cause**: When failover triggers `reset_turn=True`, `app.py` resets its in-memory buffer, but `UIBridge` has no signal to clear the already-rendered text card in `MainWindow`.
- **Impact**: Partially streamed garbage text from failed models remains permanently rendered on screen.
- **Remediation**: Add `turn_reset` signal to `UIBridge` and connect it to reset the active chat card in `MainWindow`.
