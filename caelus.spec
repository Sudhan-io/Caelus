# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification file for building standalone CAELUS Windows executables.

Builds active Windows packaging targets:
- caelus.exe: Lean standalone console CLI application (--onefile)
- caelus-daemon: Background core service sidecar (--onedir)
"""

from pathlib import Path
from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

block_cipher = None

project_dir = Path.cwd()
src_dir = str(project_dir / "src")

# ---------------------------------------------------------
# Shared Excludes (unused dev/test/GUI/ML bloat)
# ---------------------------------------------------------
COMMON_EXCLUDES = [
    "PySide6",
    "PyQt5",
    "PyQt6",
    "tkinter",
    "matplotlib",
    "seaborn",
    "notebook",
    "jupyter",
    "jupyter_core",
    "jupyter_client",
    "ipykernel",
    "IPython",
    "debugpy",
    "jedi",
    "sphinx",
    "pytest",
    "pytest_asyncio",
    "black",
    "ruff",
    "mypy",
    "scipy",
    "torch",
    "torchaudio",
    "torchvision",
    "torch.testing",
    "tensorflow",
    "keras",
    "tensorboard",
    "numba",
    "llvmlite",
    "cv2",
    "playwright",
    "sklearn",
    "pandas",
    "pyarrow",
    "spacy",
    "blis",
    "thinc",
    "sympy",
    "streamlit",
    "altair",
    "pydeck",
    "ortools",
    "clang",
    "lightgbm",
    "pymupdf",
    "fitz",
    "librosa",
    "soxr",
    "audioread",
    "pydub",
    "imageio_ffmpeg",
    "yt_dlp",
    "spotdl",
    "pymongo",
    "redis",
    "sqlalchemy",
    "SQLAlchemy",
    "fastapi",
    "uvicorn",
    "flask",
    "Flask",
    "transformers",
    "chromadb",
    "sentence_transformers",
    "nvidia",
    "triton",
]

# CLI does not load daemon-only speech, audio, ONNX, vision, or embedding stacks.
CLI_EXCLUDES = sorted(
    set(COMMON_EXCLUDES)
    | {
        "numpy",
        "PIL",
        "faster_whisper",
        "ctranslate2",
        "onnxruntime",
        "kokoro",
        "kokoro_onnx",
        "phonemizer",
        "espeakng_loader",
        "sounddevice",
        "soundfile",
        "_sounddevice_data",
        "_soundfile_data",
        "pyaudio",
        "av",
        "tokenizers",
        "huggingface_hub",
        "fastembed",
        "uiautomation",
        "comtypes",
        "watchdog",
        "segments",
        "language_tags",
        "joblib",
    }
)

# ---------------------------------------------------------
# Dynamic Assets & Data Files
# ---------------------------------------------------------
project_datas = []

lexicon_file = project_dir / "data" / "lexicon.json"
if lexicon_file.exists():
    project_datas.append((str(lexicon_file), "data"))
data_dir = project_dir / "data"
if data_dir.exists():
    project_datas.append((str(data_dir), "data"))

assets_dir = project_dir / "assets"
if assets_dir.exists():
    project_datas.append((str(assets_dir), "assets"))

project_datas = list({(str(src), dst): (src, dst) for src, dst in project_datas}.values())

# Daemon-only ML / Speech assets (Silero VAD, Whisper, Kokoro ONNX, phonemizer)
daemon_datas = list(project_datas)
daemon_datas += collect_data_files("faster_whisper")
daemon_datas += collect_data_files("onnxruntime")
daemon_datas += collect_data_files("_sounddevice_data")
try:
    daemon_datas += collect_data_files("_soundfile_data")
except Exception:
    pass

for _pkg in ("kokoro_onnx", "phonemizer", "espeakng_loader", "segments", "language_tags"):
    try:
        daemon_datas += collect_data_files(_pkg)
    except Exception:
        pass

daemon_datas = list({(str(src), dst): (src, dst) for src, dst in daemon_datas}.values())

# ---------------------------------------------------------
# Native Binaries & DLLs (daemon only)
# ---------------------------------------------------------
daemon_binaries = []
daemon_binaries += collect_dynamic_libs("onnxruntime")
daemon_binaries += collect_dynamic_libs("_sounddevice_data")
try:
    daemon_binaries += collect_dynamic_libs("_soundfile_data")
except Exception:
    pass

daemon_binaries = list({(str(src), dst): (src, dst) for src, dst in daemon_binaries}.values())

# ---------------------------------------------------------
# Hidden Imports
# ---------------------------------------------------------
core_hiddenimports = [
    # Core caelus modules
    "caelus",
    "caelus.cli",
    "caelus.config",
    "caelus.protocols",
    "caelus.types",
    "caelus.__main__",
    # Agent orchestrator
    "caelus.agent",
    "caelus.agent.orchestrator",
    # Companions
    "caelus.companions",
    "caelus.companions.roles",
    # Gateway
    "caelus.gateway",
    "caelus.gateway.ollama_provider",
    "caelus.gateway.openrouter_provider",
    "caelus.gateway.router",
    # IPC
    "caelus.ipc",
    "caelus.ipc.client",
    # Memory
    "caelus.memory",
    "caelus.memory.backup",
    "caelus.memory.context_compactor",
    "caelus.memory.core_scratchpad",
    "caelus.memory.embedding",
    "caelus.memory.hybrid",
    "caelus.memory.sqlite_store",
    "caelus.memory.tombstones",
    # Security
    "caelus.security",
    "caelus.security.approval_manager",
    "caelus.security.audit",
    "caelus.security.audit_ledger",
    "caelus.security.firewall",
    "caelus.security.log_scrubber",
    "caelus.security.path_guard",
    "caelus.security.process_guard",
    "caelus.security.tool_registry",
    # Tasks & Tools
    "caelus.tasks",
    "caelus.tools",
    "caelus.tools.ripgrep",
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
    # Lightweight runtime libs
    "psutil",
    "sqlite3",
    "rich",
    "httpx",
    "pydantic",
]

try:
    core_hiddenimports += collect_submodules("win32ctypes")
except Exception:
    pass

cli_hiddenimports = sorted(set(core_hiddenimports))

daemon_hiddenimports = list(core_hiddenimports) + [
    # Speech
    "caelus.speech",
    "caelus.speech.audio_capture",
    "caelus.speech.lexicon",
    "caelus.speech.pipeline",
    "caelus.speech.sentence_splitter",
    "caelus.speech.stt",
    "caelus.speech.tts",
    "caelus.speech.vad",
    # Daemon-only native/runtime libs
    "uiautomation",
    "sounddevice",
    "soundfile",
    "_sounddevice_data",
    "_soundfile_data",
    "onnxruntime",
    "faster_whisper",
    "ctranslate2",
    "kokoro_onnx",
    "phonemizer",
    "espeakng_loader",
    "numpy",
    "fastembed",
]

try:
    daemon_hiddenimports += collect_submodules("caelus")
except Exception:
    pass

daemon_hiddenimports = sorted(set(daemon_hiddenimports))

# ---------------------------------------------------------
# CLI Analysis & Lean Standalone Executable Target (caelus.exe, --onefile)
# ---------------------------------------------------------
a_cli = Analysis(
    ['src/caelus/cli.py'],
    pathex=[src_dir],
    binaries=[],
    datas=project_datas,
    hiddenimports=cli_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=CLI_EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz_cli = PYZ(a_cli.pure, a_cli.zipped_data, cipher=block_cipher)

exe_cli = EXE(
    pyz_cli,
    a_cli.scripts,
    a_cli.binaries,
    a_cli.zipfiles,
    a_cli.datas,
    [],
    name='caelus',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,  # Standalone Windows Console CLI application
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

# ---------------------------------------------------------
# Daemon Sidecar Target (caelus-daemon.exe, --onedir)
# ---------------------------------------------------------
a_daemon = Analysis(
    ['scripts/daemon_entry.py'],
    pathex=[src_dir],
    binaries=daemon_binaries,
    datas=daemon_datas,
    hiddenimports=daemon_hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=COMMON_EXCLUDES,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz_daemon = PYZ(a_daemon.pure, a_daemon.zipped_data, cipher=block_cipher)

exe_daemon = EXE(
    pyz_daemon,
    a_daemon.scripts,
    [],
    exclude_binaries=True,
    name='caelus-daemon',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll_daemon = COLLECT(
    exe_daemon,
    a_daemon.binaries,
    a_daemon.zipfiles,
    a_daemon.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='caelus-daemon',
)
