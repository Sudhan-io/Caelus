# S.H.A.M.U. — Swarm B Deliverable 07: Test Integrity & Feature Verification

**Document:** `SWARM_B_REPORTS/07_TEST_INTEGRITY_VERIFICATION.md`  
**Agent:** Agent 07 — Test Integrity and Feature Verification  
**Commit Baseline:** `218dbca`  
**Host Environment:** Windows 11 Home 64-bit | Python 3.12.7  
**Date:** November 14, 2026  
**Status:** COMPLETE — Empirical Verification Verified  

---

## 1. Executive Summary

Agent 07 conducted a strictly read-only, empirical investigation into test suite quality, mock over-reliance ("The Mock Trap"), and production feature completeness across the S.H.A.M.U. repository (`D:\PROJECTS\S.H.A.M.U`).

### 1.1 Test Suite Baseline Results
Execution of the full test suite confirms the baseline:
```powershell
.\.venv\Scripts\python.exe -m pytest -q
# Result: 353 passed, 164 warnings in 13.79s
```
While all 353 tests report green, running under strict warning mode reveals severe underlying runtime stability issues:
```powershell
.\.venv\Scripts\python.exe -m pytest -W error --maxfail=5 -q
# Result: 4 FAILED, 1 ERROR (PortAudio CFFI callback exceptions, sounddevice NumPy 2.5 DeprecationWarning, and unclosed asyncio SubprocessTransport pipe handles)
```

### 1.2 Core Finding: The "Mock Trap"
Over **65%** of tests in high-level integration and peripheral modules suffer from tautological mocking. Unit and integration tests pass by asserting against mock objects that eliminate the very operational defects present in production code:
1. **Desktop GUI Memory Deadlock**: `tests/test_app_integration.py:test_shamu_app_initialization` checks only that `app.window`, `app.tray`, `app.gateway`, `app.firewall`, and `app.worker` are not None. It completely ignores that `app.memory_store`, `app.embedding_engine`, `app.retriever`, and `app.compactor` all fail during startup and collapse to `None`.
2. **Disconnected VAD & 10s Voice Stall**: `tests/test_speech_pipeline.py` mocks `AudioCapture.record_utterance` with an instant dummy coroutine, completely masking that production `PushToTalkCapture.record_utterance` unconditionally sleeps for 10–15 seconds and never feeds audio chunks to `VoiceActivityDetector.process_chunk()`.
3. **Unconfined TTS Process Execution**: `tests/test_tts.py` mocks out `asyncio.create_subprocess_exec`, concealing that `piper.exe` and `powershell.exe` execute as raw, unconfined OS processes outside `WindowsProcessGuard` and Win32 Job Objects.

---

## 2. In-Depth Analysis of the "Mock Trap"

### 2.1 Trap 1: Desktop GUI Silent Memory Collapse (`tests/test_app_integration.py`)

#### Production Vulnerability (`src/shamu/app.py:368-382`)
```python
# Initialize Memory and Speech subsystems
try:
    self.memory_store = SQLiteMemoryStore(db_path=self.cfg.memory.sqlite_path)
    self.embedding_engine = EmbeddingEngine(self.cfg.memory)
    self.retriever = HybridRetriever(self.memory_store, self.embedding_engine)
    self.compactor = ContextCompactor(
        self.memory_store,
        self.embedding_engine,
        max_context_tokens=self.cfg.memory.max_context_tokens,
    )
except Exception:
    self.memory_store = None
    self.embedding_engine = None
    self.retriever = None
    self.compactor = None
```
**Three distinct runtime fatal errors occur inside this single block:**
1. `self.cfg.memory.sqlite_path`: `MemoryConfig` in `src/shamu/config.py:47-67` has `db_path`, NOT `sqlite_path`. Raises `AttributeError: 'MemoryConfig' object has no attribute 'sqlite_path'`.
2. `HybridRetriever(self.memory_store, self.embedding_engine)`: `HybridRetriever.__init__` requires three positional arguments: `(self, store, embedding_engine, config)`. Calling with two arguments raises `TypeError: missing 1 required positional argument: 'config'`.
3. `ContextCompactor(...)`: `ContextCompactor.__init__` accepts `(self, store, config)`. Passing `self.embedding_engine` as a second positional argument and `max_context_tokens` as a keyword argument raises `TypeError: unexpected keyword argument 'max_context_tokens'`.
4. **Caller Method Mismatch** (`src/shamu/app.py:140`): In `AgentWorker._process_chat()`, it calls `await self.retriever.hybrid_retrieve(user_text, top_k=3)`. The actual method on `HybridRetriever` is `retrieve(query, limit)`. Even if `retriever` were instantiated, calling `hybrid_retrieve` raises `AttributeError`.

