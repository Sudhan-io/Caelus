# S.H.A.M.U. — Disciplined Remediation Roadmap

**Document**: 08_REMEDIATION_ROADMAP.md  
**Scope**: Prioritized, Dependency-Ordered Engineering Execution Plan  
**Target Baseline**: Complete Resolution of P0/P1/P2 Deficiencies  
**Review Status**: Principal Engineer Architecture Committee  

---

## 1. Remediation Philosophy & Governance

This roadmap defines the precise sequence required to elevate S.H.A.M.U. from a development prototype to a stable, secure, and production-grade Windows 11 AI assistant.

**Execution Rules**:
1. **Zero Degradation**: The existing 353 baseline tests must remain green at every step.
2. **Strict Verification**: Every fix must be accompanied by an empirical regression test.
3. **No Hidden Swallows**: All `except Exception: pass` patterns must be replaced with structured logging and fail-fast assertions.
4. **Dependency Ordering**: Fixes must proceed in strict order: Core Security -> Core Stability -> Architecture -> Performance.

---

## 2. Phase 1: Critical P0 Blockers (Immediate Execution)

### Batch 1.1: GUI Memory Subsystem Resuscitation (`FINDING-P0-01`)
- **Target**: `src/shamu/app.py`
- **Actions**:
  1. Fix `_init_memory()` instantiation to supply `MemoryConfig` properly to `SQLiteMemoryStore`.
  2. Provide `(store, engine, config)` 3-argument tuple to `HybridRetriever`.
  3. Correct `ContextCompactor` constructor arguments.
  4. Change `await self.retriever.hybrid_retrieve()` to `await self.retriever.retrieve()` in `_process_chat()`.
  5. Replace blanket `except Exception: pass` with explicit error logging and UI health status notification.
- **Verification**: Integration test instantiating `ShamuApp` asserting `memory_store` is alive and storing conversation chunks.

### Batch 1.2: Autonomous Secret Containment (`FINDING-P0-02`)
- **Target**: `src/shamu/security/path_guard.py`
- **Actions**:
  1. Add strict exclusion list to `WindowsPathGuard` blocking access to `.shamu/*`, `.env*`, and `.git/*`.
  2. Ensure Tier-1 file inspection tools cannot access credential directories even when inside the project root.
- **Verification**: Adversarial security test attempting `read_file(path=".shamu/master.key")` verifying immediate `SecurityAccessDenied` exception.

### Batch 1.3: Voice Activity Detection Pipeline Connection (`FINDING-P0-03`)
- **Target**: `src/shamu/speech/pipeline.py`, `src/shamu/speech/audio_capture.py`
- **Actions**:
  1. Connect audio stream chunk generator in `PushToTalkCapture` directly to `VoiceActivityDetector.process_chunk()`.
  2. Remove hardcoded `await asyncio.sleep(timeout_sec)` stall; terminate recording dynamically upon VAD silence.
- **Verification**: Audio pipeline unit test with mock silence frames confirming termination within 500ms instead of 15 seconds.

---

## 3. Phase 2: High Severity P1 Stability & Architectural Cleanup

### Batch 2.1: Critical System Process Protection (`FINDING-P1-02`)
- **Target**: `src/shamu/security/firewall.py`
- **Actions**:
  1. Enhance `kill_process` tool validation.
  2. Resolve target PID to executable image name and verify against `PROTECTED_SYSTEM_PROCESSES` (`csrss.exe`, `smss.exe`, `services.exe`, `lsass.exe`, `wininit.exe`).
- **Verification**: Unit test attempting to kill mocked `csrss.exe` PID verifying rejection.

### Batch 2.2: Speech Process Sandboxing (`FINDING-P1-01`)
- **Target**: `src/shamu/speech/tts.py`
- **Actions**:
  1. Replace unconstrained `asyncio.create_subprocess_exec` in `PiperTTS` and PowerShell with calls managed via `WindowsProcessGuard`.
  2. Assign child processes to Job Objects with resource limits.
- **Verification**: Process hierarchy verification test confirming TTS processes are children of the sandboxed Job Object.

### Batch 2.3: Architecture Consolidation — Unified `AgentCore` (`FINDING-P1-03`)
- **Target**: `src/shamu/agent/orchestrator.py` (New), `src/shamu/app.py`, `src/shamu/cli.py`
- **Actions**:
  1. Extract identical 80-line multi-turn execution loop into `AgentLoop` in `orchestrator.py`.
  2. Refactor `ShamuApp` and `ShamuREPL` to delegate turn execution to `AgentLoop`.
- **Verification**: End-to-end integration test ensuring identical prompt execution behavior between CLI and GUI.

---

## 4. Phase 3: Medium P2 Hardening & Release Polish

### Batch 3.1: UI HTML Injection Sanitization (`FINDING-P2-01`)
- **Target**: `src/shamu/ui/modal.py`
- **Actions**: Wrap all interpolated variables in `html.escape()` or switch `QLabel` text format to `Qt.PlainText`.

### Batch 3.2: SQLite WAL Mode & Concurrency (`FINDING-P1-05`)
- **Target**: `src/shamu/memory/sqlite_store.py`
- **Actions**: Enforce `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=30000;` on all database handles.

### Batch 3.3: Strict Warning Cleanliness (`FINDING-P1-04`)
- **Target**: Test suite fixtures (`tests/`)
- **Actions**: Add clean asynchronous teardown fixtures for PortAudio streams, `httpx` clients, and subprocess pipes; ensure `pytest -W error` passes with zero warnings.

### Batch 3.4: Dual PyInstaller Build Configuration (`FINDING-P2-03`)
- **Target**: `shamu.spec`
- **Actions**: Configure separate `SHAMU.exe` (GUI) and `shamu-cli.exe` (CLI) build targets with asset bundling.
