# SHAMU Phase 3 Implementation Plan — Native Desktop GUI & Standalone EXE Application

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a native Windows 11 desktop GUI for SHAMU using PySide6 (Qt6) featuring a floating companion window, system tray integration, global Push-to-Talk hotkey, 3-Tier Security Approval Modal, and package it into a standalone Windows `.exe` executable (`dist/shamu.exe`).

**Architecture:** A native Qt6 application built with PySide6 that uses asynchronous worker threads and Qt `Signal`/`Slot` mechanics to communicate with the SHAMU Controller, Model Gateway, and Voice Pipeline. The UI conforms to Windows 11 Fluent dark styling with rounded corners. The 3-Tier Security Firewall intercepts high-risk operations (e.g. arbitrary PowerShell commands) and surfaces a modal approval dialog before execution. PyInstaller is configured via `shamu.spec` with `--noconsole` and Windows manifest settings to compile the entire assistant into an independent `.exe` application.

**Tech Stack:** Python 3.12, `PySide6>=6.7.0`, `pyinstaller>=6.5.0`, `pywin32`, Windows UI Automation, Qt6 Signals/Slots.

**Spec:** [`docs/research/SHAMU_ARCHITECTURE_PROPOSAL.md`](../research/SHAMU_ARCHITECTURE_PROPOSAL.md) and [`docs/research/SECURITY_REVIEW.md`](../research/SECURITY_REVIEW.md).

## Global Constraints

- **Native Windows GUI:** Must use PySide6 (Qt6), not web browsers (Electron/webview) or Tkinter.
- **Stand-alone EXE:** Must provide a build configuration (`shamu.spec`) that packages SHAMU into a native Windows `.exe` with an application icon and `--noconsole` window mode.
- **Security Invariant:** Any Tier 3 tool action (file deletion, arbitrary shell commands) must display the interactive approval modal with exact parameters; execution blocks until the user clicks "Approve".
- **Zero Freeze:** All LLM streaming, speech recognition, and audio synthesis must run in non-blocking worker threads; the Qt GUI main thread must never hang or stutter.
- **System Tray Presence:** Minimizing or closing the window docks SHAMU to the Windows System Tray; double-clicking or pressing the global hotkey restores focus.

## Review Focus

1. **Qt Main Thread Freezing:** Heavy CTranslate2 transcription or HTTP streaming must not block the Qt UI event loop.
2. **Modal Dialog Focus Stealing:** The Tier 3 security approval modal must appear as a prominent topmost dialog without being obscured behind other windows.
3. **Global Hotkey Background Capture:** `Win + Space` or `Ctrl + Shift + Space` must register at the Windows OS level via `RegisterHotKey` so it triggers even when another application has foreground focus.
4. **PyInstaller Asset Bundling:** Required data assets, themes, and dependencies must be correctly mapped in `shamu.spec` so the compiled `.exe` runs on a clean Windows machine without missing DLL errors.
5. **Clean Exit:** Exiting via the System Tray context menu must cleanly terminate all background threads, release audio devices, and close network sockets.

---

## Tasks

### Task 1: Desktop GUI & Packaging Dependencies

**Files:**
- Modify: `pyproject.toml`
- Test: `tests/test_security_protocols.py`

- [ ] **Step 1:** Add `PySide6>=6.7.0` and `pyinstaller>=6.5.0` to `pyproject.toml`.
- [ ] **Step 2:** Install dependencies into `.venv`.
- [ ] **Step 3:** Commit Task 1: `git commit -m "chore: add PySide6 and PyInstaller dependencies"`.

---

### Task 2: 3-Tier Security Firewall & Audit System

**Files:**
- Create: `src/shamu/security/firewall.py`
- Create: `src/shamu/security/audit.py`
- Create: `src/shamu/security/__init__.py`
- Test: `tests/test_firewall.py`

- [ ] **Step 1:** Write unit tests in `tests/test_firewall.py` verifying:
  - Tier 1 actions (`read_file`, `list_directory`, `get_system_metrics`) are classified as SAFE (auto-executed).
  - Tier 2 actions (`write_file` in workspace, `open_url`) are classified as LOW_RISK (audited).
  - Tier 3 actions (`powershell_exec`, `delete_file`, `kill_process`) are classified as HIGH_RISK (require confirmation).
  - Path traversal attempts outside workspace escalate to Tier 3.
  - JSON-Lines audit log recording.
