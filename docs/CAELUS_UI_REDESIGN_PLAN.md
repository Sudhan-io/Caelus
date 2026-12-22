 # CAELUS — UI Integration Fixes & Product UX Redesign Plan

## Grounded Observations (Verified Code Facts)

1. **`CompanionWindow.tsx:422`:** Calls `invoke("open_dashboard")`, which is absent from `desktop/src-tauri/src/lib.rs:2225-2307` (`focus_main_dashboard` is registered instead).
2. **`CompanionWindow.tsx:128-132`:** Listens on `caelus://turn-event` for `event.payload?.kind === "reset"`, whereas `lib.rs:411-429` and `App.tsx:714` emit/check `event: "reset"`.
3. **`get_kg_subgraph` Parameter Mismatch:**
   - `desktop/src-tauri/src/lib.rs:612-624` requires `node_id: String` and forwards `{"node_id": node_id, "depth": ...}`.
   - `src/caelus/ipc/server.py:1273` reads `params.get("entity")` (ignoring `"node_id"`!).
   - `MemoryPage.tsx:84-86` calls `invoke("get_kg_subgraph", { limit: 50 })` (omitting `nodeId`).
4. **Dropped `PROACTIVE_NOTIFICATION` Events:**
   - `src/caelus/core/proactive.py:292, 429` emits `"PROACTIVE_NOTIFICATION"`, but `desktop/src-tauri/src/lib.rs:2168-2185` has no `match` arm for it and no React component listens for it.
5. **Payload Normalization Gaps:**
   - `ContextualInspector.tsx:64` checks `Array.isArray(list)` on `query_memory`, while `MemoryPage.tsx:72` supports `{ memories?: MemoryItem[] } | MemoryItem[]`.
   - `VaultPage.tsx:256-258` passes flat `{ obsidian_vault_path, obsidian_enabled }` to `complete_onboarding`, whereas `OnboardingFlow.tsx:425-428` passes `{ obsidian: { enabled, vault_path } }`.
6. **Voice PTT (`caelus://ptt-triggered`):**
   - `lib.rs:1601, 1935, 1989` emits `caelus://ptt-triggered` / `caelus://ptt-released`, and `src/caelus/ipc/server.py:1247-1266` already exposes `caelus.voice_ptt_start`, `caelus.voice_ptt_stop`, and `caelus.voice_listen_once`, but neither `App.tsx` nor `CompanionWindow.tsx` invokes them when PTT fires.
7. **Navigation & Page Duplication:**
   - `Sidebar.tsx` + `App.tsx` currently expose 13 routes (`overview`, `conversation`, `tasks`, `vault`, `memory`, `research`, `agents`, `models`, `integrations`, `projects`, `observatory`, `guide`, `settings`).
   - `ProjectsPage.tsx:27-41` duplicates `TasksPage`; `SettingsPage.tsx:115-137` duplicates `ObservatoryPage`; `VaultPage`, `ResearchPage`, and `MemoryPage` overlap across KG/Audit.
   - `ConversationPage.tsx` allows switching Companion & Specialist Role, but has no inline Model/Privacy switcher or clickable `@` file attach button.

---

## Implementation Plan (8 Bite-Sized, Verifiable Tasks)

### Task 1 (`U-01`): Fix Rust/Python IPC & Event Push Contracts
- **Files:** `desktop/src-tauri/src/lib.rs`, `src/caelus/ipc/server.py`, `src/caelus/core/service.py`
- **Changes:**
  - In `lib.rs:612-624`, make `node_id: Option<String>` optional (`Option<String>`) and add `limit: Option<u32>` on `get_kg_subgraph`, forwarding `{"entity": node_id.unwrap_or_default(), "depth": depth.unwrap_or(2), "limit": limit.unwrap_or(40)}`.
  - In `src/caelus/ipc/server.py:1273`, accept `params.get("entity") or params.get("node_id") or ""` for backward compatibility, and ensure `CaelusCoreService.get_kg_subgraph("")` returns top `kg_nodes`/`kg_edges` when `entity` is empty.
  - In `lib.rs:2168-2185`, add `"PROACTIVE_NOTIFICATION" => app_handle_push.emit("caelus://proactive-notification", data.clone())` and `"APPROVAL_REQUEST"` handling in `EventPush` if emitted as an event.
  - In `lib.rs`, add `voice_ptt_start` / `voice_ptt_stop` (or `voice_listen_once`) Tauri commands delegating to `caelus.voice_ptt_start` / `caelus.voice_ptt_stop` and register them in `generate_handler![]`.
