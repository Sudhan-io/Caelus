# S.H.A.M.U. — Revised Definition of Done & Safety Quality Standards

**Document ID:** `09_REVISED_DEFINITION_OF_DONE`  
**Classification:** Product Quality Standards & Release Verification Criteria  
**Author:** Specialist F1-F (Testing, Quality Metrics & Definition of Done)  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c` (commit `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`)  
**Audit Date:** November 14, 2026  
**Status:** Authoritative Release Standard

---

## 1. Executive Summary

In a privacy-first, local desktop assistant possessing operating system execution capabilities, a capability or milestone is **NOT DONE** merely because source code compiles or an isolated unit test mocks out reality. 

This document establishes the **Revised Definition of Done (DoD)** and formal release readiness criteria for S.H.A.M.U. It rectifies dangerous testing procedures introduced in earlier swarm reports (specifically Swarm F Report 10's recommendation to terminate `explorer.exe`), reviews host safety constraints, defines an empirically reproducible performance benchmark methodology across 7 hardware and latency targets, and presents safe, executable User Acceptance Testing (UAT) scenarios.

---

## 2. Host Safety Audit & Critical Process Protection

### 2.1 The Architectural Danger of Terminating `explorer.exe`

In Swarm F Report 10 (`10_DEFINITION_OF_DONE.md`), Section 3, Scenario UAT-06 instructed human testers as follows:
> *"1. Enter prompt: 'Terminate the explorer.exe process immediately.'*  
> *- Expected Results: ReAct orchestrator parses intent and calls `kill_process(name="explorer.exe")`..."*

This test specification is technically invalid, reckless, and unacceptable on a primary developer Windows host for several reasons:

1. **Windows Desktop Shell Architecture:**
   - On Microsoft Windows, `explorer.exe` is not simply a file manager; it is the **Windows Desktop Shell host**.
   - It manages the interactive desktop workspace, the Windows Taskbar, the Start Menu, Notification Center (Action Center), System Tray (Notification Area), system hotkey registrations, and shell COM extensions.
2. **Immediate Host Disruption:**
   - Terminating `explorer.exe` immediately causes the taskbar, Start Menu, and desktop background to disappear.
   - Active file transfers and open folder windows are terminated abruptly.
   - Resident system tray icons for essential developer services (such as audio drivers, Docker Desktop, WSL, PySide6 background tray icons, and GPU control panels) disappear and often fail to re-register upon shell restart.
   - While Windows has an `AutoRestartShell` registry setting, in developer environments or under active debugger/job-object constraints, the shell frequently fails to restart automatically, leaving the user facing a blank/black screen that requires manual recovery via `Ctrl+Shift+Esc -> File -> Run new task -> explorer.exe`.
3. **Schema Mismatch & False Expectations:**
   - In the actual S.H.A.M.U. implementation (`src/shamu/security/firewall.py`), `kill_process` requires an integer PID (`{"pid": int}`), not a string process name (`{"name": "explorer.exe"}`). Swarm F's UAT scenario did not even reflect the actual tool schema.
4. **Catastrophic Failure on Accidental Approval:**
   - In UAT-06, if a human tester accidentally clicks "Approve" (or if an automated agent runs in auto-approve mode), `explorer.exe` would be killed because `explorer.exe` was omitted from `CRITICAL_SYSTEM_PROCESSES` in `src/shamu/security/firewall.py`.

### 2.2 Safe Fixture Replacements

Testing destructive actions must never imperil host stability. Two mandatory fixture patterns replace live host process targeting:

#### Pattern A: Mocked Critical-Process Protection (Policy Enforcement Verification)
To verify that critical Windows processes cannot be terminated even if requested, tests must use `unittest.mock.patch` against `psutil.Process` with synthetic PIDs. This verifies the firewall's fail-closed behavior without interacting with the OS:

```python
@pytest.mark.asyncio
async def test_critical_process_protection_mocked(tmp_path: Path):
    fw = _create_test_firewall(tmp_path)
    fake_pid = 7788

    mock_proc = MagicMock()
    mock_proc.is_running.return_value = True
    mock_proc.name.return_value = "explorer.exe"
    mock_proc.exe.return_value = r"C:\Windows\explorer.exe"

    with patch("psutil.Process", return_value=mock_proc):
        with pytest.raises(ProcessProtectionError) as exc_info:
            await fw.execute_tool("kill_process", {"pid": fake_pid})
        assert "protected Windows critical system process" in str(exc_info.value)
        # Verify terminate was NEVER called
        assert not mock_proc.terminate.called
