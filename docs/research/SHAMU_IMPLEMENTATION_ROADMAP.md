# SHAMU Staged Implementation Roadmap

> **Document:** `SHAMU_IMPLEMENTATION_ROADMAP.md`  
> **Date:** October 29, 2026  
> **Target:** Step-by-Step Engineering Execution Plan for SHAMU  
> **Architecture:** Modular, Local-First, Security-Gated Windows Desktop Assistant

---

## 1. Roadmap Architecture & Execution Principles

This roadmap translates the findings from the research phase into a strictly prioritized, test-driven implementation plan. Each phase builds on stable foundation layers, introduces verifiable deliverables, and enforces risk checkpoints before moving to the next layer.

```mermaid
flowchart TD
    P0["Phase 0: Project Foundation & Typing Core\n(Repository setup, PyProject, Pydantic Types)"]
    P1["Phase 1: Dual Model Gateway & Terminal REPL\n(Ollama local, OpenRouter cloud, Streaming)"]
    P2["Phase 2: Push-to-Talk Speech Pipeline\n(Silero VAD, Faster-Whisper, Piper TTS)"]
    P3["Phase 3: Desktop GUI & 3-Tier Security Engine\n(PySide6 UI, System Tray, Approval Modal)"]
    P4["Phase 4: Windows UI & Browser Automation\n(uiautomation, Win32, Playwright Sandbox)"]
    P5["Phase 5: Persistent Memory, Hardening & Release\n(SQLite FTS5, Profile.md, Offline Resilience)"]

    P0 --> P1
    P1 --> P2
    P2 --> P3
    P3 --> P4
    P4 --> P5
```

---

## 2. Phase-by-Phase Engineering Breakdown

### Phase 0: Project Foundation, Core Typings & Configuration
* **Objective:** Establish the development environment, project packaging, configuration loader, and abstract subsystem interfaces.
* **Prerequisites:** Python 3.12 (already installed on system).
* **Deliverables:**
  * `pyproject.toml` with pinned dependencies (`pydantic`, `httpx`, `keyring`, `sounddevice`, `numpy`, `onnxruntime`).
  * Directory layout:
    ```
    d:\PROJECTS\S.H.A.M.U\
    ├── src\shamu\
    │   ├── __init__.py
    │   ├── config.py           # Settings loader & Windows DPAPI Keyring wrapper
    │   ├── protocols.py        # Abstract Base Interfaces (ModelProvider, STT, TTS)
    │   └── types.py            # Pydantic schemas (ChatMessage, ToolDefinition)
    └── tests\
        └── test_config.py
    ```
  * Configuration manager reading `~/.shamu/config.json` with fallback defaults.
* **Verification & Acceptance Test:**
  * Run `pytest tests/test_config.py` confirming configuration loading, defaults parsing, and DPAPI key storage.

---

### Phase 1: Dual Model Gateway & Terminal REPL
* **Objective:** Build the local/cloud model abstraction layer and verify fast token streaming in the terminal without UI dependencies.
* **Prerequisites:** Ollama running locally; model `qwen2.5:7b-instruct-q4_K_M` pulled to `D:\ollama_models`.
* **Deliverables:**
  * `src/shamu/gateway/`:
    * `ollama_provider.py`: Async streaming client using `httpx` to `http://localhost:11434/v1`.
    * `openrouter_provider.py`: Fallback cloud streaming client to OpenRouter.
    * `router.py`: Unified router managing timeouts, retries, and fallback logic.
  * `src/shamu/cli.py`: Interactive terminal REPL to test real-time token streaming and prompt responses.
* **Verification & Acceptance Test:**
  * Execute terminal CLI: `python -m shamu.cli "Explain 3 features of Windows 11"`.
  * Verify token streaming starts in **<1.0 second**.
  * Stop Ollama service, run CLI again, verify graceful warning and fallback to OpenRouter (if key set).

---

### Phase 2: Push-to-Talk Speech Pipeline (CPU Offloaded)
* **Objective:** Implement speech input and output running 100% on CPU without GPU VRAM contention.
* **Prerequisites:** Download Silero VAD ONNX model (~2 MB) and Piper voice checkpoint (`en_US-lessac-medium.onnx`, ~35 MB).
* **Deliverables:**
  * `src/shamu/speech/`:
    * `audio_capture.py`: Non-blocking 16 kHz audio recording with push-to-talk trigger.
    * `vad.py`: Silero VAD state machine detecting speech end after 600 ms of silence.
    * `stt.py`: `faster-whisper` (base.en/small.en) running via CTranslate2 in INT8 CPU mode.
    * `tts.py`: Subprocess wrapper for `piper.exe` streaming sentence chunks.
    * `pipeline.py`: Orchestrator connecting STT -> LLM Stream -> TTS sentence boundary synthesis.
