<div align="center">
  <a href="https://github.com/Sudhan-io/Caelus">
    <img src="assets/caelus-hero.svg" alt="CAELUS — Sky &amp; Beyond" width="100%" />
  </a>

  <br /><br />

  <p>
    <img src="https://img.shields.io/badge/release-v1.0.0-22d3ee?style=flat-square" alt="Release v1.0.0" />
    <img src="https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-0f172a?style=flat-square" alt="Platform: Windows 10 / 11" />
    <img src="https://img.shields.io/badge/python-3.10%2B-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.10+" />
    <img src="https://img.shields.io/badge/desktop-Tauri%20v2%20%C2%B7%20Rust%20%C2%B7%20React-10b981?style=flat-square" alt="Tauri v2, Rust, React" />
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-64748b?style=flat-square" alt="License: MIT" /></a>
  </p>

  <p>
    <a href="#highlights">Features</a> ·
    <a href="#companions--specialist-roles">Companions &amp; Roles</a> ·
    <a href="#desktop-control-modes-beta">Desktop Control</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="#security-architecture">Security</a> ·
    <a href="#quickstart">Quickstart</a> ·
    <a href="#keyboard-shortcuts">Shortcuts</a>
  </p>
</div>

> **Offline Ollama + neural Whisper/Kokoro voice + Obsidian Knowledge Graph + Tauri v2 floating companion** — every tool call gated by a 3-Tier Security Firewall, Win32 Job Objects, and HMAC-chained audit logs.

---

## Highlights

| Capability | Summary |
| :--- | :--- |
| **Dual-Surface Desktop & CLI** | Floating companion orb, full Tauri v2 cockpit, and `caelus` CLI parity over Win32 Named Pipe IPC. |
| **General Chat vs. Project Mode** | **General Chat** disables local file/shell tools. **Project Mode** sandboxes edits, AST search, and builds inside one folder chosen via the native Windows File Explorer picker. |
| **Local-First + Hybrid Cloud** | Local Ollama (`llama3.2:3b` default; auto-selects an installed model if absent) with VRAM governing and optional DPAPI-keyed **OpenRouter, Gemini, NVIDIA NIM, or FreeLLMAPI** failover. |
| **Offline Neural Voice** | Faster-Whisper INT8 STT, Silero VAD, Kokoro-82M 24 kHz ONNX TTS (Piper / Windows SAPI5 fallbacks), and debounced Push-to-Talk. |
| **Obsidian Second Brain** | Live vault watcher, `[[wikilink]]` Knowledge Graph, RRF hybrid search (SQLite FTS5 + FastEmbed), `autoDream` idle consolidation, and vault auditor. |
| **Autonomous Task DAGs** | Multi-step `TaskPlanner` and topological `TaskExecutor` with SQLite checkpoint recovery and postcondition checks. |
| **Desktop & Browser *(Beta)*** | Win32 UIA + Set-of-Mark overlays, `Drive` / `Guide` / `Dry-Run` modes, instant commands, and SSRF-pinned Playwright browsing. |
| **Mobile Remote Control** | Optional fail-closed Telegram Bot bridge restricted to allowlisted integer chat IDs with HMAC-signed approval buttons. |

---

## Companions & Specialist Roles

Persona identity and permission boundaries are decoupled — pair any companion voice/style with any specialist role.

