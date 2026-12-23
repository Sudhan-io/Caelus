# CAELUS — Personal AI Desktop Assistant for Windows 11

**Caelus** is an open-source, local-first personal AI desktop assistant engineered for **Windows 10 and Windows 11**.

Caelus runs large language models locally via Ollama with optional cloud failover, alongside neural speech recognition, offline text-to-speech synthesis, and a Tauri v2 desktop workspace. Every autonomous action is governed by a 3-Tier Interactive Security Firewall, Win32 Job Object sandboxing, and handle-first path confinement.

---

## Current Status

> **Release Version:** **CAELUS v1.0.0**  
> Powered by a decoupled Python core daemon (`CaelusCoreService`), a Tauri v2 + React + Rust native host (`CAELUS Desktop`), 16-byte binary framed Win32 Named Pipe IPC (`\\.\pipe\caelus-ipc-{sid}`), and a 3-Tier Interactive Security Firewall.

---

## What Caelus Does

- **Dual-Surface Tauri v2 Desktop & CLI:** Features a frameless floating companion (`Satura`, `Thena`, `Luna`, `Orbita`), full desktop cockpit, first-run onboarding wizard, and full IPC CLI parity (`caelus`).
- **General Chat vs. Project Mode:** **General Chat** keeps local filesystem and shell tools disabled for fast, private conversation. **Project Mode** lets you pick any local folder via the native Windows File Explorer dialog and sandboxes all file inspection, editing, and build/test tools strictly inside that folder.
- **Local-First Model Routing & Multi-Cloud Failover:** Streams from local Ollama (`llama3.2:3b` default; auto-selects an installed model if the default is not pulled) with optional consent-gated failover or cloud routing to **OpenRouter, Google Gemini, NVIDIA NIM, or FreeLLMAPI** (keys stored in Windows Credential Manager via DPAPI).
- **Autonomous Task DAG & Coding Sandbox:** Decomposes multi-step objectives into verifiable DAGs (`TaskPlanner` / `TaskExecutor`), provides AST symbol indexing (`find_symbols`, `get_file_outline`), atomic multi-file patching with rollback (`apply_multi_file_patch`), and Profile B (2048 MB) sandboxed build/test execution (`run_build_tests`).
- **3-Tier Interactive Security Firewall:** Tier 1 read-only autonomous, Tier 2 audited mutations, Tier 3 high-impact/build actions requiring explicit human confirmation over duplex Named Pipe IPC, plus Win32 Job Object Profiles A & B, handle-first `WindowsPathGuard`, and HMAC-SHA256 audit & tombstone ledgers.
- **Tiered Memory, Obsidian & Diagnostics:** Hybrid vector + FTS5 memory with context compaction, optional Obsidian vault sync, fail-closed Quarantine Mode, `--safe-mode` recovery, encrypted backup/restore, and secret-scrubbed diagnostics export.
- **Neural Voice Pipeline:** Faster-Whisper STT + Silero VAD + Kokoro-82M ONNX neural TTS (with Piper and Windows SAPI5 fallbacks) and debounced push-to-talk.
- **Desktop Automation & Browser Control (Beta):** UIA/Set-of-Mark desktop automation and SSRF-guarded Playwright browsing with:
  - **Desktop Control Modes:** `Drive` (approved execution), `Guide` (click-through on-screen visual coaching overlay without sending input), and `Dry-Run` (chat preview only).
  - **Zero-Latency Instant Commands:** Deterministic fast-path routing for common navigation shortcuts (`next tab`, `scroll down`, `undo`, `refresh page`, etc.) enforced through `ExecutionFirewall`.
  - **Emergency Abort & Privacy Exclusions:** Passive double-`Esc` panic stop alongside `Ctrl+Alt+Esc`, plus configurable per-app capture/UIA blocklist (`excluded_apps`, defaulting to common password managers).

---

## Architecture Overview

