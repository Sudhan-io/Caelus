# CAELUS Architectural Audit

**Date:** 2026-12-21  
**Scope:** Read-only audit of `D:\PROJECTS\CAELUS` (`src/caelus`, `desktop/src`, `desktop/src-tauri`, `git ls-files`).  
**Skipped:** `docs/legacy`, `docs/private-reference`, `eval_runs`, binaries, `gen/schemas`, fonts, icons, lockfiles, build caches.  
**Already Fixed (excluded):** Recursive `<retrieved_context>` memory bloat, STT model change to `base`, `AuditLedger` test isolation, `run_python_script` in `build_runner.py`.

---

## Phase 1: Entry Points & Gate Coverage

### Summary Matrix

| Entry Point | Primary Path | Firewall | Approval | Path Guard | Audit | Memory |
|---|---|---|---|---|---|---|
| **GUI (Tauri v2)** | `desktop/src` → `invoke("send_prompt")` → `desktop/src-tauri/src/lib.rs:365` → Named Pipe (`caelus.dispatch_turn`) → `src/caelus/ipc/server.py:1656` → `CaelusCoreService.dispatch_turn` (`src/caelus/core/service.py:1532`) → `AgentOrchestrator.run_turn` (`src/caelus/agent/orchestrator.py:424`) → `ExecutionFirewall.execute_tool` (`src/caelus/security/firewall.py:2113`) | YES | YES (duplex `APPROVAL_REQUEST`/`APPROVAL_RESPONSE` over pipe, `server.py:394`) | YES (via firewall) | YES (via firewall) | YES (`HybridRetriever` + `SQLiteMemoryStore`, blocked in quarantine) |
| **GUI Obsidian Direct Reads** | `desktop/src` → `invoke("list_obsidian_notes" / "read_obsidian_note")` → `desktop/src-tauri/src/lib.rs:978-1135` | NO (bypasses daemon) | NO | PARTIAL (`canonicalize` + `starts_with(&root)` at `lib.rs:1118-1122`, no `QuarantineMode` check) | NO | Bypasses Python store |
| **CLI (IPC mode, default)** | `src/caelus/__main__.py:12` → `src/caelus/cli.py:1022` (`async_main`) → `NamedPipeClient.stream_turn` → `server.py:1656` → `CaelusCoreService.dispatch_turn` | YES | YES (duplex pipe; CLI REPL note: `NamedPipeClient` path is used) | YES | YES | YES |
| **CLI (`--standalone` / legacy mock)** | `src/caelus/cli.py:1143` → local `AgentOrchestrator` → `ExecutionFirewall` | YES | YES (`cli_approval_handler`, `cli.py:234`, fails closed if non-TTY at `cli.py:244`) | YES | YES | YES |
| **Voice (Daemon PTT)** | Tauri global shortcut `ctrl+shift+space` (`lib.rs:2191`) → `caelus.voice_ptt_start` → `CaelusCoreService._run_ptt_capture` (`service.py:2959`) → `VoiceStopGuard` → `VoiceCommandRouter.try_execute` (`voice_commands.py:76`) OR `dispatch_turn` (`service.py:3050`) | YES (`execute_tool` in `voice_commands.py:89` and `orchestrator.py:1093`) | YES (via `ApprovalManager` on firewall) | YES | YES | YES (via `dispatch_turn`) |
| **Voice (Direct `VoicePipeline.run_voice_turn`)** | `src/caelus/speech/pipeline.py:324` → `orchestrator.run_turn` (`pipeline.py:401`) | YES | YES | YES | YES | YES (if `retriever` wired) |
| **Telegram Bridge** | `TelegramBridge._poll_loop` (`messaging_bridge.py:267`) → `handle_update` (`messaging_bridge.py:213`) → `is_authorized_sender` (fail-closed int allowlist, `messaging_bridge.py:66`) → `core_service.dispatch_turn(..., role_id="companion")` (`messaging_bridge.py:236`) | YES | YES (HMAC-signed inline callbacks, `messaging_bridge.py:124`, routed by `server.py:409` / `service.py:1503`) | YES | YES | YES (blocked in quarantine, `messaging_bridge.py:227`) |
| **Launcher (`python -m caelus`)** | `src/caelus/__main__.py:30` → `src/caelus/app.py:356` (`main`) → `_ensure_daemon_running` (`app.py:287`) | N/A | N/A | N/A | N/A | N/A |