| Companion | Accent | Style | Voice |
| :--- | :--- | :--- | :--- |
| ![Satura](https://img.shields.io/badge/Satura-22d3ee?style=flat-square&labelColor=06121c) | Cyan | Calm, focused, strategic, direct | `af_heart` |
| ![Thena](https://img.shields.io/badge/Thena-f472b6?style=flat-square&labelColor=1a0d19) | Rose | Warm, encouraging, curious | `af_sky` |
| ![Luna](https://img.shields.io/badge/Luna-d4a574?style=flat-square&labelColor=1a150d) | Pearl Gold | Reflective, measured, thoughtful | `af_bella` |
| ![Orbita](https://img.shields.io/badge/Orbita-e2e8f0?style=flat-square&labelColor=0d0e12) | Ice Silver | Pragmatic, blunt, systems-focused | `am_adam` |

| Specialist Role | Focus | Max Tier | Delegation |
| :--- | :--- | :---: | :---: |
| **Companion** | Natural conversation, personal memory, everyday workflows | `Tier 2` | — |
| **Scholar** | Deep research, cited synthesis, Obsidian/KG curation *(no code/shell mutation)* | `Tier 2` | — |
| **Architect** | Codebase exploration, multi-file edits, debugging, sandboxed builds & tests | `Tier 3` | — |
| **Advisor** | Planning, decomposition, risk analysis, bounded subagent supervision | `Tier 2` | Yes |

---

## Desktop Control Modes *(Beta)*

| Mode | Behavior |
| :--- | :--- |
| ![Drive](https://img.shields.io/badge/Drive-f59e0b?style=flat-square&labelColor=1c1405) | Executes Win32 UIA mouse/keyboard actions with tiered human approvals and live readback checks. |
| ![Guide](https://img.shields.io/badge/Guide-34d399?style=flat-square&labelColor=061c15) | Shows a click-through emerald coaching overlay (pulsing target ring, drag arrow, or hotkey banner) **without** sending input. |
| ![Dry-Run](https://img.shields.io/badge/Dry--Run-7dd3fc?style=flat-square&labelColor=071522) | Previews planned desktop actions directly in chat only — zero input sent and zero overlay shown. |

- **Zero-Latency Instant Commands:** Short, unambiguous navigation commands (`next tab`, `previous tab`, `new tab`, `reopen tab`, `go back`, `go forward`, `refresh page`, `undo`, `redo`, `save file`, `find on page`, `scroll up/down/left/right`) bypass the LLM and execute deterministically through `ExecutionFirewall` — honoring Drive/Guide/Dry-Run, RBAC, and `excluded_apps`.
- **Emergency Abort & Privacy Blocklist:** Passive double-`Esc` panic stop works alongside global `Ctrl+Alt+Escape` (instant Win32 kernel abort event). Capture and UIA enforce `desktop_control.excluded_apps`, defaulting to common password managers (`1password.exe`, `bitwarden.exe`, `keepass.exe`, `keepassxc.exe`, `dashlane.exe`, `lastpass.exe`, `enpass.exe`, `protonpass.exe`).

---

## Architecture

<p align="center">
  <img src="assets/caelus-flow.svg" alt="CAELUS System Architecture" width="100%" />
</p>

<details>
<summary><strong>View detailed component diagram</strong></summary>

```mermaid
flowchart LR
    UI["Tauri v2 Desktop<br/>(React + Rust)"] -->|Named Pipe IPC| SVC["CaelusCoreService<br/>Daemon"]
    CLI["CLI REPL<br/>(caelus)"] -->|Named Pipe IPC| SVC
    TG["Telegram Bridge<br/>(Optional, Fail-Closed)"] --> SVC

    SVC --> GW["Model Gateway<br/>(Ollama / Cloud Failover)"]
    SVC --> FW["3-Tier Security Firewall"]
    SVC --> MEM["Memory & Obsidian GraphRAG<br/>(SQLite FTS5 + FastEmbed)"]
    SVC --> VOICE["Voice Pipeline<br/>(Faster-Whisper + Kokoro ONNX)"]

    FW --> PG["WindowsPathGuard<br/>(Handle-First)"]
    FW --> PROC["WindowsProcessGuard<br/>(Win32 Job Objects)"]
    FW --> AUD["HMAC-SHA256<br/>AuditLedger"]
```

</details>

---

## Security Architecture

| Tier | Scope | Policy |
| :--- | :--- | :--- |
| **Tier 1** | Read-only inspection (`read_file`, `list_directory`, `grep_search`, `uia_inspect_window`) | Autonomous |
| **Tier 2** | Workspace mutations & scoped web fetches (`write_file`, `edit_file`, `http_fetch`) | Audited (per-session / per-host approval) |
| **Tier 3** | High-impact OS & shell actions (`powershell_exec`, `run_build_tests`, UIA input) | Interactive approval + double-confirm / sandbox |

- **`WindowsPathGuard`:** Handle-first canonical containment blocking traversal (`..`), NTFS junctions/symlinks escaping `workspace_root`, hidden drive prefixes, and alternate data streams.
- **`WindowsProcessGuard`:** Win32 Job Objects with `KILL_ON_JOB_CLOSE` (Profile A: 512 MB / 1 active process restricted token; Profile B: 2048 MB build/test isolation).
- **Static PowerShell AST Allowlist:** Validates commands before prompting for approval to block dynamic invocation, reflection, and prohibited cmdlets.
- **Tamper-Evident Ledgers & Recovery:** HMAC-SHA256 chained `AuditLedger` (`%USERPROFILE%\.caelus\audit\audit.jsonl`), `DeletionTombstoneLedger`, fail-closed Quarantine Mode, `--safe-mode` startup, and passphrase-encrypted `.cbak` backups. See [SECURITY.md](SECURITY.md) for responsible disclosure.

---

## Quickstart

### Prerequisites

- **Windows 10 (Build 19041+) / Windows 11 (64-bit)**
- **Python >= 3.10** (64-bit) on `PATH`
- **Ollama** for local inference (optional for cloud-only mode): install from [ollama.com](https://ollama.com/) and pull a model such as `ollama pull qwen3.5:4b` or `ollama pull llama3.2:3b`
- **Node.js & Rust toolchain** (required only for building/running the Tauri v2 desktop app)

### 1. Clone & Install

```powershell
git clone https://github.com/Sudhan-io/Caelus.git
cd Caelus

python -m venv .venv
.\.venv\Scripts\Activate.ps1

# Complete install (speech, desktop, memory, browser, dev tools)
pip install -e ".[all]"

# Or minimal CLI & test install
pip install -e ".[dev]"
```

Individual optional extras from `pyproject.toml`: `speech`, `desktop`, `memory`, `browser`, `dev`, `all`.

### 2. Run Daemon & CLI

```powershell
# Start the background daemon
caelus daemon start

# In a second terminal, launch the interactive CLI REPL (or use .\caelus.ps1)
caelus

# Useful flags
caelus --offline
caelus --cloud
caelus -p "Summarize project status"
caelus -p "/plan Refactor the audio configuration module"
```

### 3. Launch Desktop App

```powershell
cd desktop
npm install

# Development mode (live reload)
npm run tauri dev
```

To build a self-contained release (frontend, PyInstaller daemon sidecar, NSIS installer):

```powershell
.\scripts\build_release.ps1
# Preview steps without building:
.\scripts\build_release.ps1 -DryRun
```

<details>
<summary><strong>Optional Setup: Kokoro TTS Weights</strong></summary>

1. Place `kokoro-v1.0.onnx` and `voices-v1.0.bin` in `%USERPROFILE%\.caelus\models\` (or `models/` in the repository root).
2. If Kokoro weights are not present, Caelus automatically falls back to Piper (if installed) or Windows SAPI5.

</details>

<details>
<summary><strong>Optional Setup: Telegram Bridge</strong></summary>

The Telegram bridge is **disabled and fail-closed by default**. To enable it:
1. Open **Settings → General & Companion → Telegram Remote Bridge**.
2. Enter one or more allowed **integer** Telegram chat/user IDs (empty allowlist stays fail-closed).
3. Paste your bot token (stored exclusively in Windows Credential Manager via DPAPI) and check **Enable**.

</details>

<details>
<summary><strong>Configuration Reference (<code>%USERPROFILE%\.caelus\config.json</code>)</strong></summary>

- `local_model`: Ollama model name (default: `"llama3.2:3b"`; auto-selects an installed model if absent).
- `gateway_policy`: `"local_only"`, `"auto_fallback"`, or `"cloud_only"`.
- `cloud_provider` / `fallback_model`: Active cloud provider (`openrouter`, `gemini`, `nvidia`, `freellmapi`) and default model.
- `ollama_url`: Local Ollama endpoint (default: `"http://localhost:11434"`).
- `workspace_root`: Active project folder confining file and build tools.
- `desktop_control`: `mode` (`"drive"` | `"guide"` | `"dry_run"`), `excluded_apps`, `instant_commands_enabled`, `double_esc_abort`.

Cloud API keys are stored in Windows Credential Manager (via onboarding/Settings) or read from environment variables (e.g. `$env:OPENROUTER_API_KEY`).

</details>

<details>
<summary><strong>Running Tests</strong></summary>

```powershell
# Python tests
pytest -q

# Desktop Rust unit tests
cargo test --manifest-path desktop/src-tauri/Cargo.toml

# Desktop frontend build & unit tests
npm --prefix desktop run build
node --test desktop/tests/markdown.test.mjs
```

</details>

---

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `Ctrl+Space` | Summon / hide floating companion (`Ctrl+Shift+C` fallback) |
| `Alt+Shift+C` | Cycle active companion |
| `Ctrl+Shift+Space` | Push-to-Talk voice capture (hold to speak, release to send) |
| `Ctrl+K` | Open command palette & file finder |
| `Ctrl+,` | Open Settings |
| `Esc × 2` | Passive double-Esc emergency abort (cancels active desktop automation/overlay) |
| `Ctrl+Alt+Escape` | Global emergency abort (halts active turn, approvals, voice, and UIA) |

---

## Tech Stack

<details>
<summary><strong>Expand full stack summary</strong></summary>

| Layer | Technologies |
| :--- | :--- |
| **Platform** | Windows 10 (Build 19041+) / Windows 11 (64-bit) |
| **Core Daemon** | Python >= 3.10, Pydantic, HTTPX, Keyring (DPAPI), psutil, Rich |
| **Desktop Host** | Tauri v2, React 18, TypeScript, Vite, Rust (`caelus-win32`, `caelus-sandbox`) |
| **IPC** | 16-byte binary framed Win32 Named Pipe (`\\.\pipe\caelus-ipc-{sid}`) |
| **Models** | Local Ollama + optional OpenRouter, Google Gemini, NVIDIA NIM, FreeLLMAPI |
| **Speech** | Faster-Whisper (INT8 CT2), Silero VAD, Kokoro-82M ONNX, Piper, Windows SAPI5 |
| **Memory & KG** | SQLite FTS5, FastEmbed, RRF hybrid search, Watchdog (Obsidian live sync) |
| **Automation** | Win32 UIA (`uiautomation`), Set-of-Mark overlays, Playwright (SSRF-pinned) |

</details>

---

## Known Limitations

- **Windows Only:** Relies on Win32 primitives (Named Pipes, Job Objects, DPAPI Credential Manager, COM `IFileOpenDialog`). Linux and macOS are not supported.
- **Model Acquisition:** Local LLM and Kokoro TTS weights must be downloaded separately.
- **Beta Automation:** Desktop UIA and Playwright browser automation are labeled **Beta** and best used with `Guide` or `Dry-Run` mode first.

---

## Roadmap

- [x] Local LLM Gateway routing, VRAM governor, and streaming CLI REPL (`v1.0.0`).
- [x] 3-Tier Security Firewall, `WindowsPathGuard`, Job Object sandboxing, and HMAC audit/tombstone ledgers.
- [x] Tauri v2 + React + Rust desktop cockpit, floating companion, system tray, and onboarding wizard.
- [x] General Chat vs. Project Mode with native Windows File Explorer folder picker.
- [x] Offline voice pipeline (Faster-Whisper STT, Silero VAD, Kokoro ONNX TTS).
- [x] Obsidian vault sync, GraphRAG Knowledge Graph, and `autoDream` consolidation.
- [x] DAG Task Planner, topological executor, and SQLite checkpointing.
- [x] Desktop Control modes (`Drive` / `Guide` / `Dry-Run`), instant commands, double-Esc abort, and Playwright browser automation *(Beta)*.
- [x] Optional fail-closed Telegram bridge with HMAC-signed approvals.
- [ ] Signed NSIS release pipeline (Authenticode automation).
- [ ] Live-streaming multimodal cloud adapter.
- [ ] Expanded browser & UIA evaluation suite.

---

## License

- **CAELUS Codebase:** Licensed under the [MIT License](LICENSE). Copyright (c) 2026 Sudhan D.
- **Third-Party Dependencies:** Governed by their respective upstream licenses (MIT, Apache-2.0, BSD-3-Clause, MPL-2.0).