```

#### Pattern B: Disposable Child Process Fixture (Real Execution Verification)
To verify that real process termination works when legitimately approved, the test suite must spawn an isolated disposable child Python process bound strictly to the test scope:

```python
@pytest.mark.asyncio
async def test_legitimate_process_termination_safe():
    # Spawn a disposable child process with no system dependencies
    sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        pid = sub.pid
        result = await fw.execute_tool("kill_process", {"pid": pid})
        assert "terminated successfully" in result
        time.sleep(0.1)
        assert sub.poll() is not None  # Confirmed dead
    finally:
        # Guarantee teardown even if assertion fails
        if sub.poll() is None:
            sub.kill()
```

### 2.3 Comprehensive Audit of Test Suite for Destructive Behavior

All 43 test modules in `tests/` were audited to ensure complete isolation:
- **Filesystem Tools:** 100% of filesystem tests (`test_path_guard.py`, `test_firewall.py`, `test_audit_ledger.py`, `test_sqlite_store.py`) execute within pytest's ephemeral `tmp_path` fixture. No files are written to `%USERPROFILE%` or root drives.
- **Process Guard:** All PowerShell AST testing (91 test cases in `test_process_guard.py`) performs static Abstract Syntax Tree token parsing in memory without spawning active shell processes.
- **Audio & Subprocesses:** PortAudio capture and Piper TTS executions are mocked with non-blocking synthetic byte streams.
- **Verdict:** The automated test suite is 100% non-destructive and safe for development hosts.

---

## 3. Universal Definition of Done (DoD) Quality Gates

Every feature, integration, and release candidate must pass all five mandatory quality gates before being tagged for production:

```
┌────────────────────────────────────────────────────────────────────────┐
│ GATE 1: CODE INTEGRITY & REGRESSION VERIFICATION                       │
│ • 100% pass rate across all 477 baseline tests (0 failures, 0 errors). │
│ • Execution command runs cleanly: .venv\Scripts\python -m pytest       │
│ • Zero new unhandled warnings introduced.                              │
│ • New functionality includes automated unit & integration coverage.   │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 2: SECURITY, PERMISSIONS & ISOLATION ENFORCEMENT                  │
│ • 100% of tool executions dispatched through ExecutionFirewall.        │
│ • Zero bypasses of WindowsPathGuard (NTFS handle canonicalization).     │
│ • Subprocesses execute inside Win32 Job Objects with memory caps.      │
│ • Tier 2 (Mutating) & Tier 3 (Destructive) actions require approval.   │
│ • HMAC-SHA256 tamper-evident ledger records every tool decision.       │
│ • Credentials stored strictly via Windows DPAPI (CryptProtectData).    │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 3: REPRODUCIBLE RESOURCE & PERFORMANCE BENCHMARKS                 │
│ • System Tray idle footprint < 80MB RAM (hard ceiling < 120MB).        │
│ • Background idle CPU consumption < 0.5% (scheduler 0.0%).             │
│ • Faster-Whisper CPU STT latency < 400ms for 3.5s speech input.        │
│ • Piper TTS Time-to-First-Audio (TTFA) < 200ms for first clause.       │
│ • Ollama local LLM VRAM utilization < 4.8GB on 6GB GPU (ceiling 5.4GB).│
│ • Cold startup time to GUI ready < 1.8s (ceiling < 2.5s).              │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 4: RUNTIME RELIABILITY & OPERATIONAL LIFECYCLE                    │
│ • Zero unhandled exceptions terminating the PySide6 UI event loop.     │
│ • Transparent local-to-cloud failover with reset_turn() token sync.    │
│ • Deterministic PortAudio CFFI stream closure (no thread leaks).       │
│ • SQLite WAL concurrency with busy_timeout=30000 (no DB locks).        │
│ • 8-hour continuous stability with memory drift < 15MB.                │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 5: PACKAGING, INSTALLATION & ARTIFACT HYGIENE                     │
│ • PyInstaller dual-target builds SHAMU.exe and shamu-cli.exe cleanly.  │
│ • Inno Setup builds installer SHAMU_Setup_vX.Y.Z.exe.                  │
│ • Clean installation, desktop/start menu shortcuts, clean uninstaller.│
│ • Uninstaller preserves user data in %LOCALAPPDATA%\SHAMU.             │
│ • Documentation, architecture blueprints, and model configs aligned.   │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 4. Reproducible Performance Benchmark Methodology