- **Verification:** `cargo test --workspace --manifest-path desktop\src-tauri\Cargo.toml` & `.\.venv\Scripts\python.exe -m pytest tests/test_phase4_roles_supervisor.py tests/test_phase6_proactive_mcp.py -q`.

### Task 2 (`U-02`): Fix `CompanionWindow`, `ContextualInspector`, and `VaultPage` Bugs
- **Files:** `desktop/src/components/companion/CompanionWindow.tsx`, `desktop/src/components/dashboard/ContextualInspector.tsx`, `desktop/src/components/dashboard/pages/VaultPage.tsx`
- **Changes:**
  - `CompanionWindow.tsx:422`: replace `invoke("open_dashboard")` with `invoke("focus_main_dashboard")`.
  - `CompanionWindow.tsx:128-132`: check `(event.payload?.event || event.payload?.kind) === "reset"`.
  - `CompanionWindow.tsx:164-171`: wire `caelus://ptt-triggered` -> `invoke("voice_ptt_start")` and `caelus://ptt-released` -> `invoke("voice_ptt_stop")` (with graceful fallback if audio hardware unavailable).
  - `ContextualInspector.tsx:64-68`: normalize `query_memory` response (`Array.isArray(res) ? res : res?.memories || []`).
  - `VaultPage.tsx:256-258`: pass `{ obsidian: { enabled: true, vault_path: clean } }` to `complete_onboarding`.
- **Verification:** `Set-Location desktop; npm run build`.

### Task 3 (`U-03`): Consolidate Primary Navigation to 4 Calm Destinations + Settings & Guide Drawers
- **Files:** `desktop/src/components/dashboard/Sidebar.tsx`, `desktop/src/components/dashboard/Header.tsx`, `desktop/src/App.tsx`, `desktop/src/components/modals/CommandPaletteModal.tsx`, `desktop/src/components/dashboard/ContextualInspector.tsx`, `desktop/src/components/dashboard/pages/GuidePage.tsx`
- **Changes:**
  - Update `DashboardRoute` to `"chat" | "knowledge" | "tasks" | "automations"` and update `Header.tsx:46` (`routeNames`), `GuidePage.tsx` route links, `ContextualInspector.tsx`, and `CommandPaletteModal.tsx` to match.
  - Keep a `resolveRouteTarget(rawRoute)` helper in `App.tsx` for `caelus://navigate` and `localStorage` (`caelus_pending_route`) so legacy route strings (`"overview"`, `"conversation"`, `"vault"`, `"memory"`, `"research"`, `"projects"`, `"observatory"`, `"models"`, `"agents"`, `"integrations"`, `"settings"`, `"guide"`) open the exact destination/tab/drawer seamlessly.
  - Left rail shows 4 primary items (`Chat`, `Knowledge`, `Tasks`, `Automation` with live unread alert badge) + footer utility buttons (`Settings (Ctrl+,)`, `Help & Guide`).
  - Add global `caelus://proactive-notification` listener in `App.tsx` updating unread alert badge and surfacing a subtle dismissible toast with **"View in Automation"** / **"Open in Chat"**.
- **Verification:** `Set-Location desktop; npm run build`.

### Task 4 (`U-04`): Merge `OverviewPage` into `ConversationPage` Empty State + Inline Controls
- **Files:** `desktop/src/components/dashboard/pages/ConversationPage.tsx`, `desktop/src/components/dashboard/pages/OverviewPage.tsx`, `desktop/src/App.tsx`
- **Changes:**
  - Render `OverviewPage`'s calm greeting, active Companion orb/switcher, and 3-4 contextual starter prompt chips inside `ConversationPage` whenever the active thread has 0 messages (so launching CAELUS opens directly into a calm, ready-to-talk workspace instead of an extra landing page).
  - Add compact inline pills in `ConversationPage` for **Model & Privacy Mode** (read/switch local model or gateway policy without leaving Chat), **Attach `@` File** button (triggering the `@` file picker), and **Voice PTT** mic button (`voice_ptt_start` / `voice_ptt_stop`).
  - Clarify `Ctrl+Space` (Summon Companion) vs `Ctrl+Shift+Space` (Hold to Speak) copy accurately.
