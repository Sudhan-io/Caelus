# S.H.A.M.U. — Swarm C Deliverable 02: Implementation Changelog

**Document:** `docs/research/10_CONTROLLED_REMEDIATION/02_IMPLEMENTATION_CHANGELOG.md`  
**Branch:** `remediation/swarm-c`  
**Baseline Commit:** `218dbca`  
**Head Commit:** `b33ddb0`  

---

## Commit Log

### 1. `2705d64` — `fix(phase-c1): resolve P0 GUI memory, secret protection, VAD stall, and critical process protection`
- **Files Modified**:
  - `src/shamu/app.py`: Corrected `SQLiteMemoryStore`, `HybridRetriever`, `ContextCompactor` signatures; wired `retrieve()`; exposed `memory_init_error`.
  - `src/shamu/memory/hybrid.py`: Added canonical `retrieve()` interface with backward-compatible `hybrid_retrieve()` fallback.
  - `src/shamu/security/path_guard.py`: Enforced canonical path validation and sensitive file/directory exclusion list.
  - `src/shamu/security/firewall.py`: Protected critical Windows system PIDs and validated process executable names before termination.
  - `src/shamu/speech/audio_capture.py`: Replaced unconditional sleep with async chunk streaming to VAD state machine.
  - `src/shamu/speech/pipeline.py`: Connected capture stream to VAD; updated `listen_and_transcribe()`.
- **Tests Added**:
  - `tests/test_secret_protection.py`: 12 integration tests verifying fail-closed protection of `.shamu`, `.env`, `.git`, keys, and credentials.
  - `tests/test_security_firewall.py`: 19 tests validating system process protection, access denied fail-closed behavior, and TOCTOU protection.
  - `tests/test_app_integration.py`: Added 6 GUI memory initialization and retrieval integration tests.
  - `tests/test_audio_capture.py` & `tests/test_speech_pipeline.py`: Added synthetic silence, speech, timeout, and cancellation tests.

### 2. `a9a68ec` — `fix(phase-c2): resolve TTS sandboxing, audio/process cleanup leaks, mid-stream failover UI sync, and SQLite concurrency`
- **Files Modified**:
  - `src/shamu/speech/tts.py`: Bound Piper and PowerShell to Win32 Job Objects; replaced `-ExecutionPolicy Bypass` with `-ExecutionPolicy Restricted`; deterministic process reaping and stream closing.
  - `src/shamu/speech/audio_capture.py`: Added context manager support, `atexit` tracking, and deterministic PortAudio stream closing.
  - `src/shamu/security/audit_ledger.py`: Added cursor `try...finally` lifecycle closing, `PRAGMA busy_timeout = 30000;`, and context manager support.
  - `src/shamu/security/process_guard.py`: Closed pipe transports and reaped child processes prior to event loop ticks.
  - `src/shamu/gateway/router.py`: Emitted `turn_reset` and `clear_partial` on mid-stream provider failures.
  - `src/shamu/ui/window.py`: Added `turn_reset` and `clear_partial` signals and `clear_text()` to ChatCard.
  - `src/shamu/memory/sqlite_store.py`: Added `PRAGMA busy_timeout = 30000;`, `close()`, and cursor management.
- **Tests Added**:
  - `tests/test_gateway_failover.py`: 4 tests validating mid-stream failover UI clearing and token deduplication.
  - `tests/test_sqlite_store.py`: 6 tests validating WAL mode, busy timeout, and multi-threaded concurrency (160 concurrent writes).
  - `tests/test_tts.py`: 7 tests validating Job Object lifecycle, restricted execution policy, and process reaping.

### 3. `21c70c0` — `refactor(phase-c3): unify cognitive execution loop in AgentOrchestrator and harmonize permission tiers`
- **Files Modified**:
  - `src/shamu/agent/__init__.py`: Created agent package.
  - `src/shamu/agent/orchestrator.py`: Implemented `AgentOrchestrator` domain service for multi-turn execution and tool streaming.
  - `src/shamu/app.py`: Refactored `AgentWorker` to delegate turn execution to `AgentOrchestrator`.
  - `src/shamu/cli.py`: Refactored `ShamuREPL` and `--prompt` one-shot mode to delegate to `AgentOrchestrator`.
  - `src/shamu/types.py`: Centralized `PermissionTier` with canonical members and legacy backward-compatible aliases.
  - `src/shamu/security/firewall.py`: Separated `PolicyAuthorizer` from `ToolExecutor`.
  - `src/shamu/security/tool_registry.py`: Harmonized tool tier registration with central schema.
- **Tests Added**:
  - `tests/test_agent_orchestrator.py`: 10 comprehensive tests validating token streaming, tool dispatch, deduplication, error sanitization, and shared semantics across GUI, REPL, and CLI modes.

### 4. `b33ddb0` — `fix(phase-c4): sanitize approval modal HTML, update PyInstaller dual-target packaging, accelerate vector search, and enforce untrusted memory envelopes`
- **Files Modified**:
  - `src/shamu/ui/modal.py`: Escaped `tool_name` and `reason` with `html.escape(quote=True)`; set plain-text formatting.
  - `shamu.spec`: Configured dual-target packaging (`SHAMU.exe` and `shamu-cli.exe`); bundled Silero ONNX, PortAudio DLLs, PySide6 modern styles, and dynamic `win32ctypes` submodules.
  - `pyproject.toml`: Explicitly pinned `pywin32` and `pywin32-ctypes`.
  - `src/shamu/memory/sqlite_store.py`: Added `get_records_by_ids` batch retrieval; accelerated vector search with numpy dot products and `np.argpartition`.
  - `src/shamu/memory/hybrid.py`: Enveloped memories in `<retrieved_context integrity="untrusted">` with delimiter escaping and anti-injection instructions.
- **Tests Added**:
  - `tests/test_ui_modal.py`: 14 tests validating HTML escaping, XSS prevention, and CSS overlay blocking.
  - `tests/test_memory_injection.py`: 10 tests validating untrusted memory envelopes, breakout tag sanitization, and prompt isolation.