```text
                ┌────────────────────────────────────────────────┐
                │  Tauri v2 Desktop (React + Rust) / CLI REPL    │
                │   (Workspace, Floating Companion, System Tray) │
                └───────────────────────┬────────────────────────┘
                                        │ Win32 Named Pipe IPC (\\.\pipe\caelus-ipc-{sid})
                                        ▼
                ┌────────────────────────────────────────────────┐
                │           CaelusCoreService Daemon             │
                │   (Orchestrator, Memory, Compactor, Voice)     │
                └──────────┬──────────────────────────┬──────────┘
                           │                          │
              Model Calls  │                          │ Tool Requests
                           ▼                          ▼
┌──────────────────────────────────────────┐  ┌──────────────────────────────────────────┐
│          Model Gateway Router            │  │        3-Tier Security Firewall          │
├────────────────────┬─────────────────────┤  ├──────────────────────────────────────────┤
│   Local Ollama     │  Cloud Providers    │  │ Tier 1: Autonomous (read_file, list_dir) │
│ (Local inference)  │ (OpenRouter/Gemini/ │  │ Tier 2: Audited (write_file, edit_file)  │
│ (Streaming/Local)  │  NVIDIA/FreeLLMAPI) │  │ Tier 3: Approval (powershell_exec, etc.) │
└────────────────────┴─────────────────────┘  └────────────────────┬─────────────────────┘
                                                                   │
                                                                   ▼
                                              ┌──────────────────────────────────────────┐
                                              │            Execution Engine              │
                                              │ - WindowsPathGuard (handle-first)        │
                                              │ - WindowsProcessGuard (Job Objects)      │
                                              │ - HMAC-SHA256 AuditLedger                │
                                              └──────────────────────────────────────────┘
```

---

## Technology Stack