* **Verification & Acceptance Test:**
  * Run speech loop test: speak a 3-second sentence.
  * Verify: Silero VAD stops capture within 600 ms of silence; `faster-whisper` transcribes in **<400 ms**; Piper begins voice playback within **<300 ms** of first completed sentence.
  * Verify `nvidia-smi` confirms **0 MB of GPU VRAM** is used by the speech subsystem.

---

### Phase 3: Desktop UI, System Tray & 3-Tier Security Engine
* **Objective:** Wrap the assistant into a native Windows 11 PySide6 GUI and activate the security firewall.
* **Prerequisites:** PySide6 installed.
* **Deliverables:**
  * `src/shamu/ui/`:
    * `window.py`: Compact floating chat window with Markdown formatting.
    * `tray.py`: Windows system tray icon (idle, listening, speaking, error states).
    * `hotkey.py`: Global Windows hotkey hook (`Win + Space` or `Ctrl + Shift + Space`) using `ctypes` or `keyboard`.
    * `modal.py`: Confirmation modal for Tier 3 tool approvals.
  * `src/shamu/security/`:
    * `firewall.py`: 3-Tier Permission Validator.
    * `audit.py`: Append-only audit logger writing to `~/.shamu/audit.jsonl`.
* **Verification & Acceptance Test:**
  * Press global hotkey while working in another application; verify SHAMU activates without losing foreground window focus.
  * Trigger a simulated Tier 3 action (`powershell_exec`); verify execution halts and the UI modal pops up with exact parameters.

---

### Phase 4: Windows UI Automation & Safe Browser Integration
* **Objective:** Enable SHAMU to inspect and automate native Windows controls and execute safe web research.
* **Prerequisites:** `uiautomation` and `playwright` installed.
* **Deliverables:**
  * `src/shamu/automation/`:
    * `win_ui.py`: Accessibility tree walker using `uiautomation` (window discovery, button invocation, text extraction).
    * `win_control.py`: Native window management via `win32gui` (focus window, maximize, send keystrokes).
    * `browser.py`: Playwright controller using an isolated browser profile (`~/.shamu/browser_profile/`).
    * `screen.py`: Fast screen capture using Windows Graphics Capture or `mss`.
  * Expose tools to LLM: `find_window()`, `click_control()`, `browse_web_page()`, `capture_screen()`.
* **Verification & Acceptance Test:**
  * Command SHAMU: "Open Notepad, type 'SHAMU is active', and read it back."
  * Verify interaction completes via UIA element nodes rather than blind screen clicking.

---

### Phase 5: Persistent Memory, Hardening & Release Packaging
* **Objective:** Implement long-term personal memory, offline hardening, and zero-daemon packaging.
* **Prerequisites:** Completion of Phases 0–4.
* **Deliverables:**
  * `src/shamu/memory/`:
    * `store.py`: Embedded SQLite database (`~/.shamu/history.db`) with FTS5 lexical search.
    * `profile.py`: Markdown parser for user instructions (`~/.shamu/profile.md`).
  * `src/shamu/main.py`: Unified application entry point.
  * Automated test suite covering all tiers, unit tests, and security boundaries.
  * Windows launch shortcut / installer script.
* **Verification & Acceptance Test:**
  * Ask SHAMU: "Remember that my favorite project is BUSify."
  * Restart SHAMU, ask: "What is my favorite project?" -> Verify correct recall in <2 ms via SQLite.
  * Verify idle memory <85 MB RAM, 0% CPU, 0% GPU.

---

## 3. Dependency & Risk Milestone Matrix

| Milestone | Prerequisite Phase | Key Risk | Mitigation Strategy |
| :--- | :--- | :--- | :--- |
| **M1: Model Gateway Active** | Phase 1 | Ollama VRAM allocation causes GPU crash. | Strict Q4_K_M quantization; enforce `keep_alive=5m` and 4k context limits. |
| **M2: Voice Pipeline Validated** | Phase 2 | Audio latency feels sluggish (>3s delay). | Sentence-boundary streaming; run STT/TTS on Intel CPU Performance cores. |
| **M3: Desktop UI Operational** | Phase 3 | UI freezes during long LLM tool execution. | Isolate all audio, LLM streaming, and tools into asynchronous worker threads using Qt Signals. |
| **M4: Windows Automation Safe** | Phase 4 | Indirect prompt injection attempts shell exploit. | Strict 3-Tier Permission Matrix; shell execution blocked without human modal click. |
| **M5: Production Readiness** | Phase 5 | Disk space exhaustion on `C:` drive. | Force model caches and temporary browser profiles to `D:\` partition. |