- **Verification:** `Set-Location desktop; npm run build`.

### Task 5 (`U-05`): Create Unified `KnowledgePage` (`Notes & Graph`, `Scholar Research`, `Memory & Workflows`)
- **Files:** `desktop/src/components/dashboard/pages/KnowledgePage.tsx` *(new)*, `VaultPage.tsx`, `ResearchPage.tsx`, `MemoryPage.tsx`
- **Changes:**
  - Create `KnowledgePage.tsx` with a calm top segmented control (`Notes & Graph` | `Scholar Research` | `Memory & Workflows`).
  - `VaultPage` focuses on Notes browser, Markdown preview, link graph, and "Ask in Chat" / "Investigate in Research" cross-actions (removing duplicate `kg`/`audit` tabs).
  - `ResearchPage` focuses on Scholar synthesis + Vault Health Audit (with direct link to `Notes & Graph` if no vault is configured).
  - `MemoryPage` calls `invoke("get_kg_subgraph", { nodeId: "", limit: 50 })` safely so initial Knowledge Graph concepts load immediately on mount.
- **Verification:** `Set-Location desktop; npm run build`.

### Task 6 (`U-06`): De-duplicate `TasksProjectsPage` (`Task Planner` + `Workspace Files`) & `AutomationPage`
- **Files:** `desktop/src/components/dashboard/pages/TasksProjectsPage.tsx` *(new)*, `desktop/src/components/dashboard/pages/ProjectsPage.tsx`, `desktop/src/components/dashboard/pages/IntegrationsPage.tsx`
- **Changes:**
  - `TasksProjectsPage` combines `TasksPage` (**Task Planner**) and `ProjectsPage` (**Workspace Files & Checks**), removing the duplicate `TasksPage` tab inside `ProjectsPage.tsx`.
  - Keep **Automation** (`IntegrationsPage` proactive view) focused on plain-English Proactive Rules (with customizable interval seconds / vault event / deadline lead minutes) and live Suggestions & Alerts inbox; move raw MCP Server setup into the unified Settings drawer.
- **Verification:** `Set-Location desktop; npm run build`.

### Task 7 (`U-07`): Convert `SettingsPage` into a Searchable Modal/Drawer (`Ctrl+,`) Absorbing Power-User Pages
- **Files:** `desktop/src/components/dashboard/pages/SettingsPage.tsx`, `desktop/src/App.tsx`, `desktop/src/App.css`
- **Changes:**
  - Render `SettingsPage` as a clean overlay modal/drawer (`Ctrl+,`, `Esc` closes and restores exact active view), passing `gatewayPolicy`, `onUpdateGatewayPolicy`, `activeRole`, `onSelectRole`, and `sessionId` from `App.tsx`, with a search filter and 6 clear categories:
    1. **General & Companion** (Name, Theme, Character, Opacity, Hotkeys, Workspace & Vault path pickers directly editable without re-running onboarding)
    2. **Models & Hardware** (`ModelsPage`)
    3. **Agents & Permissions** (`AgentsPage` — role RBAC matrix + delegation runs)
    4. **External Tools (MCP)** (MCP server connect/disconnect & discovered tools)
    5. **Security & Observatory** (`ObservatoryPage`)
    6. **Backups & Diagnostics** (Encrypted `.cbak` backups & diagnostic bundle export)
  - Also convert `GuidePage` to a clean slide-over/modal drawer so the 4-destination rail stays minimal.
- **Verification:** `Set-Location desktop; npm run build`.

### Task 8 (`U-08`): Full Verification Gate
- **Commands:**
  1. `Set-Location desktop; npm run build` (`tsc && vite build`)
  2. `cargo test --workspace --manifest-path desktop\src-tauri\Cargo.toml`
  3. `.\.venv\Scripts\python.exe scripts/run_evals.py`
  4. `.\.venv\Scripts\python.exe -m pytest tests/test_phase4_roles_supervisor.py tests/test_phase6_proactive_mcp.py tests/test_phase7_cognition_skills.py -q --tb=short`