- [ ] **Step 2:** Implement `SecurityFirewall` in `src/shamu/security/firewall.py`.
- [ ] **Step 3:** Implement `AuditLogger` in `src/shamu/security/audit.py`.
- [ ] **Step 4:** Run `pytest tests/test_firewall.py` and verify all tests pass.
- [ ] **Step 5:** Commit Task 2: `git commit -m "feat(security): implement 3-Tier Permission Firewall and audit logger"`.

---

### Task 3: Windows 11 Fluent Theme & Floating Companion Window

**Files:**
- Create: `src/shamu/ui/theme.py`
- Create: `src/shamu/ui/window.py`
- Create: `src/shamu/ui/__init__.py`
- Test: `tests/test_ui_window.py`

- [ ] **Step 1:** Write unit test in `tests/test_ui_window.py` verifying `MainWindow` initialization, widget creation, and Qt signal dispatch.
- [ ] **Step 2:** Implement Windows 11 dark theme stylesheet in `src/shamu/ui/theme.py`.
- [ ] **Step 3:** Implement `MainWindow` in `src/shamu/ui/window.py` (chat message area, status pill, push-to-talk button, input field).
- [ ] **Step 4:** Run `pytest tests/test_ui_window.py` and verify pass.
- [ ] **Step 5:** Commit Task 3: `git commit -m "feat(ui): implement PySide6 companion window and Fluent dark theme"`.

---

### Task 4: Windows System Tray & Native Global Hotkey Listener

**Files:**
- Create: `src/shamu/ui/tray.py`
- Create: `src/shamu/ui/hotkey.py`
- Test: `tests/test_hotkey.py`

- [ ] **Step 1:** Write unit tests in `tests/test_hotkey.py` verifying hotkey registration and signal emission.
- [ ] **Step 2:** Implement `SystemTrayIcon` in `src/shamu/ui/tray.py` with custom status icons and context menu.
- [ ] **Step 3:** Implement native Windows hotkey hook (`RegisterHotKey` via ctypes/pywin32) in `src/shamu/ui/hotkey.py`.
- [ ] **Step 4:** Run `pytest tests/test_hotkey.py` and verify pass.
- [ ] **Step 5:** Commit Task 4: `git commit -m "feat(ui): implement system tray and native global hotkey listener"`.

---

### Task 5: Interactive Security Approval Modal

**Files:**
- Create: `src/shamu/ui/modal.py`
- Test: `tests/test_modal.py`

- [ ] **Step 1:** Write unit test in `tests/test_modal.py` verifying `ApprovalModal` displays exact tool name, arguments, and emits approve/deny signals.
- [ ] **Step 2:** Implement `ApprovalModal(QDialog)` in `src/shamu/ui/modal.py` with parameter review box and 30-second countdown timer.
- [ ] **Step 3:** Run `pytest tests/test_modal.py` and verify pass.
- [ ] **Step 4:** Commit Task 5: `git commit -m "feat(ui): implement interactive Tier 3 approval dialog modal"`.

---

### Task 6: Unified Desktop Application Entrypoint

**Files:**
- Create: `src/shamu/app.py`
- Modify: `pyproject.toml`
- Test: `tests/test_app_integration.py`

- [ ] **Step 1:** Write integration test in `tests/test_app_integration.py` verifying full application lifecycle.
- [ ] **Step 2:** Implement `ShamuApp` in `src/shamu/app.py` wiring `MainWindow`, `SystemTrayIcon`, `GlobalHotkey`, `VoicePipeline`, and `SecurityFirewall`.
- [ ] **Step 3:** Update `pyproject.toml` to expose `shamu-gui = shamu.app:main`.
- [ ] **Step 4:** Run full test suite: `pytest -v`.
- [ ] **Step 5:** Commit Task 6: `git commit -m "feat(app): implement unified PySide6 desktop application runner"`.

---

### Task 7: Standalone Windows EXE Compilation Spec & Build Script

**Files:**
- Create: `shamu.spec`
- Create: `scripts/build_exe.py`
- Create: `assets/icon.ico` (or programmatic icon generator)

- [ ] **Step 1:** Create `shamu.spec` with PyInstaller analysis, binaries, hidden imports (`sounddevice`, `onnxruntime`, `ctranslate2`, `keyring.backends.Windows`), and `--noconsole` flag.
- [ ] **Step 2:** Create `scripts/build_exe.py` that automates building `dist/shamu/shamu.exe`.
- [ ] **Step 3:** Run test build verification.
- [ ] **Step 4:** Final commit for Phase 3: `git commit -m "release: add native Windows standalone EXE packaging"`.