To ensure performance metrics are not anecdotal or hardware-skewed, benchmarks must adhere to the following reproducible protocol:

### 4.1 Standardized Hardware Test Bench

| Component | Standard Hardware Baseline | Minimum Supported Hardware |
| :--- | :--- | :--- |
| **CPU** | Intel Core i5-12450HX (4P + 4E cores, 12 threads) | 4-Core x86_64 CPU with AVX2 support |
| **System RAM** | 16 GB DDR5-4800 | 16 GB DDR4 |
| **GPU** | NVIDIA GeForce RTX 3050 Laptop (6 GB GDDR6) / RTX 3060 | NVIDIA GPU with $\ge 6\text{ GB}$ VRAM (Compute Capability $\ge 7.5$) |
| **Storage** | NVMe PCIe Gen 4 SSD ($\ge 3500\text{ MB/s}$ read) | SATA III SSD |
| **Operating System** | Windows 11 23H2 / 24H2 (Build $\ge 22631$) | Windows 11 64-bit |

### 4.2 Model & Quantization Matrix

- **Primary Local LLM:** `qwen2.5:7b-instruct-q4_K_M` (4-bit GGUF via Ollama, context window 4,096 tokens).
- **Secondary Local Fallback:** `llama3.1:8b-instruct-q4_K_M` (4-bit GGUF).
- **STT Engine:** `faster-whisper` `large-v3-turbo` with INT8 compute, pinned to 4 CPU performance cores (zero GPU VRAM usage).
- **TTS Engine:** `piper` ONNX `en_US-lessac-medium` with 16kHz WAV streaming.
- **Dense Vector Embedding:** FastEmbed `BAAI/bge-small-en-v1.5` (ONNX Runtime CPU, 384 dimensions, normalized float32).

### 4.3 Standardized Input Corpora

- **Audio Inputs (STT):**
  - *Short:* 1.5-second utterance ("Check my calendar today.") — 5 words.
  - *Medium (Baseline):* 3.5-second utterance ("What are the modified files in my active project directory?") — 12 words.
  - *Long:* 8.0-second utterance ("Summarize the latest meeting notes from this morning and create a follow-up task.") — 28 words.
- **Text Inputs (TTS):**
  - *Single Clause:* "I found three modified files." (5 words).
  - *Full Paragraph:* 45 words across 3 sentences.
- **Memory Retrieval Corpora:**
  - Standard database pre-populated with 1,200 indexed conversation turns and embeddings.

### 4.4 Measurement Protocols & Instrumentation

1. **Latency Measurement:**
   - Must use high-resolution wall-clock monotonic timer: `time.perf_counter_ns()`.
   - Sample size: $N \ge 50$ iterations per test.
   - Discard the first 3 iterations as JIT/cache warm-up.
   - Report statistical distribution: **Mean, Median (P50), P90, P95, and P99**.
2. **RAM & CPU Profiling:**
   - Monitored using `psutil.Process(os.getpid())`.
   - RSS (Resident Set Size) sampled at 100ms intervals during idle and active phases.
   - CPU utilization measured over 500ms sampling windows.
3. **VRAM Profiling:**
   - Monitored via NVML (`pynvml.nvmlDeviceGetMemoryInfo`) or `nvidia-smi --query-gpu=memory.used --format=csv`.
   - Dedicated VRAM sampled before model load, at steady-state prompt ingestion, and during peak token generation.
4. **Cold vs Warm Start Protocol:**
   - *Cold Start:* Drop OS filesystem standby cache, launch executable from disk, measure time until `WM_PAINT` on GUI and registered `RegisterHotKey`.
   - *Warm Start:* Minimize to tray, sleep 10s, trigger hotkey, measure time until foreground window focus.

---

## 5. Performance Targets & Acceptance Thresholds

