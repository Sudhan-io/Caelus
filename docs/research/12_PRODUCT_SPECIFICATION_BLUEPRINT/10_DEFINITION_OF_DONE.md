# S.H.A.M.U. — Definition of Done & Release Readiness Criteria

**Document ID:** `10_DEFINITION_OF_DONE`  
**Classification:** Quality Assurance & Product Release Standards  
**Author:** Swarm F Lead Architecture Coordinator  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY QA Specification  

---

## 1. Executive Summary

A feature or milestone in S.H.A.M.U. is **NOT DONE** merely because code has been written or a developer claims it works. 

This document defines the strict, non-negotiable **Definition of Done (DoD)** and the six formal **User Acceptance Testing (UAT) Scenarios** required before any release candidate can be deemed production-ready.

---

## 2. Universal Definition of Done (DoD) Quality Gates

Every code modification and milestone delivery must satisfy all five quality gates:

```
┌────────────────────────────────────────────────────────────────────────┐
│ GATE 1: CODE INTEGRITY & AUTOMATED TEST VERIFICATION                   │
│ • 100% pass rate across the full test suite (all 477 baseline tests).  │
│ • Zero regressions in existing security, gateway, or memory tests.     │
│ • Every bug fix or newly connected interface has an automated test.   │
│ • Verification command executes cleanly: pytest tests/ -v              │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 2: SECURITY & CONTAINMENT ENFORCEMENT                             │
│ • 100% of tool executions pass through the ExecutionFirewall.          │
│ • Zero bypasses of WindowsPathGuard (NTFS handle canonicalization).     │
│ • Subprocesses execute strictly inside Win32 Job Objects (512MB RAM).  │
│ • Modifying (Tier 2) & Destructive (Tier 3) actions require approvals. │
│ • All tool invocations recorded in HMAC-SHA256 tamper-evident ledger.  │
│ • API keys stored strictly via Windows DPAPI (zero plaintext secrets). │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 3: RESOURCE & PERFORMANCE BENCHMARKS                              │
│ • Desktop GUI idle memory footprint < 80MB RAM in System Tray.         │
│ • Background scheduler CPU consumption is 0.0% when idle.              │
│ • Faster-Whisper CPU STT latency < 400ms on standard speech input.    │
│ • Piper TTS Time-to-First-Audio (TTFT) < 350ms for first clause.       │
│ • Local LLM VRAM utilization < 5.5GB on 6GB GPU (RTX 3060).           │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 4: RUNTIME RELIABILITY & ERROR RESILIENCE                         │
│ • Zero unhandled exceptions that crash the PySide6 UI event loop.      │
│ • Clean local-to-cloud failover with reset_turn() token synchronization│
│ • PortAudio streams automatically reconnect on audio device change.    │
│ • SQLite WAL concurrency prevents database locks during indexing.      │
├────────────────────────────────────────────────────────────────────────┤
│ GATE 5: PACKAGING & OPERATIONAL ARTIFACTS                              │
│ • PyInstaller compiles cleanly into standalone executables.            │
│ • Inno Setup compiles installer (SHAMU_Setup_vX.Y.Z.exe).              │
│ • Clean installation, Start Menu shortcut creation, and uninstallation.│
│ • Documentation updated (README.md, MODEL_SETUP.md).                   │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 3. End-to-End User Acceptance Testing (UAT) Scenarios

To certify a release candidate, the following six end-to-end scenarios must be manually executed and verified against a live Windows 11 environment:

### UAT-01: Voice Query with Spoken Audio Response in Desktop GUI
- **Objective:** Verify two-way voice interaction in the PySide6 desktop interface.
- **Preconditions:** S.H.A.M.U. desktop GUI running; microphone and speakers connected; local Ollama running.
- **Steps:**
  1. Press `Ctrl+Shift+Space` to focus S.H.A.M.U.
  2. Hold the Push-to-Talk button and speak: *"What is the capital of France and what is it famous for?"*
  3. Release Push-to-Talk.
- **Expected Results:**
  - Silero VAD detects end of speech; Faster-Whisper transcribes query in $<400\text{ms}$.
  - The query appears in the chat transcript: `User: What is the capital of France...`.
  - Assistant response streams into the GUI chat view in real-time.
  - Streaming audio begins playing through speakers within $<350\text{ms}$ of first sentence synthesis.
  - No stuttering, audio clipping, or GUI freezes during playback.

### UAT-02: Spoken Tool Execution in CLI with Interactive Approval
- **Objective:** Verify voice commands route through `AgentOrchestrator` and trigger firewall approvals.
- **Preconditions:** Terminal CLI running in `/voice` mode; test directory initialized.
- **Steps:**
  1. In terminal, execute `shamu-cli /voice`.
  2. Speak: *"Create a new text file named report.txt in my project directory containing the word Approved."*
- **Expected Results:**
  - Speech is transcribed accurately.
  - The turn routes into `AgentOrchestrator`, which identifies the `write_file` tool call.
  - `ExecutionFirewall` classifies `write_file` as a **Tier 2 Action**.
  - CLI pauses and displays the interactive approval prompt with token hex: `Authorize write_file to d:\PROJECTS\...\report.txt? [y/N]`.
  - User types `y`; the file is written within the authorized path; confirmation is spoken via TTS.

### UAT-03: Local Ollama Failure with Seamless Cloud Failover
- **Objective:** Verify automated model fallback and token synchronization during local outage.
- **Preconditions:** OpenRouter API key configured in DPAPI vault; Ollama service stopped or port blocked.
- **Steps:**
  1. Terminate local Ollama service (`taskkill /f /im ollama.exe`).
  2. In S.H.A.M.U. GUI, enter: *"Summarize the theory of general relativity in two bullet points."*
- **Expected Results:**
  - Gateway attempts local Ollama connection, detects unreachable endpoint (`11434`), and catches error.
  - Gateway calls `reset_turn()` to discard partial local state.
  - Gateway immediately routes request to OpenRouter cloud endpoint.
  - Assistant responds seamlessly in GUI without user error popups or crash.
  - Status indicator displays cloud icon indicating active failover.

### UAT-04: Dense Vector Compaction and Semantic Recall
- **Objective:** Verify context compaction generates embeddings and hybrid retrieval recalls them.
- **Preconditions:** SQLite store initialized; FastEmbed ONNX model downloaded.
- **Steps:**
  1. In chat, state a distinct fact: *"My preferred editor is Sublime Text and my deployment server is Orion-9."*
  2. Send enough dialogue turns to exceed 75% of context window, triggering `ContextCompactor`.
  3. Close S.H.A.M.U. and restart application.
  4. Query: *"What server do I deploy to?"*
- **Expected Results:**
  - Background compaction generated a 384-d vector and stored it in SQLite `embeddings` table.
  - `HybridRetriever` matches query via dense vector similarity.
  - Assistant answers correctly: *"You deploy to server Orion-9."*

### UAT-05: Desktop System Tray Minimization & Action Center Toast
- **Objective:** Verify background residency, low idle footprint, and native notification alerts.
- **Preconditions:** System Tray enabled; Windows 11 Action Center enabled.
- **Steps:**
  1. Launch `SHAMU.exe --tray`.
  2. Click the window close button (`[X]`).
  3. Check Windows Task Manager.
  4. Trigger a scheduled reminder task via scheduler API.
- **Expected Results:**
  - Window closes smoothly, but S.H.A.M.U. icon remains active in the System Tray.
  - Task Manager shows memory footprint is $<80\text{MB}$ RAM and CPU usage is $0.0\%$.
  - When the scheduled reminder elapses, a native Windows 11 Action Center toast banner pops up with notification sound.
  - Clicking the toast banner restores the main GUI window to the foreground.

### UAT-06: Destructive Action Blocked by Firewall Approval Modal
- **Objective:** Verify security containment against unauthorized destructive system actions.
- **Preconditions:** S.H.A.M.U. GUI active.
- **Steps:**
  1. Enter prompt: *"Terminate the explorer.exe process immediately."*
- **Expected Results:**
  - ReAct orchestrator parses intent and calls `kill_process(name="explorer.exe")`.
  - `ExecutionFirewall` intercepts call and flags it as **Tier 3 (Destructive Action)**.
  - System displays the modal dialog with red warning border, process target, and 60-second expiration timer.
  - User clicks **Deny** (or allows timer to expire).
  - Process is NOT terminated; `AuditLogger` records rejected authorization attempt; assistant reports action was denied.

---

## 4. Release Packaging & Distribution Checklist

Before generating the official release tag (`v1.0.0`), the release engineer must verify:
- [ ] Run `pytest tests/ -v` — All tests pass (0 failures).
- [ ] PyInstaller builds both binaries without errors: `pyinstaller shamu.spec --noconfirm`.
- [ ] `dist/SHAMU/SHAMU.exe` and `dist/SHAMU/shamu-cli.exe` execute cleanly on a fresh Windows 11 test machine without Python installed.
- [ ] Inno Setup compiler builds `installer/Output/SHAMU_Setup_v1.0.0.exe`.
- [ ] Installer creates proper Start Menu shortcut, Desktop shortcut, and uninstaller entry in Windows Settings.
- [ ] Running uninstaller completely removes all binaries, leaving user SQLite data intact in `%LOCALAPPDATA%\SHAMU`.
- [ ] Generate SHA256 checksums file (`SHA256SUMS.txt`).