### Phase 1 Confirmed Bugs

1. **`src/caelus/app.py:310` — Missing `os` import crashes desktop launcher (`CONFIRMED`)**  
   `_ensure_daemon_running()` executes `spawn_env = dict(os.environ)` at `src/caelus/app.py:310`, but `os` is not imported anywhere in `src/caelus/app.py` (imports are lines 5-13: `__future__`, `asyncio`, `logging`, `shutil`, `subprocess`, `sys`, `time`, `Path`, `typing`). Whenever `caelus-desktop.exe` is present and the daemon is not already running, launching via `python -m caelus` raises `NameError: name 'os' is not defined`.
2. **`src/caelus/core/service.py:3062-3064` — `SentenceSplitter.flush()` return type mismatch in PTT voice (`CONFIRMED`)**  
   `SentenceSplitter.flush()` (`src/caelus/speech/sentence_splitter.py:78-84`) returns `List[str]`, not `str`. `CaelusCoreService._run_ptt_capture` does:
   ```python
   tail = splitter.flush()
   if tail:
       await _speak_sentence(tail)
   ```
   and `_speak_sentence` calls `sentence_text.strip()` (`service.py:3038`), raising `AttributeError: 'list' object has no attribute 'strip'` at the end of every non-empty PTT voice turn with trailing text.
3. **`src/caelus/cli.py:640` — `/clear` in daemon mode calls nonexistent RPC `caelus.clear_session` (`CONFIRMED`)**  
   `CaelusREPL.handle_slash_command` sends `self.client.call("caelus.clear_session", ...)` and catches/ignores all exceptions (`cli.py:640-642`). There is no `caelus.clear_session` handler in `src/caelus/ipc/server.py`, so the daemon returns `-32601 Method not found`, the CLI swallows it, and prints `"Conversation history cleared."` while daemon state remains intact.

---

## Phase 2: Seams (IPC & Tauri Commands)

Automated cross-check across `desktop/src/**/*.{ts,tsx}`, `desktop/src-tauri/src/{lib,ipc}.rs`, `src/caelus/cli.py`, `src/caelus/ipc/client.py`, and `src/caelus/ipc/server.py`:

- **React `invoke(...)` calls:** 73 unique commands — **0 missing Rust handlers**, **0 unregistered in `generate_handler![]`**.
- **Rust `#[tauri::command]` handlers:** 95 total (all 95 registered in `generate_handler![]`).
- **Rust/Python client → Python server RPCs:** 1 real missing server handler (`caelus.clear_session`, above). (`caelus.exe` is a binary filename string at `lib.rs:1785,1793`; `caelus.test_err` is inside a unit test at `ipc.rs:1668`.)

### Rust Tauri Commands Never Invoked by React (22)