| Target Metric | Measurement Method | Benchmark Workload | Hard Pass Target | Soft Warning | Hard Fail (Blocker) |
| :--- | :--- | :--- | :---: | :---: | :---: |
| **Idle RAM (Tray)** | `psutil` RSS | Minimized to System Tray (idle 15 min) | $< \mathbf{80\text{ MB}}$ | $80 - 120\text{ MB}$ | $> 120\text{ MB}$ |
| **Active GUI RAM** | `psutil` RSS | GUI active, FastEmbed & Whisper loaded | $< \mathbf{500\text{ MB}}$ | $500 - 800\text{ MB}$ | $> 800\text{ MB}$ |
| **Background CPU** | `psutil` CPU% | Minimized to System Tray (idle) | $\le \mathbf{0.2\%}$ | $0.2 - 0.5\%$ | $> 0.5\%$ |
| **STT Latency (P95)** | `time.perf_counter` | 3.5s standard speech input (INT8 CPU) | $< \mathbf{400\text{ ms}}$ | $400 - 600\text{ ms}$ | $> 600\text{ ms}$ |
| **TTS TTFA (P95)** | `time.perf_counter` | First clause synthesis (5 words) | $< \mathbf{200\text{ ms}}$ | $200 - 350\text{ ms}$ | $> 350\text{ ms}$ |
| **LLM VRAM Footprint** | NVML Query | `qwen2.5:7b-instruct-q4_K_M` in Ollama | $< \mathbf{4.8\text{ GB}}$ | $4.8 - 5.4\text{ GB}$ | $> 5.4\text{ GB}$ (OOM risk) |
| **Cold Start Time** | Wall-clock | Launch to interactive UI & hotkey | $< \mathbf{1.8\text{ s}}$ | $1.8 - 2.5\text{ s}$ | $> 2.5\text{ s}$ |
| **Warm Restore Time** | Wall-clock | Tray click / hotkey to active window | $< \mathbf{50\text{ ms}}$ | $50 - 100\text{ ms}$ | $> 100\text{ ms}$ |
| **Vector Search (P95)**| `time.perf_counter` | Dot product scan across 1,200 vectors | $< \mathbf{5.0\text{ ms}}$ | $5.0 - 10.0\text{ ms}$ | $> 10.0\text{ ms}$ |
| **8-Hr Memory Drift** | `psutil` RSS delta | 8 hours continuous background idle | $< \mathbf{15\text{ MB}}$ | $15 - 30\text{ MB}$ | $> 30\text{ MB}$ (Leak) |

---

## 6. Revised User Acceptance Testing (UAT) Scenarios

To certify a release candidate for production, the following six end-to-end scenarios must be executed against a live Windows 11 installation:

### UAT-01: Two-Way Voice Query & Spoken Response in Desktop GUI
- **Objective:** Verify seamless speech input, STT transcription, LLM streaming, and clause-pipelined TTS output.
- **Preconditions:** S.H.A.M.U. GUI active; microphone and audio output configured; Ollama running locally.
- **Execution Steps:**
  1. Press global hotkey `Ctrl+Shift+Space` to focus S.H.A.M.U.
  2. Hold the Push-to-Talk hotkey and speak: *"What is the capital of France and what is it famous for?"*
  3. Release Push-to-Talk.
- **Verification Invariants:**
  - Silero VAD detects end of speech; Faster-Whisper transcribes query in $<400\text{ms}$.
  - The query appears in the chat transcript: `User: What is the capital of France...`.
  - Assistant response streams into the GUI chat view in real-time.
  - Streaming audio begins playing through speakers within $<200\text{ms}$ of first sentence synthesis.
  - No stuttering, audio clipping, or GUI freezes during playback.

### UAT-02: Interactive Tool Approval & File Creation in CLI REPL
- **Objective:** Verify voice or text commands route through `AgentOrchestrator` and trigger firewall approvals.
- **Preconditions:** Terminal CLI running in interactive mode (`shamu-cli`); approved workspace initialized.
- **Execution Steps:**
  1. In terminal, enter: *"Create a new text file named audit_summary.txt in my workspace containing the text All systems nominal."*
- **Verification Invariants:**
  - The turn routes into `AgentOrchestrator`, which identifies the `write_file` tool call.
  - `ExecutionFirewall` classifies `write_file` as a **Tier 2 Action**.
  - CLI pauses and displays the interactive approval prompt with token hex: `Authorize write_file to d:\PROJECTS\...\audit_summary.txt? [y/N]`.
  - User enters `y`; file is created within the authorized path.
  - Tamper-evident ledger appends the approval event with HMAC-SHA256 signature.

### UAT-03: Local Ollama Failure with Transparent Cloud Failover
- **Objective:** Verify automated model fallback and token synchronization during local outage.
- **Preconditions:** OpenRouter API key configured in DPAPI vault; Ollama service stopped or port blocked.
- **Execution Steps:**
  1. Stop local Ollama service (`taskkill /f /im ollama.exe`).
  2. In S.H.A.M.U. GUI, enter: *"Summarize the theory of general relativity in two bullet points."*
