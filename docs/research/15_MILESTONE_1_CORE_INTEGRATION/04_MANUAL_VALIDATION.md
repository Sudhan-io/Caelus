# S.H.A.M.U. — Milestone 1: Manual Validation Guide & Verification Runbooks

**Document ID:** `04_MANUAL_VALIDATION`  
**Classification:** Operational Runbooks & Manual Verification Procedures  
**Author:** Chief Engineering Coordinator  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c`  
**Date:** 2026-11-14  

---

## 1. Overview

This document specifies reproducible manual validation runbooks for human operators and QA engineers to verify the five core integration repairs in real terminal and desktop UI environments.

---

## 2. Runbook 1: CLI Memory Recall & Firewall Tool Execution (M1.1 & M1.2)

### Objective
Verify that `shamu-cli` (or `python -m shamu.cli`) initializes `HybridRetriever`, retrieves past facts, and allows the model to invoke `search_local_history` via `ExecutionFirewall` without error.

### Prerequisites
- Ollama service running locally with a supported model (e.g., `qwen2.5:7b-instruct-q8_0` or `llama3.1:8b`).
- Virtual environment activated: `.\.venv\Scripts\Activate.ps1`.

### Step-by-Step Procedure
1. Launch the interactive CLI:
   ```powershell
   .\.venv\Scripts\python.exe -m shamu.cli
   ```
2. Verify startup banner displays:
   - `• Local Model: ...`
   - `• Routing Policy: ...`
   - `• Voice Spoken: Disabled`
3. Enter a prompt requiring historical recall:
   ```text
   You > What workstation hardware and specs are configured for this machine?
   ```
4. **Expected Result:**
   - The CLI queries `HybridRetriever`.
   - The system prompt receives `<retrieved_context integrity="untrusted">` containing local hardware memories.
   - The assistant replies accurately referencing the workstation specifications without crashing.
5. Enter a prompt instructing the assistant to search memory via tool:
   ```text
   You > Can you check your local memory history for any preferences about themes?
   ```
6. **Expected Result:**
   - Terminal prints: `⚡ Executing search_local_history...`
   - Terminal prints: `✓ search_local_history completed`
   - The assistant synthesizes the retrieved memories without raising `RuntimeError: Memory store is not configured`.

---

## 3. Runbook 2: Active Session Persistence Across Restarts (M1.3)

### Objective
Verify that conversational turns survive terminal and application restarts and can be cleanly cleared.

### Step-by-Step Procedure
1. In the active CLI session from Runbook 1, check turn status:
   ```text
   You > /status
   ```
2. Verify `Turns in Mem` is `>= 2`.
3. Exit the CLI:
   ```text
   You > /exit
   ```
4. Re-launch the CLI:
   ```powershell
   .\.venv\Scripts\python.exe -m shamu.cli
   ```
5. Check status immediately upon startup:
   ```text
   You > /status
   ```
6. **Expected Result:**
   - `Turns in Mem` reflects the previous conversation turns (restored from SQLite `active_sessions`).
7. Enter a contextual follow-up:
   ```text
   You > What was the last topic we just discussed?
   ```
8. **Expected Result:**
   - The assistant accurately summarizes the previous turn without re-asking for context.
9. Clear session:
   ```text
   You > /clear
   ```
10. Exit and relaunch again. Verify `Turns in Mem: 0`.

---

## 4. Runbook 3: GUI Audio Playback & Assistant Speech (M1.4)

### Objective
Verify that `AgentWorker` streams assistant responses to local TTS audio output and updates the visual UI simultaneously.

### Step-by-Step Procedure
1. Launch the PySide6 desktop GUI:
   ```powershell
   .\.venv\Scripts\python.exe -m shamu.app
   ```
2. Ensure speakers/headphones are active and volume is unmuted.
3. Type a message in the input field and press Enter:
   ```text
   Hello SHAMU, please state your current system readiness and audio status.
   ```
4. **Expected Result:**
   - Status pill transitions: `● Thinking...` -> `● Ready`.
   - Text streams progressively into the assistant chat card.
   - Assistant speech plays through audio output with sub-400ms initial latency (TTFA) via clause streaming.
   - Audio and text complete cleanly without stutter or truncated clauses.
5. Exit application by closing the window. Verify process exits completely with 0 lingering background processes.

---

## 5. Runbook 4: CLI Voice Mode with Tool Execution (M1.5)

### Objective
Verify that `/voice` mode in the interactive terminal executes tools under `ExecutionFirewall` policies and speaks the final response.

### Step-by-Step Procedure
1. Launch CLI with voice flag:
   ```powershell
   .\.venv\Scripts\python.exe -m shamu.cli --voice
   ```
2. Verify banner displays `• Voice Spoken: Enabled`.
3. Request system metrics:
   ```text
   You > Check system metrics and tell me current CPU and RAM usage.
   ```
4. **Expected Result:**
   - Terminal prints: `⚡ Executing get_system_metrics...`
   - Terminal prints: `✓ get_system_metrics completed`
   - Terminal streams the final answer: `SHAMU: Current CPU usage is ... and RAM usage is ...`
   - Spoken audio plays simultaneously through the speakers.
   - Tool execution is NOT bypassed; full firewall checks and HMAC audit logs are recorded.

---

## 6. Runbook 5: Windows Process Guard & Job Object Limits

### Objective
Verify that `WindowsProcessGuard` continues enforcing memory ceilings on all child processes without terminating critical desktop infrastructure.

### Step-by-Step Procedure
1. Run the safety verification suite:
   ```powershell
   .\.venv\Scripts\python.exe -m pytest tests/test_process_guard.py tests/test_security_firewall.py -k "memory or limit or guard" -v
   ```
2. **Expected Result:**
   - All tests pass.
   - `JOB_OBJECT_LIMIT_JOB_MEMORY` is confirmed at `2,147,483,648` bytes (2.0 GB).
   - Zero host processes are touched.