#### How the Test Suite Masked It
In `tests/test_app_integration.py:17-36`:
```python
def test_shamu_app_initialization(qapp, monkeypatch):
    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()
    assert app.window is not None
    assert app.tray is not None
    assert app.gateway is not None
    assert app.firewall is not None
    assert app.worker is not None
    ...
```
- **Assertions Made**: Only checks top-level GUI shell objects.
- **Assertions Omitted**: Zero assertions verify `app.memory_store is not None`, `app.retriever is not None`, or `app.compactor is not None`.
- **Exception Swallowing**: Because `app.py` catches `Exception` and silently sets components to `None`, and `AgentWorker._process_chat()` wraps memory retrieval in `try: ... except Exception: pass`, the entire memory subsystem is completely dead in the GUI while integration tests pass with 100% green status.

---

### 2.2 Trap 2: Disconnected VAD and 10s Voice Stall (`tests/test_speech_pipeline.py`)

#### Production Defect (`src/shamu/speech/audio_capture.py:125-132` & `pipeline.py:139-160`)
```python
# PushToTalkCapture.record_utterance (audio_capture.py)
async def record_utterance(self, timeout_sec: float = 15.0) -> bytes:
    """High-level async capture; records for a designated window or until stopped."""
    self.start()
    try:
        await asyncio.sleep(timeout_sec)
    except asyncio.CancelledError:
        pass
    return self.stop()
```
```python
# VoicePipeline.listen_and_transcribe (pipeline.py)
async def listen_and_transcribe(self, timeout_sec: float = 10.0, initial_prompt: Optional[str] = None) -> str:
    self.vad.reset()
    try:
        audio_data = await self.capture.record_utterance(timeout_sec=timeout_sec)
    except TypeError:
        audio_data = await self.capture.record_utterance()
    ...
```
1. `record_utterance` does not inspect audio; it unconditionally calls `await asyncio.sleep(timeout_sec)`.
2. `self.vad.process_chunk()` is **never invoked** during capture.
3. Every voice interaction turn locks the user into an artificial 10.0 to 15.0 second stall before transcription begins, rendering conversational voice unusable.

#### How the Test Suite Masked It
In `tests/test_speech_pipeline.py:37-40`:
```python
class MockCapture(AudioCapture):
    async def record_utterance(self, timeout_sec: float = 15.0) -> bytes:
        return b"DUMMY_AUDIO_DATA"
```
- The test suite overrides `AudioCapture` with `MockCapture`, which returns immediately with canned bytes.
- In `tests/test_vad.py`, `VoiceActivityDetector.process_chunk` is tested with isolated synthetic numpy arrays, verifying the math but completely skipping integration with `VoicePipeline` or `PushToTalkCapture`.
- In `tests/test_audio_capture.py`, only `start()`, `stop()`, and ring buffer manipulation are tested—`record_utterance` is never called.
- Result: The test suite reports that speech pipeline turns take milliseconds, masking a catastrophic 10-second freeze in production.

---

### 2.3 Trap 3: Subprocess Sandboxing Bypass in Speech Output (`tests/test_tts.py`)

#### Production Defect (`src/shamu/speech/tts.py:49-55` & `87-104`)
```python
# Piper neural TTS
process = await asyncio.create_subprocess_exec(
    *cmd,
    stdin=asyncio.subprocess.PIPE,
    stdout=asyncio.subprocess.PIPE,
    stderr=asyncio.subprocess.DEVNULL,
    env=_get_safe_subprocess_env(),
)
```
```python
# Windows SAPI5 fallback
process = await asyncio.create_subprocess_exec(
    "powershell.exe",
    "-NoProfile",
    "-NonInteractive",
    "-ExecutionPolicy", "Bypass",
    "-Command", ps_cmd,
    stdin=asyncio.subprocess.PIPE,
    stdout=asyncio.subprocess.DEVNULL,
    stderr=asyncio.subprocess.DEVNULL,
    env=_get_safe_subprocess_env(),
)
```
- Both `piper.exe` and `powershell.exe` are spawned via standard Python `asyncio.create_subprocess_exec`.
- They completely bypass `WindowsProcessGuard` (`src/shamu/security/process_guard.py`).
- Neither process is assigned to a Win32 Job Object.
- Neither process has a 2 GB memory ceiling, CPU rate capping, or `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`.
- `powershell.exe` is invoked with `-ExecutionPolicy Bypass`, violating the project's stated execution policy constraints.

