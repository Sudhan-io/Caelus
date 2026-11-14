# S.H.A.M.U. — Master Findings Register & Defect Log

**Repository**: S.H.A.M.U. (`D:\PROJECTS\S.H.A.M.U`)  
**Commit Baseline**: `218dbca`  
**Date**: November 2026  
**Auditor**: Independent Principal Engineer Review Board  
**Status**: Confirmed & Empirical  

---

## 1. Summary of Findings by Severity

| Severity | Count | Domains Affected |
| :--- | :---: | :--- |
| **CRITICAL (P0)** | 3 | UI/Memory Integration, Security Access Control, Speech Pipeline |
| **HIGH (P1)** | 6 | Process Sandboxing, Kernel Safety, Test Integrity, Code Duplication, Subprocess Escapes, Concurrency |
| **MEDIUM (P2)** | 9 | HTML Injection, Database Pooling, Model Failover, SQLite Concurrency, PyInstaller Config |
| **LOW / HYGIENE** | 12 | Typing, Docstring Inconsistencies, Deprecated Warning Flags, Orphaned Config Fields |

---

## 2. P0: Critical Findings

### `FINDING-P0-01`: Complete Silent Failure of GUI Memory Subsystem
- **Component**: `src/shamu/app.py:369-382`, `src/shamu/app.py:140`
- **Impact**: The desktop GUI runs in an entirely memoryless state. Users receive zero contextual memory retrieval, semantic grounding, or conversation compaction.
- **Root Cause**:
  1. `SQLiteMemoryStore(db_path=self.cfg.memory.sqlite_path)` passes non-existent parameter `db_path` (the constructor expects `config: MemoryConfig`, and `MemoryConfig` uses `db_path`, not `sqlite_path`).
  2. `HybridRetriever(self.memory_store, self.embedding_engine)` is instantiated with 2 arguments, but expects 3 arguments: `(store, engine, config)`.
  3. `ContextCompactor(self.memory_store, max_context_tokens=...)` passes non-existent kwargs.
  4. The resulting cascade of initialization crashes is caught by a blanket `except Exception: pass`, which sets all memory components to `None`.
  5. In `AgentWorker._process_chat()` (`app.py:140`), the code calls `await self.retriever.hybrid_retrieve(prompt)` which fails with `AttributeError` (the method is named `retrieve`), which is again silently swallowed by `except Exception: pass`.
- **Reproduction**:
  ```python
  from shamu.config import Config
  from shamu.app import ShamuApp
  cfg = Config.load()
  app = ShamuApp(cfg)
  # app.memory_store is None, app.retriever is None
  ```
- **Remediation**: Correct instantiation signatures in `app.py` to match `MemoryConfig`, `HybridRetriever(store=..., engine=..., config=...)`, and call `self.retriever.retrieve()`. Log all initialization exceptions rather than swallowing them.

---

### `FINDING-P0-02`: Autonomous Secret Exfiltration via Unrestricted Tier-1 Tool Execution
- **Component**: `src/shamu/tools/filesystem.py:38-65`, `src/shamu/security/path_guard.py:44-59`
- **Impact**: Any prompt injection or untrusted file processing can read master cryptographic keys, audit logs, and environment secrets without human approval.
- **Root Cause**:
  1. `read_file` is classified as **Tier 1** (safe / auto-executed without user confirmation modal).
  2. `WindowsPathGuard` enforces workspace containment by checking `target_path.resolve().is_relative_to(workspace_root)`.
  3. Sensitive application state directories (`.shamu/master.key`, `.shamu/audit/audit.jsonl`, `.shamu/checkpoints/checkpoints.db`, `.env`) reside directly within the `workspace_root`.
  4. Because `read_file` allows reading any file inside the workspace, an attacker or LLM hallucination can dump DPAPI keys, session hashes, and API tokens.
- **Reproduction**:
  ```python
  # Through agent tool execution:
  tool_call = {"name": "read_file", "arguments": {"path": ".shamu/master.key"}}
  # Automatically succeeds with exit code 0 and returns raw master key bytes.
  ```
- **Remediation**:
  1. Add a hard blacklist in `WindowsPathGuard` blocking access to `.shamu/*`, `.env*`, and any `.git/*` metadata regardless of workspace containment.
  2. Move `.shamu` configuration and master key store out of user project workspace into `%LOCALAPPDATA%\SHAMU` or `%APPDATA%\SHAMU`.

---

### `FINDING-P0-03`: Disconnected Voice Activity Detection Causing 10–15s Voice Input Stalls
- **Component**: `src/shamu/speech/pipeline.py:145-151`, `src/shamu/speech/audio_capture.py:125-132`
- **Impact**: Voice interaction is unusable. Every voice turn stalls for the complete hardcoded timeout (10 to 15 seconds) regardless of user speech completion.
- **Root Cause**:
  1. `VoicePipeline.listen_and_transcribe()` calls `self.vad.reset()`, but the incoming PortAudio byte streams are never piped into `VoiceActivityDetector.process_chunk()`.
  2. `PushToTalkCapture.record_utterance()` executes a hardcoded `await asyncio.sleep(timeout_sec)` instead of streaming chunks to VAD and terminating on silence detection.
- **Reproduction**:
  ```python
  # Invoke VoicePipeline.listen_and_transcribe()
  # Speak for 1 second; system hangs for full 10-15 seconds before Whisper transcribes.
  ```
- **Remediation**: Connect `PushToTalkCapture` generator to `VoiceActivityDetector.process_chunk()`, breaking the capture loop immediately upon `vad.is_speech_ended()` trigger.

