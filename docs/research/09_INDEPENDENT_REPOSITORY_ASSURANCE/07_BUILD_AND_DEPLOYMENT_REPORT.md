# S.H.A.M.U. — Build, Packaging & Deployment Verification

**Document**: 07_BUILD_AND_DEPLOYMENT_REPORT.md  
**Scope**: PyInstaller, Dependency Manifests, Executable Packaging, and Windows Native Distribution  
**Commit Baseline**: `218dbca`  
**Review Status**: Independent Release Engineering Review  

---

## 1. Dependency Manifest & Environment Assessment

The repository defines its dependencies in `pyproject.toml` and lockfile.
An audit of declared dependencies against imports in `src/shamu/` revealed:

### 1.1 Missing Explicit Dependencies
- **`win32ctypes` / `pywin32`**: Used extensively in `src/shamu/security/process_guard.py` (Win32 Job Objects, `CreateJobObject`, `AssignProcessToJobObject`). If not explicitly pinned, automated standalone builds on clean Windows runners will fail to resolve native Win32 API symbols.
- **`sounddevice` & `soundfile`**: Present in environment, but native PortAudio DLLs (`portaudio.dll`, `libsndfile.dll`) must be explicitly packaged for standalone execution.

### 1.2 Deprecated or Inconsistent Packages
- In test environments, `pytest-asyncio` configuration triggers mode warnings because `asyncio_mode = auto` is not explicitly set in `pyproject.toml`.

---

## 2. PyInstaller Specification Audit (`shamu.spec`)

An examination of `shamu.spec` identified several risks that prevent successful standalone distribution:

### 2.1 Single vs Dual Executable Architecture
Currently, `shamu.spec` targets a single console window:
- Launching the GUI from a console-mode binary displays an undesirable black terminal window behind the PySide6 UI.
- Running CLI commands with `console=False` swallows stdout/stderr.

**Required Solution**: S.H.A.M.U. requires two build targets:
1. `SHAMU.exe` (`console=False`): The desktop GUI launcher.
2. `shamu-cli.exe` (`console=True`): The terminal REPL / scriptable automation runner.

### 2.2 Missing Hidden Imports & Binary Assets
When packaged with PyInstaller, the following runtime components fail to load unless explicitly added to `datas` or `hiddenimports`:
- `silero_vad` PyTorch weights (`.onnx` / `.pt` files).
- `sentence_transformers` tokenizer assets and model files.
- PySide6 Qt platform plugins (`platforms/qwindows.dll`, styles, icons).
- Piper TTS voice ONNX models and configurations (`voices/*.onnx`, `voices/*.json`).

---

## 3. Windows Native Installation & Runtime Layout

To ensure compliance with Windows application standards:
1. **User Data Directory**:
   - Application configuration and runtime state must not be saved to `C:\Program Files\SHAMU`.
   - Runtime state must reside in `%LOCALAPPDATA%\SHAMU` (e.g. `C:\Users\<User>\AppData\Local\SHAMU\`).
   - SQLite databases, audit trails, and DPAPI master keys must be located here.
2. **Code Signing**:
   - Unsigned executables will trigger Windows SmartScreen warnings ("Windows protected your PC").
   - Code signing certificates or local developer certificate self-signing instructions must be provided in release documentation.

---

## 4. Release Engineering Checklist

- [ ] Update `pyproject.toml` to declare `pywin32` and `win32ctypes`.
- [ ] Configure `pytest.ini` / `pyproject.toml` with `asyncio_mode = "auto"`.
- [ ] Refactor `shamu.spec` into a dual-target build script.
- [ ] Implement asset bundling for Silero VAD and Piper voice models.
- [ ] Add an end-to-end smoke test script verifying that packaged `.exe` boots without Python installed.