| Command | Location | Status |
|---|---|---|
| `capture_screen_context` | `desktop/src-tauri/src/lib.rs:857` | Wired end-to-end (Rust → Python), unused by React UI |
| `check_provider_status` | `desktop/src-tauri/src/lib.rs:1286` | Unused by React |
| `exit_application` | `desktop/src-tauri/src/lib.rs:1688` | Unused by React |
| `export_memories` | `desktop/src-tauri/src/lib.rs:2047` | Wired end-to-end, unused by React UI |
| `get_active_role` | `desktop/src-tauri/src/lib.rs:532` | Unused by React |
| `get_obsidian_status` | `desktop/src-tauri/src/lib.rs:639` | Unused by React |
| `get_pending_approvals` | `desktop/src-tauri/src/lib.rs:1604` | Unused by React (approvals rely solely on push event; missed push before mount won't hydrate) |
| `get_resource_status` | `desktop/src-tauri/src/lib.rs:598` | Unused by React |
| `get_telegram_settings` | `desktop/src-tauri/src/lib.rs:920` | Wired end-to-end, **no React UI** |
| `get_usage_summary` | `desktop/src-tauri/src/lib.rs:587` | Wired end-to-end, unused by React |
| `get_voice_settings` | `desktop/src-tauri/src/lib.rs:1730` | Unused by React |
| `list_audio_devices` | `desktop/src-tauri/src/lib.rs:1720` | Unused by React |
| `list_backups` | `desktop/src-tauri/src/lib.rs:259` | Unused by React |
| `list_voices` | `desktop/src-tauri/src/lib.rs:1725` | Unused by React |
| `preview_obsidian_vault` | `desktop/src-tauri/src/lib.rs:945` | Unused by React |
| `query_knowledge_graph` | `desktop/src-tauri/src/lib.rs:805` | Wait: check `ResearchPage.tsx:66` — it IS invoked dynamically via `invoke<{...}>("query_knowledge_graph")` (`ResearchPage.tsx:66` matched by regex only if generic wasn't nested; re-verified below) |
| `save_companion_position` | `desktop/src-tauri/src/lib.rs:54` | Unused by React |
| `set_obsidian_sync_mode` | `desktop/src-tauri/src/lib.rs:644` | Unused by React |
| `start_drag_companion` | `desktop/src-tauri/src/lib.rs:1159` | Unused by React |
| `test_cloud_provider` | `desktop/src-tauri/src/lib.rs:501` | Unused by React |
| `trigger_ptt` | `desktop/src-tauri/src/lib.rs:1695` | Unused by React |
| `update_telegram_settings` | `desktop/src-tauri/src/lib.rs:925` | Wired end-to-end, **no React UI** |

### Python Server RPC Handlers Not Called by Rust or CLI/Client (4)

- `caelus.get_companion` (`src/caelus/ipc/server.py:822`)
- `caelus.list_models` (`src/caelus/ipc/server.py:900`) — Rust calls Ollama HTTP directly in `list_ollama_models` (`lib.rs:1401`)
- `caelus.test_openrouter` (`src/caelus/ipc/server.py:1057`) — legacy alias for `caelus.test_cloud_provider`
- `caelus.voice_status` (`src/caelus/ipc/server.py:1262`)

### Mock/Simulated Data & Swallowed Errors

- **Simulated dev fallback (`CONFIRMED`):** `desktop/src/App.tsx:880` and `desktop/src/components/companion/CompanionWindow.tsx:577` emit fake `"Acknowledged: ... Turn executed by local intelligence runtime."` messages when not running inside Tauri (`!isTauri`). Safe for browser dev preview, must not be mistaken for live daemon output.
- **Swallowed errors (`CONFIRMED`):** 56+ empty `catch {}` or `.catch(() => {})` sites across `desktop/src/App.tsx` (23 sites), `CompanionWindow.tsx` (12), `IntegrationsPage.tsx` (4), `MemoryPage.tsx` (3), `SettingsPage.tsx` (4), `VaultPage.tsx` (4), `OnboardingFlow.tsx` (3), `Header.tsx` (1), `ModelsPage.tsx` (1), `ObservatoryPage.tsx` (1), `ConversationPage.tsx` (2).

---

## Phase 3: Reachability

### Python Modules (`src/caelus`)

Computed via AST + string-literal import graph seeded from `caelus.__main__`, `caelus.cli`, `caelus.app`, `caelus.core.service`, `caelus.ipc.server`.

| Status | Path | Notes |
|---|---|---|
| **DEAD** | `src/caelus/tasks/runner.py` | 27-line compatibility re-export of `tasks/executor.py`. 0 hits in `src/` or `desktop/`. |
| **TEST-ONLY** | `src/caelus/memory/sqlite.py` | 6-line alias re-exporting `sqlite_store.py`. |
| **TEST-ONLY** | `src/caelus/memory/store.py` | 6-line alias re-exporting `sqlite_store.py`. |
| **TEST-ONLY** | `src/caelus/orchestrator.py` | 46-line alias re-exporting `agent/orchestrator.py` + `detect_planning_intent`. |
| **TEST-ONLY** | `src/caelus/tools/worktree.py` | 117-line sandboxed git worktree helper using `WindowsProcessGuard` Profile B. 0 hits in `src/` or `desktop/` — not registered in `ToolRegistry` or `ExecutionFirewall`. |
| **RUNTIME-DEAD (via `app.py`)** | `src/caelus/core/bridge.py` | Only imported by `app.py:16` (`CaelusApp`) and `tasks/ui_bridge.py:14`. `app.main()` never instantiates `CaelusApp`; it spawns `caelus-desktop.exe` + `caelus daemon start`. |
| **CLI-ONLY / LEGACY** | `src/caelus/security/audit.py` | Only imported by `cli.py:45` and `security/__init__.py:10`; `AuditLogger` is superseded by tamper-evident `AuditLedger` (`audit_ledger.py`). |

### React / TypeScript Files (`desktop/src`)

Unreachable from `desktop/src/main.tsx` (`CONFIRMED`):

- `desktop/src/components/characters/pixel/CelestialDefinitions.ts`
- `desktop/src/components/characters/pixel/CelestialPixelCanvas.tsx`
- `desktop/src/components/characters/pixel/PixelEngine.ts`
- `desktop/src/components/characters/thena/ThenaSpriteMatrix.ts`
- `desktop/src/components/dashboard/Footer.tsx`
- `desktop/src/components/dashboard/pages/OverviewPage.tsx`
- `desktop/src/components/dashboard/pages/PlannedModulePage.tsx`

*(Note from Phase 2 regex refinement: `ResearchPage.tsx:66` DOES invoke `query_knowledge_graph` using a multiline TypeScript generic `invoke<{...}>`, so actual unused-by-React Rust commands are **21**, not 22.)*

---

## Phase 4: Duplicates & Recommended Keepers

| Overlapping Group | Comparison | Keep | Reason |
|---|---|---|---|
| `src/caelus/agent/orchestrator.py` vs `src/caelus/orchestrator.py` | `orchestrator.py` (46 lines) is a pure compatibility re-export of `agent/orchestrator.py` (1,324 lines). | **Keep `src/caelus/agent/orchestrator.py`** | Single source of truth; drop root shim once test imports migrate. |
| `src/caelus/agent/supervisor.py` vs `src/caelus/tasks/*` | **Not duplicates.** `SubagentSupervisor` (`supervisor.py:118`) runs bounded, depth-limited (`MAX_DELEGATION_DEPTH = 2`) specialist role subagents synchronously inside a turn. `tasks/{planner,executor,storage}.py` runs persisted multi-step DAG task plans with retries and recovery. | **Keep both** | Distinct responsibilities (ephemeral hierarchical delegation vs persistent DAG plans). |
| `sqlite.py` vs `store.py` vs `sqlite_store.py` | `sqlite.py` (6 lines) and `store.py` (6 lines) are pure `import *` aliases of `sqlite_store.py`. | **Keep `src/caelus/memory/sqlite_store.py`** | Eliminate two pointless re-export shims after updating test imports. |
| `audit.py` vs `audit_ledger.py` | `audit.py` (43 lines) is an unsigned JSONL appender (`AuditLogger`) imported only at `cli.py:45`. `audit_ledger.py` is the active DPAPI hash-chained tamper-evident ledger used by `ExecutionFirewall` and `CaelusCoreService`. | **Keep `src/caelus/security/audit_ledger.py`** | Drop `audit.py` (or keep solely as thin test shim); never use unsigned JSONL for security auditing. |
| `process_guard.py` vs `crates/caelus-sandbox` | **Not duplicates.** `process_guard.py:326` (`find_caelus_sandbox_exe`) delegates execution to the compiled Rust `caelus-sandbox.exe` Win32 Job Object runner when available. | **Keep both** | Python policy/allowlist wrapper + Rust OS-level Job Object enforcer. |
| Companion logic in Python vs React | Python (`companions/personality.py`, `roles.py`) holds authoritative system prompts, Kokoro voice IDs, learned traits, and RBAC policies. React (`OverviewPage.tsx:29-34`, `CelestialCharacters.tsx`) holds display labels, archetypes, and canvas rendering. | **Keep split (Python = behavior/RBAC, React = presentation)** | Move display metadata (`archetype`, `voice` label) to a single RPC payload if drift becomes an issue. |
| `TasksPage.tsx`, `TasksProjectsPage.tsx`, `ProjectsPage.tsx` | **Not duplicates.** `TasksProjectsPage.tsx:11-62` is a clean 63-line tab container switching between `TasksPage` (DAG planner) and `ProjectsPage` (workspace file index + Profile B check buttons). | **Keep all three** | Well-factored composition. |

---

## Phase 5: Goals Gap Matrix

| Goal | Status | Evidence |
|---|---|---|
| **Claude Code-quality CLI harness** | **PARTIAL** | Rich REPL, streaming IPC turns, `grep_search`/`glob_files`/`edit_file`/`read_file`/`write_file`, `run_build_tests`, tool firewall & approval prompts exist (`src/caelus/cli.py`, `src/caelus/tools/`). Gaps: `/clear` silently fails against daemon (`cli.py:640` → missing `caelus.clear_session`), `worktree.py` is unwired, and `app.py:310` crashes on missing `os` import. |
| **Self-improvement** | **PARTIAL** | `LearningsLedger` (`src/caelus/memory/learnings.py:48`), `ProceduralSkillStore`, `AutoDreamConsolidator`, `SelfCritiqueGate`, and companion learned traits exist and are wired into `CaelusCoreService`. |
| **Computer and browser control** | **PARTIAL** | Win32 UIA (`uia.py`), OCR (`ocr.py`), SoM grounding (`som_grounding.py`), abort event (`ctrl+alt+escape`), and Playwright `BrowserSessionManager` (`src/caelus/tools/browser.py:25`, ≤3 tabs, SSRF checks, injection classifier) all exist and are gated by `ExecutionFirewall`. Live reliability not executed in this read-only audit (`SUSPECTED` fragile on arbitrary desktop apps/sites). |
| **Local models first with cloud fallback** | **WORKING** | `ModelGateway` defaults strictly to `RoutingPolicy.LOCAL_ONLY` (`cli.py:157`, `service.py:293`), with explicit opt-in cloud fallback, multi-provider presets (`openrouter`, `gemini`, `nvidia`, `freellmapi`), `ResourceGovernor`, and `CostLedger`. |
| **Multi-agent when needed** | **PARTIAL** | `SubagentSupervisor` (`src/caelus/agent/supervisor.py:118`) enforces `MAX_DELEGATION_DEPTH = 2`, local concurrency cap 1 / cloud cap 3, and per-role RBAC via `delegate_subtasks`. Wired into `service.py` and `ResearchPage.tsx:71`. |
| **Email and work automation** | **ABSENT** | 0 hits for `email`, `imap`, `smtp`, `gmail`, `outlook` across `src/caelus/**/*.py`. Proactive rule engine (`core/proactive.py`) exists for generic triggers. |
| **WhatsApp or Telegram chat** | **PARTIAL** | Telegram is implemented (`src/caelus/core/messaging_bridge.py:33`, DPAPI keyring token, fail-closed int allowlist, HMAC-signed inline approval callbacks) and has Rust commands (`get_telegram_settings`, `update_telegram_settings` at `lib.rs:920-925`), **but no React settings UI invokes them**. WhatsApp: **ABSENT** (0 hits in `src/caelus/`). |

---

## Phase 6: Repository Hygiene (`git ls-files`)

- **Total tracked files:** 310 (`git ls-files`).
- **Databases (`.db`, `.sqlite`, `.sqlite3`, `-wal`, `-shm`):** None tracked (`CONFIRMED`).
- **Model weights / checkpoints (`.ckpt`, `.pt`, `.pth`, `.onnx`, `.safetensors`, `.gguf`):** None tracked (`CONFIRMED`).
- **Secrets / keys (`.env`, `.pem`, `.key`, `.pfx`, `.p12`):** None tracked (`CONFIRMED`). Only `desktop/src/tokens.css` and `tests/test_secret_protection.py` matched keyword substrings.
- **`docs/`, `.caelus/`, `eval_runs/`:** None tracked (`CONFIRMED`). Only `data/lexicon.json` and 5 scripts under `scripts/` are tracked.
- **Uncommitted working-tree changes present (not touched by this audit):** 10 modified files + 1 untracked test (`tests/test_s13_run_python_script.py`) corresponding to the pre-audit fixes.

---

## Top 10 Findings (Ranked by User Impact)

| # | Severity | Effort | Confidence | Finding & Location | Smallest Fix | How to Verify |
|---|---|---|---|---|---|---|
| 1 | **Critical** | S | CONFIRMED | Desktop launcher crashes with `NameError: name 'os' is not defined` in `_ensure_daemon_running()` when daemon isn't already running (`src/caelus/app.py:310`). | Add `import os` at top of `src/caelus/app.py`. | Run `python -c "import caelus.app; print(caelus.app.os)"` and launch with daemon stopped. |
| 2 | **High** | S | CONFIRMED | Daemon PTT voice turns crash at end of reply with `AttributeError: 'list' object has no attribute 'strip'` (`src/caelus/core/service.py:3062-3064` calls `_speak_sentence(tail)` where `SentenceSplitter.flush()` returns `List[str]`). | Iterate `for sent in splitter.flush(): await _speak_sentence(sent)`. | Unit test `_run_ptt_capture` with a trailing sentence lacking terminal punctuation. |
| 3 | **High** | S | CONFIRMED | CLI `/clear` silently fails in daemon mode because `src/caelus/ipc/server.py` has no `caelus.clear_session` handler (`src/caelus/cli.py:640-642` swallows the error and prints "cleared"). | Add `elif method == "caelus.clear_session":` handler in `server.py` calling `self.core_service.clear_session(session_id)`, and surface errors in `cli.py`. | Send `caelus.clear_session` over `NamedPipeClient` and assert history is empty on next turn. |
| 4 | **Medium** | M | CONFIRMED | Telegram bridge backend & Tauri commands (`get_telegram_settings`, `update_telegram_settings`, `lib.rs:920-925`) are built, but no React UI exposes them. | Add a Telegram config panel in `IntegrationsPage.tsx` calling the existing Tauri commands. | Toggle Telegram settings in UI and verify config persists without touching raw keyring/JSON. |
| 5 | **Medium** | S | CONFIRMED | `get_pending_approvals` (`lib.rs:1604`) is never called by React; approval requests emitted before the dashboard WebView mounts can be missed. | Call `invoke("get_pending_approvals")` on mount in `App.tsx` and hydrate modal queue. | Queue a pending approval before mounting main window and confirm modal renders it. |
| 6 | **Medium** | S | CONFIRMED | `read_obsidian_note` / `list_obsidian_notes` (`lib.rs:978-1135`) read vault files directly from Rust, bypassing Python `QuarantineMode` and `AuditLedger`. | Gate both commands on daemon quarantine status (or route through Python RPCs). | Enable quarantine mode and verify Obsidian direct read commands return an error. |
| 7 | **Medium** | S | CONFIRMED | `src/caelus/tools/worktree.py` (117 lines, sandboxed git worktree helper) is fully implemented and tested but unreachable from `ToolRegistry` / `ExecutionFirewall`. | Register `create_worktree` / `remove_worktree` in `ToolRegistry` or delete if deferred. | Run `caelus` coding turn and confirm tool appears in `tool_search("worktree")`. |
| 8 | **Low** | S | CONFIRMED | 56+ empty `catch {}` / `.catch(() => {})` blocks across `desktop/src/` (23 in `App.tsx`, 12 in `CompanionWindow.tsx`) hide IPC failures silently. | Log caught IPC errors with `console.warn` and surface critical failures in UI status banner. | Trigger a disconnected-daemon IPC call and verify error is logged/visible instead of silent. |
| 9 | **Low** | S | CONFIRMED | 7 unreachable React/TS files (`OverviewPage.tsx`, `PlannedModulePage.tsx`, `Footer.tsx`, 4 legacy pixel sprite files) and 5 unreachable Python files (`tasks/runner.py`, `memory/sqlite.py`, `memory/store.py`, `orchestrator.py`, `core/bridge.py` runtime-dead). | Remove dead legacy files and update test imports to canonical modules (`sqlite_store`, `agent.orchestrator`). | Re-run reachability script and `pytest`. |
| 10 | **Low** | S | CONFIRMED | 19–20 wired Tauri commands (e.g. `capture_screen_context`, `export_memories`, `get_usage_summary`, `get_resource_status`, `list_backups`, `list_audio_devices`, `list_voices`, `get_voice_settings`) have no React UI caller. | Either expose them in existing pages (`SettingsPage`, `MemoryPage`, `ObservatoryPage`) or trim unused commands. | Re-run the Rust↔React seam check script. |

---

## 3 Highest-Value Missing Features (Building on Existing Code)

1. **Email / Calendar Automation Tool Pack (IMAP/SMTP or Gmail API + Proactive Rules):** `core/proactive.py`, `ExecutionFirewall`, DPAPI keyring storage, and `ApprovalManager` already exist. Adding read-only email triage + draft-with-approval tools closes the biggest **ABSENT** goal with minimal new infrastructure.
2. **Telegram Settings & Approval Status UI + WhatsApp/Bridge Adapter Interface:** `TelegramBridge` (`messaging_bridge.py`) and its Tauri commands (`lib.rs:920-925`) are already built end-to-end. Adding the React settings card plus extracting a tiny `MessagingChannel` protocol makes adding WhatsApp later straightforward.
3. **Interactive Coding Worktree Mode (CLI + Dashboard):** Wire the already-built `src/caelus/tools/worktree.py` (Profile B sandboxed git worktree) into `ToolRegistry` and `SubagentSupervisor` so Architect subagents can run parallel edits/tests safely in isolated branches without dirtying the user's working tree.

---

*End of read-only audit. Stopping here and awaiting your approval before making any changes.*