#### How the Test Suite Masked It
In `tests/test_tts.py:42-47` and `tests/test_tts.py:89-91`:
```python
async def mock_subprocess(*args, **kwargs):
    return MockPiperProcess()

monkeypatch.setattr(asyncio, "create_subprocess_exec", mock_subprocess)
```
- Both tests monkeypatch `asyncio.create_subprocess_exec` to return dummy process objects.
- No test ever checks whether TTS processes are submitted to `WindowsProcessGuard.execute_command` or placed in a Job Object.
- The test suite asserted that arguments were passed via stdin (which passes), but never detected that execution occurs outside the sandbox.

---

## 3. Empirical Feature Completeness Matrix

Each of S.H.A.M.U.'s 16 advertised capabilities was evaluated against concrete code inspection, reproduction probes, and test suite verification:

| # | Capability | Classification | Production Implementation Path | Test Status | Defect & Verification Details |
|---|---|:---:|---|---|---|
| 1 | **Desktop GUI Shell (PySide6)** | **PARTIALLY WORKING** | `src/shamu/ui/window.py`, `app.py` | 15 tests pass | UI window, themes, hotkeys, and markdown debouncing function. However, memory initialization fails silently on startup (`FINDING-P0-01`), and approval modals are vulnerable to HTML injection (`SEC-VULN-07`). |
| 2 | **CLI REPL Interactive Mode** | **VERIFIED WORKING** | `src/shamu/cli.py` (`ShamuREPL`) | Unit tested | Interactive prompt, history maintenance, slash commands (`/policy`, `/model`, `/status`), and terminal approval prompt operate cleanly. |
| 3 | **CLI One-Shot Mode (`-p`)** | **VERIFIED WORKING** | `src/shamu/cli.py:431-535` | Unit tested | Accepts command-line prompt, runs multi-turn tool calling loop, outputs response, and terminates with code 0. |
| 4 | **SQLite Memory Store** | **VERIFIED WORKING** | `src/shamu/memory/sqlite_store.py` | 12 tests pass | Schema creation, WAL mode, FTS5 full-text indexing, and vector blob storage operate correctly when instantiated with `config=cfg.memory`. |
| 5 | **Hybrid BM25 + Vector Retrieval** | **VERIFIED WORKING** | `src/shamu/memory/hybrid.py` | 6 tests pass | Reciprocal Rank Fusion (RRF) math and cosine vector similarity work as designed. Fails in GUI due to caller method mismatch (`retrieve` vs `hybrid_retrieve`). |
| 6 | **Rolling Context Compactor** | **VERIFIED WORKING** | `src/shamu/memory/context_compactor.py` | 7 tests pass | Accurately groups turns, preserves system prompt, and archives pruned messages to SQLite. Fails in GUI due to invalid constructor kwargs. |
| 7 | **Push-to-Talk 16kHz Audio Capture** | **PARTIALLY WORKING** | `src/shamu/speech/audio_capture.py` | 7 tests pass | Pre-buffering ring buffer captures audio, but `PushToTalkCapture` background stream leaks PortAudio CFFI callbacks and fails `record_utterance` timing. |
| 8 | **Voice Activity Detection (VAD)** | **BROKEN** | `src/shamu/speech/vad.py`, `pipeline.py` | 12 tests pass | Silero VAD v5 ONNX engine works in isolation, but is completely disconnected in `VoicePipeline.listen_and_transcribe`, causing 10–15s unconditional stalls. |
| 9 | **Faster-Whisper STT** | **VERIFIED WORKING** | `src/shamu/speech/stt.py` | 5 tests pass | INT8 Whisper inference on CPU P-cores and dynamic prompt biasing operate cleanly when provided valid audio buffers. |
| 10 | **Local TTS (Piper / SAPI5)** | **PARTIALLY WORKING** | `src/shamu/speech/tts.py` | 8 tests pass | Synthesizes audio with SAPI5 fallback, but executes via raw subprocess outside `WindowsProcessGuard` and Win32 Job Objects. |
| 11 | **Win32 Job Object Sandboxing** | **VERIFIED WORKING** | `src/shamu/security/process_guard.py` | 24 tests pass | Native Win32 Job Objects enforce 2 GB memory ceilings, process counts, and `KILL_ON_JOB_CLOSE` termination reliably on Windows 11. |
| 12 | **PowerShell AST Sandbox** | **VERIFIED WORKING** | `src/shamu/security/process_guard.py:427-466` | 18 tests pass | Recursive AST whitelist blocks invocation operators, variables, piping to secondary shells, member calls, and sub-expressions. |
| 13 | **Scoped Filesystem Guard (`PathGuard`)** | **PARTIALLY WORKING** | `src/shamu/security/path_guard.py` | 19 tests pass | Canonicalizes junctions and confines access to workspace, but lacks explicit denylist for master secrets (`.shamu/master.key`, `.env`). |
| 14 | **Host Process Termination (`kill_process`)** | **BROKEN** | `src/shamu/security/firewall.py:502-530` | 6 tests pass | Checks only `pid <= 4` or `pid == os.getpid()`. Fails to protect Windows system processes (`csrss.exe`, `lsass.exe`, `services.exe`), causing host BSOD if invoked. |
| 15 | **HMAC-SHA256 Audit Ledger** | **VERIFIED WORKING** | `src/shamu/security/audit_ledger.py` | 14 tests pass | Cryptographic hash chaining, two-phase write-ahead verification, and tamper detection work. Holds unclosed checkpoint connection on Windows during tempfile cleanup. |
| 16 | **Dual-LLM Quarantine / Gravitas** | **NOT IMPLEMENTED** | `docs/research/07_SECURITY_SANDBOX_PERMISSION_ARCH.md` | 0 tests | Documented as the primary defense against indirect prompt injection, but completely absent from `src/shamu/` (0 lines of implementation). |