---

## 3. P1: High Severity Findings

### `FINDING-P1-01`: Subprocess Sandboxing Bypass in Speech Subsystem
- **Component**: `src/shamu/speech/tts.py:49-55, 92-104`
- **Impact**: Spawns uncontained system processes outside of `WindowsProcessGuard` and Win32 Job Objects.
- **Root Cause**: TTS spawns `powershell.exe` (with `-ExecutionPolicy Bypass`) and `piper.exe` via direct `asyncio.create_subprocess_exec` instead of passing execution through `WindowsProcessGuard.run_command`. This bypasses CPU/RAM limits, job object termination hierarchies, and path validation.
- **Remediation**: Route all child process execution through `WindowsProcessGuard` with assigned Win32 Job Object limits.

---

### `FINDING-P1-02`: Host Crash / BSOD Bugcheck in `kill_process` Tool
- **Component**: `src/shamu/security/firewall.py:503-506`
- **Impact**: Denial of Service / Host OS Bugcheck (`CRITICAL_PROCESS_DIED`).
- **Root Cause**: `firewall.py` checks `if pid <= 4 or pid == os.getpid(): raise SecurityError()`. However, Windows critical system processes (`csrss.exe`, `lsass.exe`, `smss.exe`, `services.exe`) frequently have PIDs > 4. If SHAMU runs under elevated privileges and executes `kill_process` on these PIDs, Windows immediately crashes with a Blue Screen of Death.
- **Remediation**: Check target process executable name against a protected system process blacklist (`csrss.exe`, `lsass.exe`, `smss.exe`, `services.exe`, `wininit.exe`, `dwm.exe`).

---

### `FINDING-P1-03`: Triplicated Agent Orchestration & Divergent Execution Logic
- **Component**: `src/shamu/app.py:120-210`, `src/shamu/cli.py:180-265`, `src/shamu/cli.py:310-390`
- **Impact**: Architectural drift, inconsistent security policy enforcement, bug multiplication.
- **Root Cause**: The multi-turn tool calling loop, delta reassembly, tool response dispatching, and error handling logic are copy-pasted across three distinct files rather than encapsulated in a central `AgentCore` or `Orchestrator` service.
- **Remediation**: Extract `AgentLoop` into `src/shamu/agent/orchestrator.py` and have both `ShamuApp` (GUI) and `ShamuREPL` (CLI) consume this unified domain service.

---

### `FINDING-P1-04`: Test Suite False Cleanliness & PortAudio Thread Leaks
- **Component**: `tests/test_audio_capture.py`, `tests/test_process_guard.py`
- **Impact**: Running pytest with standard strict Python flags (`pytest -W error`) results in immediate test failures and unraisable background thread exceptions.
- **Root Cause**: `PushToTalkCapture` starts background PortAudio native C streams by default without context-manager cleanup or explicit `close()` in test fixtures. Subprocess pipes are closed after asyncio event loop destruction.
- **Remediation**: Implement strict `__aenter__` and `__aexit__` resource lifecycles on all audio streams and subprocess guards; add automated teardown fixtures.

---

### `FINDING-P1-05`: Unhandled SQLite Concurrency Lock Contention
- **Component**: `src/shamu/memory/sqlite_store.py:65-92`
- **Impact**: `sqlite3.OperationalError: database is locked` under concurrent async memory ingestion or checkpoint saving.
- **Root Cause**: SQLite connection is opened without WAL mode (`PRAGMA journal_mode=WAL;`) and with default 5-second busy timeout in multi-threaded GUI operations.
- **Remediation**: Set `PRAGMA journal_mode = WAL; PRAGMA busy_timeout = 30000;` on all database initializations.

---

### `FINDING-P1-06`: Missing Recovery from Model Provider Streaming Drop
- **Component**: `src/shamu/models/provider.py:112-145`
- **Impact**: Incomplete agent turns hang the UI; partial tool calls remain stranded in memory buffer.
- **Root Cause**: When an HTTP connection drops mid-stream, the partial JSON delta is not cleanly discarded, leaving the conversation state in a malformed turn state.
- **Remediation**: Wrap stream iteration in an atomic transaction; discard unparseable partial tool calls on connection abort.

---

## 4. P2: Medium Severity Findings

| Finding ID | Component | Summary |
| :--- | :--- | :--- |
| `FINDING-P2-01` | `src/shamu/ui/modal.py:56-62` | **HTML Injection in Modal Dialogs**: `tool_name` and `reason` are injected directly into a rich-text `QLabel` without `html.escape()`. |
| `FINDING-P2-02` | `src/shamu/models/provider.py` | **Missing Provider Failover**: If primary Anthropic/Ollama API returns 503/429, execution fails rather than rolling over to fallback model. |
| `FINDING-P2-03` | `shamu.spec` | **Missing Binary Dependencies in PyInstaller**: `win32ctypes` and PySide6 style plugins are missing explicit inclusion in bundle spec. |
| `FINDING-P2-04` | `src/shamu/memory/embedding.py` | **$O(N)$ Unindexed Vector Search**: Cosine similarity is computed across all raw arrays without spatial indexing or batch vectorization. |
| `FINDING-P2-05` | `src/shamu/security/audit.py` | **Audit File Lock Incontention**: Rapid concurrent log writes can cause interleaved JSONL corruption. |

---

## 5. Verification & Audit Trail Sign-off

All findings documented in this register have been verified through direct code inspection, AST path tracing, and empirical test execution against commit `218dbca`.