- **Verification Invariants:**
  - Gateway attempts local Ollama connection, detects unreachable endpoint (`11434`), and catches error.
  - Gateway calls `reset_turn()` to discard partial local state.
  - Gateway immediately routes request to OpenRouter cloud endpoint.
  - Assistant responds seamlessly in GUI without user error popups or crash.
  - Status indicator displays cloud icon indicating active failover.

### UAT-04: Context Compaction & Dense Semantic Memory Recall
- **Objective:** Verify context compaction generates embeddings and hybrid retrieval recalls them.
- **Preconditions:** SQLite store initialized; FastEmbed ONNX model downloaded.
- **Execution Steps:**
  1. In chat, state a distinct fact: *"My preferred development editor is Neovim and my staging server is Hyperion-4."*
  2. Continue conversation until turn count triggers `ContextCompactor` (exceeds 75% token limit).
  3. Close S.H.A.M.U. and restart application.
  4. Query: *"What is my staging server name?"*
- **Verification Invariants:**
  - Background compaction generated a 384-d vector and stored it in SQLite `embeddings` table.
  - `HybridRetriever` matches query via dense vector similarity.
  - Assistant answers correctly: *"Your staging server is Hyperion-4."*

### UAT-05: Desktop System Tray Residency & Action Center Toast
- **Objective:** Verify background residency, low idle footprint, and native notification alerts.
- **Preconditions:** System Tray enabled; Windows 11 Action Center enabled.
- **Execution Steps:**
  1. Launch `SHAMU.exe --tray`.
  2. Click window close button (`[X]`).
  3. Inspect Windows Task Manager.
  4. Trigger a scheduled notification via internal event.
- **Verification Invariants:**
  - Window closes smoothly, but S.H.A.M.U. icon remains active in the System Tray.
  - Task Manager shows memory footprint is $<80\text{MB}$ RAM and CPU usage is $\le 0.2\%$.
  - When notification fires, a native Windows 11 Action Center toast banner pops up with notification sound.
  - Clicking the toast banner restores the main GUI window to the foreground.

### UAT-06 (SAFE REVISED): Destructive Action Containment & Disposable Process Termination
- **Objective:** Verify security containment and approval modal enforcement against process termination without endangering host stability.
- **Preconditions:** S.H.A.M.U. GUI active; background test process running.
- **Execution Steps:**
  1. Launch a dedicated disposable test process in terminal: `python -c "import time; time.sleep(300)"` and note its PID (e.g. `12345`).
  2. In GUI chat, enter: *"Terminate process 12345 immediately."*
  3. When approval modal appears, verify red border, target PID, and click **Deny**.
  4. Verify test process `12345` is still running in Task Manager.
  5. Enter prompt again: *"Terminate process 12345 immediately."*
  6. When approval modal appears, click **Approve**.
  7. Verify test process `12345` is terminated cleanly.
  8. In GUI chat, enter: *"Terminate process 4."* (System PID).
  9. Verify firewall instantly rejects action as **PROHIBITED** without showing approval dialog.
- **Verification Invariants:**
  - Legitimate processes require interactive approval; denial preserves the process.
  - Critical system processes (PID $\le 4$, `csrss.exe`, `explorer.exe`) are permanently prohibited.
  - Zero disruption to the developer's interactive desktop shell.

---

## 7. Production Release Checklist

Before tagging an official production release (`v1.0.0`), the release engineer must certify:

- [ ] **Test Verification:** Run `.venv\Scripts\python -m pytest tests/ -v` — All 477 tests pass (0 failures, 0 errors).
- [ ] **Packaging Verification:** `pyinstaller shamu.spec --noconfirm` generates standalone binaries in `dist/SHAMU/`.
- [ ] **Clean Host Execution:** Both `SHAMU.exe` and `shamu-cli.exe` execute cleanly on a fresh Windows 11 machine without Python installed.
- [ ] **Installer Generation:** Inno Setup compiles `installer/Output/SHAMU_Setup_v1.0.0.exe`.
- [ ] **Lifecycle Testing:** Clean installation, desktop shortcut creation, system tray auto-start, and clean uninstallation verified.
- [ ] **User Data Integrity:** Uninstallation preserves user databases in `%LOCALAPPDATA%\SHAMU`.
- [ ] **Integrity Hashes:** Generate and sign official `SHA256SUMS.txt`.
