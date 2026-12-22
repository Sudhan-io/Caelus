# CAELUS — Hermes Skills, Self-Evolution & Voice-Driven Screen/App Control Plan

## Grounded Observations (Verified Codebase Baseline & Adversarial Audit Findings)
1. **Procedural Skills & Memory:** `src/caelus/memory/procedural.py` (`ProceduralSkillStore`) induces JSON workflows into `procedural_skills` (`memory.db`) and replays via `ExecutionFirewall.execute_tool`. `CaelusCoreService._rebind_memory_store` (`service.py:1711-1736`) currently omits `self.procedural_store` after `backup_restore()`.
2. **DLP & PathGuard Invariants:**
   - `CloudEgressDLP._PRIVATE_ENVELOPE_RE` (`egress_dlp.py:19-23`) currently matches any `<retrieved_context ...>` block if `egress="private"` appears in the message, and unescaped `</retrieved_context>` could break out early.
   - `WindowsPathGuard.PROTECTED_DIRECTORY_NAMES` (`path_guard.py:121-125`) intentionally blocks `.caelus`, so internal `cfg.data_dir` stores (`core_memory`, `skills`) must use dedicated scoped store APIs rather than generic workspace path guards.
   - `service.py:1408, 1488` rebuilds `history[0]` (`Role.SYSTEM`) per turn, and `extract_user_query` (`hybrid.py:125-130`) only strips `UNTRUSTED_CONTEXT_OPEN`; private scratchpads belong in `Role.SYSTEM`.
3. **Desktop & Screen Control:** `uia.py:387` defines `uia_click_element(x, y, button="left", ...)` (checked by `ToolRegistry` `additionalProperties: False` and `ToolExecutor`). Physical input tools (`uia_click_element`, `uia_type_field`) are `TIER_3_HIGH_IMPACT` with `requires_double_confirmation=True`, and `lib.rs:2147` reads `(x, y)` for `AnnotationOverlay`. `ocr.py` currently returns plain text without `BoundingRect` coordinates.
4. **Voice / PTT Baseline Bugs:** `service.py:2265` `_run_ptt_capture` calls non-existent `self.execute_turn(...)` instead of `dispatch_turn`, `PushToTalkCapture.cancel()` clears `self._chunks` on key-up instead of transcribing buffered audio, and `lib.rs` + `CompanionWindow.tsx` can double-trigger PTT.
5. **Security & CSP:** `log_scrubber.py` lacks a `/bot\d+:[A-Za-z0-9_-]+` pattern for Telegram URLs, and `tauri.conf.json:59` CSP (`img-src 'self' data: blob:`) requires `data:`/`blob:` previews rather than `file://`.

---

## Recommended Quality-First Split (4 Independent Milestones)

To maximize quality, testability, and zero regressions, execute in 4 focused milestones (commit + verify after each):

1. **Milestone A — Hermes Skills, Core Scratchpad & DLP (`E-01`):** `CloudEgressDLP` selective private redaction, `CoreScratchpad` (`USER.md` / `MEMORY.md`), and `SkillMarkdownRegistry` (`SKILL.md`).
2. **Milestone B — Self-Evolutionary SkillBank & Reflexion (`E-02`):** `LearningsLedger`, `ProceduralSkillStore` versioned repair, `_rebind_memory_store` fix, and trajectory export.
3. **Milestone C — Screen, Mouse, Keyboard & Hybrid SoM Control (`E-03` + `E-04`):** Extended UIA mouse/keyboard/scroll/drag/hotkey/clipboard tools + `SomGroundingEngine` + `uia_click_mark` + `verify_visual_change`.
4. **Milestone D — Voice OS Control, Screen Context UI & Telegram Bridge (`E-05` + `E-06` + `E-07` + `E-08`):** PTT pipeline fix, `VoiceStopGuard`, `VoiceCommandRouter`, `"Look at My Screen"`, `MemoryPage` evolution UI, and fail-closed Telegram bridge.

---

## Dependency-Ordered Implementation Plan (8 Tasks: `E-01` – `E-08`)

### Task 1 (`E-01`): Hermes-Compatible `SKILL.md` Loader/Exporter, Core Scratchpad (`USER.md` / `MEMORY.md`) & DLP Hardening
- **Files:** `src/caelus/memory/skill_markdown.py` *(new)*, `src/caelus/memory/core_scratchpad.py` *(new)*, `src/caelus/security/egress_dlp.py`, `src/caelus/core/service.py`, `pyproject.toml`
- **Changes:**
  - Declare `pillow` (and `pyyaml` if used; or reuse deterministic frontmatter parser) in `pyproject.toml`.
  - Fix `CloudEgressDLP` (`egress_dlp.py`) so only `<retrieved_context\b[^>]*\begress\s*=\s*["']private["'][^>]*>...</retrieved_context>` envelopes are redacted when `allow_cloud_vault=False` (preserving sibling non-private blocks).
  - Implement `CoreScratchpad` rooted strictly under `cfg.data_dir / "core_memory"` (never hardcoded `~/.caelus`, using atomic temp-replace writes without triggering `.caelus` `WindowsPathGuard` denial), managing bounded `USER.md` (<= 2000 chars) and `MEMORY.md` (<= 3000 chars), escaping `</retrieved_context>`, and injecting into `Role.SYSTEM` (`history[0]`) with `<retrieved_context egress="private">`.
  - Implement `SkillMarkdownRegistry` under `cfg.data_dir / "skills"` (`agentskills.io` `SKILL.md` format) with lazy index injection (`name: description`) and full-body loading on match.