- **Platform:** Windows 10 (Build 19041+) / Windows 11 (64-bit)
- **Backend Runtime:** Python >= 3.10 (64-bit)
- **Desktop UI & Native Host:** Tauri v2 + React 18 + TypeScript + Rust (`caelus-win32`, `caelus-sandbox`)
- **CLI Interface:** Rich terminal rendering, Argparse (`caelus`, `caelus daemon`, `caelus backup`, `caelus diagnostics`)
- **Local LLM Inference:** [Ollama](https://ollama.com/) (local HTTP streaming)
- **Cloud Fallback Gateway:** OpenRouter, Google Gemini, NVIDIA NIM, and FreeLLMAPI via HTTPX; credentials stored in Windows Credential Manager via Keyring (DPAPI)
- **Speech Recognition (STT):** Faster-Whisper (INT8 quantized CT2) + Silero VAD
- **Speech Synthesis (TTS):** Kokoro-82M ONNX (primary 24 kHz neural TTS), with fallbacks to Piper ONNX and Windows SAPI5
- **Memory & Archival:** Context compactor, SQLite FTS5 archive, and curated declarative memory with FastEmbed embeddings & Reciprocal Rank Fusion (RRF) hybrid search
- **Process Isolation:** Windows Job Objects (Profile A: 512 MB / 1 active process with restricted token; Profile B: 2048 MB build/test isolation; `KILL_ON_JOB_CLOSE`)

---

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+Space` | Summon / hide the floating companion (also `Ctrl+Shift+C` fallback) |
| `Ctrl+Shift+Space` | Push-to-Talk voice capture (hold to speak, release to send) |
| `Ctrl+K` | Open command palette & file finder |
| `Ctrl+,` | Open Settings |
| `Ctrl+Alt+Escape` | Emergency abort (stops active turn, approvals, voice, and UIA) |

---

## Quickstart

### Prerequisites

1. **Windows 10 / 11 (64-bit)**
2. **Python >= 3.10** on `PATH`
3. **Node.js & Rust toolchain** (required only for building/running the Tauri v2 desktop app)
4. **Ollama** (required for local inference; optional if using cloud-only mode):
   - Install from [ollama.com](https://ollama.com/) and pull a model matching your hardware (for example `qwen3.5:4b` or `llama3.2:3b`):
     ```powershell
     ollama pull qwen3.5:4b
     # or:
     ollama pull llama3.2:3b
     ```

### 1. Clone & Install Python Environment

```powershell
git clone https://github.com/Sudhan-io/Caelus.git
cd Caelus

python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Complete install (voice, memory, dev tools)
pip install -e ".[all]"

# Or minimal CLI & testing install
pip install -e ".[dev]"
```

### 2. Run the Daemon & CLI

```powershell
# Start the background daemon
caelus daemon start

# In a second terminal, open the interactive CLI REPL
caelus

# Useful CLI flags
caelus --offline
caelus --cloud
caelus -p "Summarize project status"
caelus -p "/plan Refactor the audio configuration module"
caelus -v
```

### 3. Build & Run the Tauri v2 Desktop App

```powershell
# Install desktop dependencies
cd desktop
npm install

# Development mode (live reload)
npm run tauri dev

# Standalone release binary (bundles frontend; no Vite dev server needed)
npm run tauri build -- --no-bundle
```

Once built, you can also launch the desktop app via `caelus-gui` (or `python -m caelus`).

---

## Speech Model Setup (Optional)

For local neural TTS with Kokoro-82M ONNX:
1. Place `kokoro-v1.0.onnx` and `voices-v1.0.bin` in `%USERPROFILE%\.caelus\models\` (or `models/` in the repository root).
2. If Kokoro weights are absent, Caelus automatically falls back to Piper (if installed) or Windows SAPI5 speech.

---

## Configuration

Settings live in `%USERPROFILE%\.caelus\config.json` (created automatically with defaults if missing):

- `local_model`: Ollama model name (default: `"llama3.2:3b"`). If the configured model is not installed locally, Caelus automatically selects an installed Ollama model.
- `gateway_policy`: `"local_only"`, `"auto_fallback"`, or `"cloud_only"`.
- `fallback_model`: Default cloud model (e.g. `"google/gemini-2.5-flash"`).
- `ollama_url`: Local Ollama server URL (default: `"http://localhost:11434"`).
- `workspace_root`: Active project folder used to confine file and build tools.

Cloud API keys are stored in Windows Credential Manager (via onboarding/Settings) or provided via environment variables (e.g. `$env:OPENROUTER_API_KEY`).

---

## Running Tests

```powershell
# Python tests
pytest -q

# Desktop Rust unit tests
cargo test --manifest-path desktop/src-tauri/Cargo.toml

# Desktop frontend build & unit tests
npm --prefix desktop run build
node --test desktop/tests/markdown.test.mjs
```

---

## Security Architecture & Boundaries

1. **Workspace Confinement (`WindowsPathGuard`):** Validates canonical paths against the active `workspace_root`, rejecting traversal (`..`), junction escapes, hidden drive prefixes, and NTFS alternate data streams.
2. **Process Sandboxing (`WindowsProcessGuard`):** Tool subprocesses run inside Windows Job Objects with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, memory ceilings, and timeouts.
3. **PowerShell AST Allowlist:** Validates PowerShell tool commands statically before approval and execution to block dynamic invocation, reflection, and prohibited cmdlets.
4. **Audit Ledger:** Appends tool authorizations and outcomes to an HMAC-SHA256 chained log at `%USERPROFILE%\.caelus\audit\audit.jsonl`.
5. **Responsible Disclosure:** See [SECURITY.md](SECURITY.md).

---

## Known Limitations

- **Windows Only:** Relies on Win32 primitives (Named Pipes, Job Objects, DPAPI Credential Manager, COM `IFileOpenDialog`). Linux and macOS are not supported.
- **Model Acquisition:** Local LLM and Kokoro TTS weights must be downloaded separately.

---

## Roadmap

- [x] Local LLM Gateway routing and streaming CLI REPL.
- [x] 3-Tier Security Firewall, PathGuard, and Win32 Job Object sandboxing.
- [x] Tauri v2 + React + Rust desktop cockpit, floating companion, and system tray.
- [x] General Chat vs. Project Mode with native Windows File Explorer folder picker.
- [x] DAG Task Planner, topological execution, and SQLite checkpointing.
- [x] Asymmetric voice pipeline (Faster-Whisper STT, Silero VAD, Kokoro ONNX TTS).
- [x] Windows UI Automation tool integration (`uiautomation`, Beta).
- [x] Multi-modal vision & Playwright browser automation (Beta).
- [ ] Automated installer & signed release build pipeline.

---

## License

- **Caelus Codebase:** Licensed under the [MIT License](LICENSE). Copyright (c) 2026 Sudhan D.
- **Third-Party Dependencies:** Governed by their respective upstream licenses (e.g. MIT, Apache-2.0, BSD-3-Clause, MPL-2.0).
