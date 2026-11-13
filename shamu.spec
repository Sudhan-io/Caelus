# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification file for building standalone SHAMU Windows .exe"""

import sys
from pathlib import Path

block_cipher = None

project_dir = Path.cwd()
src_dir = str(project_dir / "src")

a = Analysis(
    ['src/shamu/app.py'],
    pathex=[src_dir],
    binaries=[],
    datas=[('data/lexicon.json', 'data')],
    hiddenimports=[
        'shamu',
        'shamu.app',
        'shamu.cli',
        'shamu.config',
        'shamu.protocols',
        'shamu.types',
        'shamu.__main__',
        'shamu.gateway',
        'shamu.gateway.ollama_provider',
        'shamu.gateway.openrouter_provider',
        'shamu.gateway.router',
        'shamu.memory',
        'shamu.memory.context_compactor',
        'shamu.memory.embedding',
        'shamu.memory.hybrid',
        'shamu.memory.sqlite_store',
        'shamu.security',
        'shamu.security.approval_manager',
        'shamu.security.audit',
        'shamu.security.audit_ledger',
        'shamu.security.firewall',
        'shamu.security.path_guard',
        'shamu.security.process_guard',
        'shamu.security.tool_registry',
        'shamu.speech',
        'shamu.speech.audio_capture',
        'shamu.speech.lexicon',
        'shamu.speech.pipeline',
        'shamu.speech.sentence_splitter',
        'shamu.speech.stt',
        'shamu.speech.tts',
        'shamu.speech.vad',
        'shamu.ui',
        'shamu.ui.hotkey',
        'shamu.ui.modal',
        'shamu.ui.theme',
        'shamu.ui.tray',
        'shamu.ui.window',
        'keyring.backends',
        'keyring.backends.Windows',
        'psutil',
        'uiautomation',
        'sqlite3',
        'sounddevice',
        'onnxruntime',
        'faster_whisper',
        'ctranslate2',
        'rich',
        'httpx',
        'pydantic',
        'numpy',
        'fastembed',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['tkinter', 'matplotlib', 'notebook', 'scipy'],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='SHAMU',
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

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='SHAMU',
)