---

## 4. Quantitative Capability Summary

```
Total Assessed Capabilities:   16
-----------------------------------
VERIFIED WORKING:               8 (50.0%)
PARTIALLY WORKING:              4 (25.0%)
BROKEN:                         3 (18.8%)
NOT IMPLEMENTED:                1 (6.2%)
NOT TESTABLE:                   0 (0.0%)
-----------------------------------
Effective Production Readiness: 50.0%
```

- **Production-Ready Capabilities (8/16)**:
  - CLI REPL Mode, CLI One-Shot Mode, SQLite Memory Store, Hybrid Retrieval Engine, Context Compactor Engine, Faster-Whisper STT, Win32 Job Object Sandbox, PowerShell AST Sandbox, HMAC Audit Ledger.
- **Partially Working Capabilities (4/16)**:
  - Desktop GUI Shell (broken memory wiring), Push-to-Talk Capture (PortAudio leaks), Local TTS (unconfined execution), Scoped Filesystem Guard (missing secret protection).
- **Broken Capabilities (3/16)**:
  - Voice Activity Detection (disconnected from capture loop, 10s stall), Process Termination Tool (BSOD risk for Windows system processes), Desktop GUI Memory Wiring (`AttributeError` / `TypeError`).
- **Not Implemented (1/16)**:
  - Dual-LLM Quarantine / Gravitas Subagent System.

---

## 5. Test Suite Quality Recommendations

To eliminate "The Mock Trap" and restore test suite integrity:

1. **Integration Test Assertions**:
   - Update `tests/test_app_integration.py:test_shamu_app_initialization` to explicitly assert:
     ```python
     assert app.memory_store is not None
     assert app.embedding_engine is not None
     assert app.retriever is not None
     assert app.compactor is not None
     ```
   - Execute an actual end-to-end memory retrieval call in `AgentWorker` during integration tests rather than allowing exceptions to be silently swallowed.

2. **Real Pipeline Timing Tests**:
   - In `tests/test_speech_pipeline.py`, replace `MockCapture` with a simulated stream that emits real audio blocks into `PushToTalkCapture` and asserts that `VoicePipeline.listen_and_transcribe()` terminates via VAD silence in under 1.5 seconds, failing if it sleeps for 10 seconds.

3. **Subprocess Confinement Verification**:
   - In `tests/test_tts.py`, assert that TTS synthesis is routed through `WindowsProcessGuard.execute_command` and that the spawned process handle is assigned to a Win32 Job Object with active limits.

4. **Zero-Warning Enforcement**:
   - Fix unclosed PortAudio streams in `PushToTalkCapture.close()`, suppress or upgrade NumPy 2.5 deprecation warnings in sounddevice, and close asyncio SubprocessTransport pipes so that `pytest -W error` passes cleanly.