- **Verification:** `.\.venv\Scripts\python.exe -m pytest tests/test_evolution_skills.py -k "skill_md or scratchpad or dlp" -v`

### Task 2 (`E-02`): Reflexion `.learnings/` Ledger, Evolutionary SkillBank & Restore Rebinding
- **Files:** `src/caelus/memory/learnings.py` *(new)*, `src/caelus/memory/procedural.py`, `src/caelus/memory/sqlite_store.py`, `src/caelus/tasks/executor.py`, `src/caelus/core/service.py`
- **Changes:**
  - Migrate `procedural_skills` (`failure_count INTEGER DEFAULT 0`, `last_error TEXT`, `version INTEGER DEFAULT 1`) and add `learnings` table in `memory.db`, updating `ProceduralSkill` slots, `ON CONFLICT` upsert, and `induce_from_plan`.
  - Route `ProceduralSkillStore` / `LearningsLedger` writes through `SQLiteMemoryStore` writer/lock pattern, and rebind both `self.procedural_store` and `self.learnings_ledger` inside `CaelusCoreService._rebind_memory_store` (`service.py:1711-1736`).
  - Record structured failure reflections on step/replay failures and support evolutionary repair (`replan_failed_step` -> verify via `TaskExecutor` + `verify_postcondition` -> promote `version + 1` only if all steps pass `ExecutionFirewall`).
  - Add secret-scrubbed `export_trajectories()` (`log_scrubber.py`).
- **Verification:** `.\.venv\Scripts\python.exe -m pytest tests/test_evolution_skills.py -k "reflexion or evolutionary or rebind" -v`

### Task 3 (`E-03`): Full Mouse, Keyboard, Hotkey, Scroll & Clipboard Primitives (Tier 3 Safe)
- **Files:** `src/caelus/tools/uia.py`, `src/caelus/security/tool_registry.py`, `src/caelus/security/firewall.py`, `src/caelus/companions/roles.py`, `src/caelus/tasks/executor.py`
- **Changes:**
  - Extend `uia_click_element(x, y, button="left", ...)` to accept `button in ("left", "right", "double")` — preserving signature compatibility for all existing callers and tests.
  - Add `uia_scroll`, `uia_drag`, `uia_hotkey` (all `TIER_3_HIGH_IMPACT` with `requires_double_confirmation=True`, preserving `<10ms` `is_abort_signaled()`, `verify_target_not_self_or_protected`, and `_is_password_control`), plus `clipboard_read` (Tier 1, wrapped in `InjectionClassifier.wrap_untrusted_content` + `scrub_secrets_from_string`) and `clipboard_write` (Tier 2).
  - Explicitly wire all new tools into `firewall.py` `TIER_3_TOOLS` & Quarantine checks, `executor.py` `known_tier2_or_3`, and `roles.py` RBAC (`ARCHITECT` / `ADVISOR` / `COMPANION` / `SCHOLAR`).
- **Verification:** `.\.venv\Scripts\python.exe -m pytest tests/test_som_desktop_voice.py -k "primitives or tier3" -v`

### Task 4 (`E-04`): Hybrid UIA + Set-of-Mark (SoM) Visual Grounding & Before/After Visual Diff
- **Files:** `src/caelus/tools/som_grounding.py` *(new)*, `src/caelus/tools/ocr.py`, `src/caelus/tools/vision_capture.py`, `src/caelus/tools/uia.py`, `src/caelus/security/tool_registry.py`, `src/caelus/security/firewall.py`, `src/caelus/security/permission_explainer.py`
- **Changes:**
  - Extend `WindowsOcrEngine` (`ocr.py`) with optional word/line `BoundingRect` extraction for non-UIA controls.
  - Implement `SomGroundingEngine` combining UIA bounding boxes + OCR boxes, rendering numbered Set-of-Mark tags (`[1]`, `[2]`, ...) onto PNG via `Pillow`, and returning `_multimodal_image_url` (`orchestrator.py:952-995`) + compact `{mark_id -> {x, y, label}}` map.
  - Register `screen_som_annotate` (Tier 1) and `uia_click_mark(mark_id, button="left")` (`TIER_3_HIGH_IMPACT`, `requires_double_confirmation=True`). Resolve `mark_id` -> `(x, y)` **before** `ApprovalManager.request_approval` so `AnnotationOverlay` (`lib.rs:2147`) and `permission_explainer.py` display exact screen coordinates.
  - Add lightweight `verify_visual_change(before_png, after_png)` check with monitor-bounds safety and no persistence of transient screenshots.
