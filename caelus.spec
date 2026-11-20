# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification file for building standalone CAELUS Windows executables.

Builds dual targets:
- Caelus.exe: Standalone Windows GUI application (no CMD console flash)
- caelus-cli.exe: Standalone Windows CLI application (console mode)
"""

import sys
from pathlib import Path
from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)
from PyInstaller.utils.hooks.qt import get_qt_library_info

block_cipher = None

project_dir = Path.cwd()
src_dir = str(project_dir / "src")

# ---------------------------------------------------------
# Dynamic Assets & Data Files
# ---------------------------------------------------------
datas = []

# Project data assets
lexicon_file = project_dir / "data" / "lexicon.json"
if lexicon_file.exists():
    datas.append((str(lexicon_file), "data"))
data_dir = project_dir / "data"
if data_dir.exists():
    datas.append((str(data_dir), "data"))

# Dynamic ML / Speech assets (Silero VAD ONNX models, etc.)
datas += collect_data_files("faster_whisper")
datas += collect_data_files("onnxruntime")
datas += collect_data_files("_sounddevice_data")
try:
    datas += collect_data_files("_soundfile_data")
except Exception:
    pass

# Project icons / UI assets if present
assets_dir = project_dir / "assets"
if assets_dir.exists():
    datas.append((str(assets_dir), "assets"))

# Desktop companion WebEngine assets (HTML/JS/CSS/SFX)
desktop_web_dir = Path(src_dir) / "caelus" / "desktop" / "web"
if desktop_web_dir.exists():
    datas.append((str(desktop_web_dir), "caelus/desktop/web"))

# Deduplicate datas
datas = list({(str(src), dst): (src, dst) for src, dst in datas}.values())

# ---------------------------------------------------------
# Native Binaries & DLLs
# ---------------------------------------------------------
binaries = []
binaries += collect_dynamic_libs("onnxruntime")
binaries += collect_dynamic_libs("_sounddevice_data")
try:
    binaries += collect_dynamic_libs("_soundfile_data")
except Exception:
    pass

# PySide6 Qt plugins (styles, platforms, iconengines, imageformats)
try:
    qt_info = get_qt_library_info("PySide6")
    for plugin in ["styles", "platforms", "iconengines", "imageformats"]:
        binaries += qt_info.collect_plugins(plugin)
except Exception:
    pass

# Deduplicate binaries
binaries = list({(str(src), dst): (src, dst) for src, dst in binaries}.values())

# ---------------------------------------------------------
# Hidden Imports
# ---------------------------------------------------------
hiddenimports = [
    # Core caelus modules
    "caelus",
    "caelus.app",
    "caelus.cli",
    "caelus.config",
    "caelus.protocols",
    "caelus.types",
    "caelus.__main__",
    # Agent orchestrator
    "caelus.agent",
    "caelus.agent.orchestrator",
    # Gateway
    "caelus.gateway",
    "caelus.gateway.ollama_provider",
    "caelus.gateway.openrouter_provider",
    "caelus.gateway.router",
    # Memory
    "caelus.memory",
    "caelus.memory.context_compactor",
    "caelus.memory.embedding",
    "caelus.memory.hybrid",
    "caelus.memory.sqlite_store",
    # Security
    "caelus.security",
    "caelus.security.approval_manager",
    "caelus.security.audit",
    "caelus.security.audit_ledger",
    "caelus.security.firewall",
    "caelus.security.path_guard",
    "caelus.security.process_guard",
    "caelus.security.tool_registry",
    # Speech
    "caelus.speech",
    "caelus.speech.audio_capture",
    "caelus.speech.lexicon",
    "caelus.speech.pipeline",
    "caelus.speech.sentence_splitter",
    "caelus.speech.stt",
    "caelus.speech.tts",
    "caelus.speech.vad",
    # UI
    "caelus.ui",
    "caelus.ui.hotkey",
    "caelus.ui.modal",
    "caelus.ui.theme",
    "caelus.ui.tray",
    "caelus.ui.window",
    # Windows native & PyWin32
    "win32api",
    "win32gui",
    "win32con",
    "win32process",
    "win32security",
    "pywintypes",
    "pythoncom",
    # Keyring & WinVault
    "keyring",
    "keyring.backends",
    "keyring.backends.Windows",
    # Third-party native/runtime libs
    "psutil",
    "uiautomation",
    "sqlite3",
    "sounddevice",
    "soundfile",
    "_sounddevice_data",
    "_soundfile_data",
    "onnxruntime",
    "faster_whisper",
    "ctranslate2",
    "rich",
    "httpx",
    "pydantic",
    "numpy",
    "fastembed",
    "PySide6",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
]

# Collect all win32ctypes submodules dynamically
try:
    hiddenimports += collect_submodules("win32ctypes")
except Exception:
    pass

# Collect all caelus submodules
try:
    hiddenimports += collect_submodules("caelus")
except Exception:
    pass

hiddenimports = sorted(list(set(hiddenimports)))

# ---------------------------------------------------------
# GUI Analysis & Executable Target (Caelus.exe)
# ---------------------------------------------------------
a_gui = Analysis(
    ['src/caelus/app.py'],
    pathex=[src_dir],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'notebook', 'scipy'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz_gui = PYZ(a_gui.pure, a_gui.zipped_data, cipher=block_cipher)

exe_gui = EXE(
    pyz_gui,
    a_gui.scripts,
    [],
    exclude_binaries=True,
    name='Caelus',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,  # Standalone Windows GUI application (no CMD prompt window)
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# ---------------------------------------------------------
# CLI Analysis & Executable Target (caelus-cli.exe)
# ---------------------------------------------------------
a_cli = Analysis(
    ['src/caelus/cli.py'],
    pathex=[src_dir],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'notebook', 'scipy'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz_cli = PYZ(a_cli.pure, a_cli.zipped_data, cipher=block_cipher)

exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    [],
    exclude_binaries=True,
    name='caelus-cli',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,  # Standalone Windows Console CLI application
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# ---------------------------------------------------------
# Unified Distribution Folder
# ---------------------------------------------------------
coll = COLLECT(
    exe_gui,
    a_gui.binaries,
    a_gui.zipfiles,
    a_gui.datas,
    exe_cli,
    a_cli.binaries,
    a_cli.zipfiles,
    a_cli.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Caelus',
)
