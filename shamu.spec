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
    datas=[],
    hiddenimports=[
        'shamu',
        'shamu.ui',
        'shamu.ui.window',
        'shamu.ui.tray',
        'shamu.ui.hotkey',
        'shamu.ui.modal',
        'shamu.ui.theme',
        'shamu.speech',
        'shamu.speech.audio_capture',
        'shamu.speech.vad',
        'shamu.speech.stt',
        'shamu.speech.tts',
        'shamu.speech.sentence_splitter',
        'shamu.speech.pipeline',
        'shamu.gateway',
        'shamu.gateway.ollama_provider',
        'shamu.gateway.openrouter_provider',
        'shamu.gateway.router',
        'shamu.security',
        'shamu.security.firewall',
        'shamu.security.audit',
        'shamu.config',
        'shamu.types',
        'shamu.protocols',
        'keyring.backends.Windows',
        'sounddevice',
        'onnxruntime',
        'faster_whisper',
        'ctranslate2',
        'rich',
        'httpx',
        'pydantic',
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