- **Verification:** `.\.venv\Scripts\python.exe -m pytest tests/test_som_desktop_voice.py -k "som or visual_diff" -v`

### Task 5 (`E-05`): Fix PTT Pipeline + Spoken `"Stop"` Guard, Voice Fast-Path & Spoken Approvals
- **Files:** `src/caelus/speech/voice_commands.py` *(new)*, `src/caelus/speech/audio_capture.py`, `src/caelus/speech/pipeline.py`, `src/caelus/core/service.py`, `desktop/src-tauri/src/lib.rs`, `desktop/src/components/companion/CompanionWindow.tsx`
- **Changes:**
  - Fix `_run_ptt_capture` (`service.py:2257-2268`) to invoke `dispatch_turn` + TTS playback (replacing broken `execute_turn`), add `stop_and_flush()` on `PushToTalkCapture` so key-up transcribes buffered audio instead of clearing `_chunks`, and deduplicate `lib.rs` vs `CompanionWindow.tsx` PTT triggers.
  - Add `VoiceStopGuard` (exact/anchored abort phrases like `"stop caelus"`, `"cancel action"`, `"abort"` avoiding false-positives like `"stop docker"`) calling `signal_abort_event(user_sid)` + `VoicePipeline.interrupt()`.
  - Add `VoiceCommandRouter` fast-path for direct OS/app commands routed strictly through `ExecutionFirewall`.
  - Add spoken confirmation helper that pauses mic capture during TTS playback (preventing speaker-to-mic echo self-approval) and preserves `NamedPipeServer._ipc_approval_handler` + Tier 3 `double_confirmed=True`.
- **Verification:** `.\.venv\Scripts\python.exe -m pytest tests/test_som_desktop_voice.py -k "voice or ptt" -v`

### Task 6 (`E-06`): `"Look at My Screen"` Context Capture (`Ctrl+Alt+S`) + UI Workflows Tab
- **Files:** `src/caelus/core/service.py`, `src/caelus/ipc/server.py`, `desktop/src-tauri/src/lib.rs`, `desktop/src/App.tsx`, `desktop/src/components/dashboard/pages/ConversationPage.tsx`, `desktop/src/components/dashboard/pages/MemoryPage.tsx`
- **Changes:**
  - Add `caelus.capture_screen_context` RPC + `capture_screen_context` Tauri command targeting the **last non-CAELUS foreground window** (avoiding `verify_target_not_self_or_protected` self-focus rejection) and returning UIA/OCR/SoM summary + `data:image/png;base64,...` preview (CSP-compliant) + multimodal image attachment support in `send_prompt` / `_handle_dispatch_turn`.
  - Add **Screen** button in `ConversationPage.tsx` composer + `Ctrl+Alt+S` shortcut (avoiding `Ctrl+Shift+V` paste-plain-text conflict).
  - Upgrade `MemoryPage.tsx` "Saved Workflows" tab to display `version`, `failure_count`, `SKILL.md` export/import, and `.learnings/` reflections.
- **Verification:** `Set-Location desktop; npm run build` & `cargo test --workspace --manifest-path desktop\src-tauri\Cargo.toml`

### Task 7 (`E-07`): Optional Messaging Gateway Bridge (Telegram) with Fail-Closed Security
- **Files:** `src/caelus/security/log_scrubber.py`, `src/caelus/core/messaging_bridge.py` *(new)*, `src/caelus/config.py`, `src/caelus/core/service.py`
- **Changes:**
  - Add `/bot\d+:[A-Za-z0-9_-]+` scrub pattern in `log_scrubber.py` first.
  - Add `MessagingBridgeConfig` (`telegram_enabled: bool = False`, `allowed_chat_ids: list[int]`) with `"telegram_bot"` token stored exclusively in DPAPI `keyring`.
  - Fail closed when `allowed_chat_ids` is empty/`None`, validate `type(id) is int`, check both `chat.id` and `from.id`, bind `session_id` per `chat_id`, cap turns to `COMPANION_ROLE`, respect `quarantine_mode`, support 64-byte HMAC-bound Telegram inline-button approvals (requiring explicit confirmation for Tier 3) when desktop IPC is offline, and cancel polling cleanly in `CaelusCoreService.stop()`.
- **Verification:** `.\.venv\Scripts\python.exe -m pytest tests/test_evolution_skills.py -k "telegram_bridge or scrub" -v`

### Task 8 (`E-08`): Full Verification Gate
- **Commands:**
  1. `.\.venv\Scripts\python.exe -m pytest tests/test_evolution_skills.py tests/test_som_desktop_voice.py -v --tb=short`
  2. `.\.venv\Scripts\python.exe scripts/run_evals.py`
  3. `.\.venv\Scripts\python.exe -m pytest tests/test_phase4_roles_supervisor.py tests/test_phase5_browser_desktop.py tests/test_phase6_proactive_mcp.py tests/test_phase7_cognition_skills.py -q --tb=short`
  4. `cargo test --workspace --manifest-path desktop\src-tauri\Cargo.toml`
  5. `Set-Location desktop; npm run build`
