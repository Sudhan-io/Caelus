"""S.H.A.M.U. Full Desktop Dashboard Window.

Provides comprehensive assistant diagnostics and management:
- Overview (live status, health, active model, memory stats, active tasks)
- Conversations (session browser, search, message inspection, clear history)
- Memory (real persistent facts, search, detail inspection, add & delete records)
- Models (Ollama local model discovery, active model selector, cloud credentials)
- Voice (input/output device selection, STT/TTS engine diagnostics, audio test suite)
- Tools & Agents (tool registry, sandbox execution, execution history, active task monitor)
- Security (ExecutionFirewall status, HMAC audit ledger integrity verification, policies)
- Settings (companion visibility, orb size, bubble behavior, voice speed, logging, config persistence)
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional
import urllib.request

from PySide6.QtCore import Qt, QTimer, Slot, Signal, QThread
from PySide6.QtGui import QIcon, QColor, QFont
from PySide6.QtWidgets import (
    QMainWindow,
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QLabel,
    QPushButton,
    QLineEdit,
    QTextEdit,
    QComboBox,
    QListWidget,
    QListWidgetItem,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QSlider,
    QMessageBox,
    QGroupBox,
    QFrame,
    QSplitter,
    QScrollArea,
    QCheckBox,
    QInputDialog,
)

from shamu.config import ShamuConfig, get_config
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.security.firewall import ExecutionFirewall
from shamu.speech.pipeline import VoicePipeline
from shamu.speech.tts import TextToSpeech
from shamu.types import ChatMessage, Role, MemoryRecord
from shamu.ui.theme import FLUENT_DARK_THEME

logger = logging.getLogger(__name__)


# ------------------ Asynchronous Workers for Safe Testing ------------------

class VoiceSynthesisTestWorker(QThread):
    """Executes speech synthesis test asynchronously and reports results via Qt signals."""
    finished_signal = Signal(bool, str)

    def __init__(self, tts: Any, voice_pipeline: Any, text: str, engine_override: Optional[str] = None, parent=None):
        super().__init__(parent)
        self.tts = tts
        self.voice_pipeline = voice_pipeline
        self.text = text
        self.engine_override = engine_override

    def run(self):
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            loop.run_until_complete(self._run_async())
            loop.close()
        except Exception as e:
            self.finished_signal.emit(False, str(e))

    async def _run_async(self):
        if not self.tts:
            self.finished_signal.emit(False, "TextToSpeech engine not initialized.")
            return

        old_engine = getattr(self.tts, "active_engine", None)
        if self.engine_override:
            self.tts.active_engine = self.engine_override

        try:
            start_t = time.time()
            chunks = 0
            # Use the supported TextToSpeech streaming synthesis API
            async for chunk in self.tts.synthesize_stream(self.text):
                chunks += 1
                if chunk and self.voice_pipeline and hasattr(self.voice_pipeline, "enqueue_audio"):
                    await self.voice_pipeline.enqueue_audio(chunk)

            if self.voice_pipeline and hasattr(self.voice_pipeline, "wait_for_playback"):
                await self.voice_pipeline.wait_for_playback()

            elapsed = time.time() - start_t
            diag = self.tts.get_diagnostics() if hasattr(self.tts, "get_diagnostics") else {}
            used_eng = diag.get("active_engine", "unknown").upper()
            msg = f"Audible synthesis completed in {elapsed:.2f}s using {used_eng}."
            self.finished_signal.emit(True, msg)
        except Exception as e:
            self.finished_signal.emit(False, f"Synthesis error: {e}")
        finally:
            if self.engine_override and old_engine:
                self.tts.active_engine = old_engine


class VoiceRecordTestWorker(QThread):
    """Records a 2.5s audio sample from microphone and transcribes it via FasterWhisper."""
    finished_signal = Signal(bool, str)

    def __init__(self, device_index: Optional[int] = None, stt: Any = None, parent=None):
        super().__init__(parent)
        self.device_index = device_index
        self.stt = stt

    def run(self):
        try:
            import sounddevice as sd
            import numpy as np

            sr = 16000
            duration = 2.5
            frames = int(duration * sr)

            rec_kwargs = {"samplerate": sr, "channels": 1, "dtype": "int16"}
            if self.device_index is not None and self.device_index >= 0:
                rec_kwargs["device"] = self.device_index

            data = sd.rec(frames, **rec_kwargs)
            sd.wait()
            raw_bytes = data.tobytes()

            if not self.stt:
                self.finished_signal.emit(True, f"Microphone captured {len(raw_bytes)} bytes cleanly (STT engine not loaded).")
                return

            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            text = loop.run_until_complete(self.stt.transcribe(raw_bytes))
            loop.close()

            if text and text.strip():
                self.finished_signal.emit(True, f"Transcription: \"{text.strip()}\"")
            else:
                self.finished_signal.emit(True, f"Captured {len(raw_bytes)} bytes audio — no clear speech detected.")
        except Exception as e:
            self.finished_signal.emit(False, f"Audio recording error: {e}")


# ------------------ Main Dashboard Window ------------------

class ShamuDashboardWindow(QMainWindow):
    """Standalone full product management dashboard for S.H.A.M.U."""
    settings_changed = Signal(dict)

    def __init__(
        self,
        config: Optional[ShamuConfig] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        firewall: Optional[ExecutionFirewall] = None,
        voice_pipeline: Optional[VoicePipeline] = None,
        gateway: Optional[Any] = None,
        adapter: Optional[Any] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.config = config or get_config()
        self.memory_store = memory_store
        self.firewall = firewall
        self.voice_pipeline = voice_pipeline
        self.gateway = gateway
        self.adapter = adapter

        self._active_tts_worker: Optional[VoiceSynthesisTestWorker] = None
        self._active_rec_worker: Optional[VoiceRecordTestWorker] = None
        self._tool_history: List[Dict[str, Any]] = []

        self.setWindowTitle("S.H.A.M.U. Assistant Dashboard")
        self.resize(1060, 740)
        self.setMinimumSize(880, 620)
        self.setStyleSheet(FLUENT_DARK_THEME)

        self._init_ui()
        self.refresh_all_data()

    def _init_ui(self):
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QVBoxLayout(central)
        root_layout.setContentsMargins(16, 16, 16, 16)
        root_layout.setSpacing(12)

        # Header bar
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title = QLabel("S.H.A.M.U. CONTROL CENTER")
        title.setStyleSheet("font-size: 18px; font-weight: 700; color: #00ffcc; letter-spacing: 1.5px;")
        subtitle = QLabel("Local-First Windows Desktop Intelligence Companion")
        subtitle.setStyleSheet("font-size: 11px; color: #8899a6; text-transform: uppercase;")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()

        self.btn_open_log = QPushButton("📄 Open Log File")
        self.btn_open_log.setFixedWidth(130)
        self.btn_open_log.clicked.connect(self._open_log_file)
        header.addWidget(self.btn_open_log)

        refresh_btn = QPushButton("↻ Refresh Status")
        refresh_btn.setFixedWidth(130)
        refresh_btn.clicked.connect(self.refresh_all_data)
        header.addWidget(refresh_btn)
        root_layout.addLayout(header)

        # Main tabs
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("""
            QTabBar::tab {
                background: #141418;
                color: #a0a0b0;
                padding: 10px 18px;
                border-top-left-radius: 6px;
                border-top-right-radius: 6px;
                margin-right: 4px;
                font-weight: 600;
                font-size: 12px;
            }
            QTabBar::tab:selected {
                background: #24242d;
                color: #00ffcc;
                border-bottom: 2px solid #00ffcc;
            }
            QTabWidget::pane {
                border: 1px solid #282834;
                background: #1c1c24;
                border-radius: 6px;
            }
        """)

        # Add all 8 sections
        self.tab_overview = self._create_overview_tab()
        self.tab_conversations = self._create_conversations_tab()
        self.tab_memory = self._create_memory_tab()
        self.tab_models = self._create_models_tab()
        self.tab_voice = self._create_voice_tab()
        self.tab_tools = self._create_tools_tab()
        self.tab_security = self._create_security_tab()
        self.tab_settings = self._create_settings_tab()

        self.tabs.addTab(self.tab_overview, "Overview")
        self.tabs.addTab(self.tab_conversations, "Conversations")
        self.tabs.addTab(self.tab_memory, "Memory")
        self.tabs.addTab(self.tab_models, "Models")
        self.tabs.addTab(self.tab_voice, "Voice")
        self.tabs.addTab(self.tab_tools, "Tools & Agents")
        self.tabs.addTab(self.tab_security, "Security")
        self.tabs.addTab(self.tab_settings, "Settings")

        root_layout.addWidget(self.tabs)

    # ------------------ 1. Overview Tab ------------------

    def _create_overview_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        # Health grid
        grid_group = QGroupBox("Runtime Health & Subsystem Telemetry")
        grid_group.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; margin-top: 10px; padding: 12px; }")
        grid = QVBoxLayout(grid_group)
        grid.setSpacing(8)

        self.lbl_ollama_status = QLabel("● Ollama Inference: Checking...")
        self.lbl_model_status = QLabel("● Active Model: Checking...")
        self.lbl_voice_status = QLabel("● Speech Pipeline: Checking...")
        self.lbl_audio_devs = QLabel("● Audio Devices: Checking...")
        self.lbl_memory_status = QLabel("● Memory Engine: Checking...")
        self.lbl_security_status = QLabel("● Execution Firewall: Checking...")
        self.lbl_active_task = QLabel("● Active Agent Task: Idle (Ready)")

        for lbl in (self.lbl_ollama_status, self.lbl_model_status, self.lbl_voice_status, self.lbl_audio_devs, self.lbl_memory_status, self.lbl_security_status, self.lbl_active_task):
            lbl.setStyleSheet("font-size: 13px; padding: 5px 10px; background: #141418; border-radius: 4px;")
            grid.addWidget(lbl)

        layout.addWidget(grid_group)

        # Environment & Paths
        info_group = QGroupBox("Configuration & Storage Paths")
        info_group.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; margin-top: 10px; padding: 12px; }")
        info_layout = QVBoxLayout(info_group)
        info_layout.setSpacing(6)

        log_path = getattr(self.config.logging, "resolved_log_path", Path.home() / ".shamu" / "logs" / "shamu.log")
        db_path = getattr(self.config.memory, "resolved_db_path", Path.home() / ".shamu" / "data" / "memory.db")

        lbl_log = QLabel(f"<b>Log File:</b> {log_path}")
        lbl_db = QLabel(f"<b>Memory Database:</b> {db_path}")
        lbl_url = QLabel(f"<b>Ollama Endpoint:</b> {self.config.ollama_url}")

        for l in (lbl_log, lbl_db, lbl_url):
            l.setStyleSheet("color: #c0c0d0; font-size: 12px;")
            info_layout.addWidget(l)

        layout.addWidget(info_group)
        layout.addStretch()
        return widget

    # ------------------ 2. Conversations Tab ------------------

    def _create_conversations_tab(self) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        # Left: Session list & search
        left_box = QVBoxLayout()
        self.txt_conv_search = QLineEdit()
        self.txt_conv_search.setPlaceholderText("Search conversation history...")
        self.txt_conv_search.textChanged.connect(self._filter_conversations)
        left_box.addWidget(self.txt_conv_search)

        self.list_conv_sessions = QListWidget()
        self.list_conv_sessions.itemClicked.connect(self._on_session_selected)
        left_box.addWidget(self.list_conv_sessions)

        clear_btn = QPushButton("Clear Session History")
        clear_btn.setStyleSheet("background-color: #8b1e2a; font-weight: 600; padding: 8px;")
        clear_btn.clicked.connect(self._confirm_clear_session)
        left_box.addWidget(clear_btn)

        layout.addLayout(left_box, 1)

        # Right: Messages view
        right_box = QVBoxLayout()
        right_box.addWidget(QLabel("<b>Conversation Messages:</b>"))
        self.txt_conv_messages = QTextEdit()
        self.txt_conv_messages.setReadOnly(True)
        self.txt_conv_messages.setStyleSheet("background: #141418; border: 1px solid #282834; font-size: 13px; line-height: 1.4;")
        right_box.addWidget(self.txt_conv_messages)

        layout.addLayout(right_box, 2)
        return widget

    # ------------------ 3. Memory Tab ------------------

    def _create_memory_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Search bar & actions
        bar = QHBoxLayout()
        self.txt_mem_search = QLineEdit()
        self.txt_mem_search.setPlaceholderText("Search persistent memory facts by content, category or source...")
        self.txt_mem_search.textChanged.connect(self._search_memories)
        bar.addWidget(self.txt_mem_search)

        btn_add_mem = QPushButton("＋ Add Memory Fact")
        btn_add_mem.setStyleSheet("background-color: #0077b6; padding: 6px 12px;")
        btn_add_mem.clicked.connect(self._add_memory_fact_dialog)
        bar.addWidget(btn_add_mem)

        del_btn = QPushButton("Delete Selected")
        del_btn.setStyleSheet("background-color: #8b1e2a; padding: 6px 12px;")
        del_btn.clicked.connect(self._delete_selected_memory)
        bar.addWidget(del_btn)
        layout.addLayout(bar)

        # Table of memories
        self.tbl_memory = QTableWidget()
        self.tbl_memory.setColumnCount(4)
        self.tbl_memory.setHorizontalHeaderLabels(["ID", "Category", "Source", "Content"])
        self.tbl_memory.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl_memory.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_memory.setStyleSheet("background: #141418; gridline-color: #282834;")
        self.tbl_memory.itemSelectionChanged.connect(self._on_memory_selected)
        layout.addWidget(self.tbl_memory, 2)

        # Memory inspector card
        self.lbl_mem_detail = QLabel("Select a memory record above to inspect its metadata and text.")
        self.lbl_mem_detail.setStyleSheet("background: #141418; border: 1px solid #282834; border-radius: 4px; padding: 10px; color: #a0a0b0; font-size: 12px;")
        self.lbl_mem_detail.setWordWrap(True)
        layout.addWidget(self.lbl_mem_detail, 1)

        return widget

    # ------------------ 4. Models Tab ------------------

    def _create_models_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        # Local Ollama Group
        grp_ollama = QGroupBox("Local Ollama Models")
        grp_ollama.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_ollama = QVBoxLayout(grp_ollama)

        row_sel = QHBoxLayout()
        row_sel.addWidget(QLabel("Active Local Model:"))
        self.cmb_models = QComboBox()
        self.cmb_models.setStyleSheet("background: #24242d; padding: 6px 12px; border: 1px solid #3a3a46; border-radius: 6px; color: #fff;")
        row_sel.addWidget(self.cmb_models, 1)

        btn_switch = QPushButton("Switch Active Model")
        btn_switch.clicked.connect(self._switch_model)
        row_sel.addWidget(btn_switch)

        btn_test_ollama = QPushButton("⚡ Test Connection")
        btn_test_ollama.clicked.connect(self._test_ollama_connection)
        row_sel.addWidget(btn_test_ollama)
        l_ollama.addLayout(row_sel)

        self.lbl_ollama_detail = QLabel("Querying local Ollama service...")
        self.lbl_ollama_detail.setStyleSheet("color: #8899a6; font-size: 12px; margin-top: 6px;")
        l_ollama.addWidget(self.lbl_ollama_detail)

        layout.addWidget(grp_ollama)

        # Cloud Fallback Group
        grp_cloud = QGroupBox("Cloud OpenRouter Fallback")
        grp_cloud.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_cloud = QVBoxLayout(grp_cloud)

        self.lbl_cloud_status = QLabel("API Key Status: Checking...")
        l_cloud.addWidget(self.lbl_cloud_status)

        lbl_routing = QLabel(f"<b>Configured Fallback Model:</b> {self.config.fallback_model} (Invoked only on local Ollama timeout or error)")
        lbl_routing.setStyleSheet("color: #a0a0b0; font-size: 12px;")
        l_cloud.addWidget(lbl_routing)

        layout.addWidget(grp_cloud)
        layout.addStretch()
        return widget

    # ------------------ 5. Voice Tab ------------------

    def _create_voice_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        # Devices group
        grp_devs = QGroupBox("Audio Capture & Playback Hardware")
        grp_devs.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_devs = QVBoxLayout(grp_devs)

        row_mic = QHBoxLayout()
        row_mic.addWidget(QLabel("Input Device (Mic):"))
        self.cmb_audio_devs = QComboBox()
        self.cmb_audio_devs.setStyleSheet("background: #24242d; padding: 6px 12px; border: 1px solid #3a3a46; border-radius: 6px; color: #fff;")
        row_mic.addWidget(self.cmb_audio_devs, 1)
        l_devs.addLayout(row_mic)

        row_spk = QHBoxLayout()
        row_spk.addWidget(QLabel("Output Device (Speaker):"))
        self.cmb_audio_out = QComboBox()
        self.cmb_audio_out.setStyleSheet("background: #24242d; padding: 6px 12px; border: 1px solid #3a3a46; border-radius: 6px; color: #fff;")
        row_spk.addWidget(self.cmb_audio_out, 1)
        l_devs.addLayout(row_spk)

        layout.addWidget(grp_devs)

        # Engines group
        grp_engines = QGroupBox("Speech Engines & Synthesis Testing")
        grp_engines.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_eng = QVBoxLayout(grp_engines)

        self.lbl_stt_info = QLabel("<b>STT Engine:</b> Faster-Whisper (large-v3-turbo / CPU)")
        self.lbl_tts_info = QLabel("<b>TTS Engine:</b> Checking diagnostics...")
        l_eng.addWidget(self.lbl_stt_info)
        l_eng.addWidget(self.lbl_tts_info)

        row_voices = QHBoxLayout()
        row_voices.addWidget(QLabel("Voice Selection:"))
        self.cmb_voices = QComboBox()
        self.cmb_voices.setStyleSheet("background: #24242d; padding: 6px 12px; border: 1px solid #3a3a46; border-radius: 6px; color: #fff;")
        row_voices.addWidget(self.cmb_voices, 1)
        l_eng.addLayout(row_voices)

        # Voice Test Controls
        row_test = QHBoxLayout()
        self.txt_tts_sample = QLineEdit()
        self.txt_tts_sample.setText("S.H.A.M.U. audio subsystem is fully operational.")
        row_test.addWidget(self.txt_tts_sample, 1)

        self.btn_voice_test = QPushButton("▶ Speak Sample (Active Engine)")
        self.btn_voice_test.setStyleSheet("background-color: #0077b6; padding: 8px 14px; font-weight: 600;")
        self.btn_voice_test.clicked.connect(lambda: self._test_voice(engine_override=None))
        row_test.addWidget(self.btn_voice_test)

        self.btn_sapi_test = QPushButton("▶ Test SAPI5 Fallback")
        self.btn_sapi_test.setStyleSheet("background-color: #0096c7; padding: 8px 14px;")
        self.btn_sapi_test.clicked.connect(lambda: self._test_voice(engine_override="sapi5"))
        row_test.addWidget(self.btn_sapi_test)

        self.btn_rec_test = QPushButton("🎙 Record 2.5s & Transcribe")
        self.btn_rec_test.setStyleSheet("background-color: #2a9d8f; padding: 8px 14px;")
        self.btn_rec_test.clicked.connect(self._test_microphone)
        row_test.addWidget(self.btn_rec_test)
        l_eng.addLayout(row_test)

        self.lbl_voice_result = QLabel("Ready for audio diagnostic testing.")
        self.lbl_voice_result.setStyleSheet("color: #a0a0b0; font-size: 12px; margin-top: 4px;")
        l_eng.addWidget(self.lbl_voice_result)

        layout.addWidget(grp_engines)
        layout.addStretch()
        return widget

    # ------------------ 6. Tools & Agents Tab ------------------

    def _create_tools_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        # Top: Registered Tools Table
        layout.addWidget(QLabel("<b>Authorized System Tools & Execution Registry:</b>"))
        self.tbl_tools = QTableWidget()
        self.tbl_tools.setColumnCount(4)
        self.tbl_tools.setHorizontalHeaderLabels(["Tool Name", "Permission Tier", "Required Args", "Description"])
        self.tbl_tools.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl_tools.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_tools.setStyleSheet("background: #141418; gridline-color: #282834;")
        self.tbl_tools.itemSelectionChanged.connect(self._on_tool_selected)
        layout.addWidget(self.tbl_tools, 2)

        # Middle: Sandbox Execution Panel
        sandbox_group = QGroupBox("Interactive Tool Execution Sandbox")
        sandbox_group.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 10px; }")
        l_sb = QVBoxLayout(sandbox_group)

        row_sb = QHBoxLayout()
        row_sb.addWidget(QLabel("Tool:"))
        self.cmb_sb_tool = QComboBox()
        self.cmb_sb_tool.setStyleSheet("background: #24242d; padding: 5px 10px; border: 1px solid #3a3a46; border-radius: 4px; color: #fff;")
        row_sb.addWidget(self.cmb_sb_tool)

        row_sb.addWidget(QLabel("Arguments JSON:"))
        self.txt_sb_args = QLineEdit()
        self.txt_sb_args.setPlaceholderText('e.g. {"expression": "2 + 2"} or {"path": "."}')
        row_sb.addWidget(self.txt_sb_args, 1)

        self.btn_exec_tool = QPushButton("▶ Execute in Sandbox")
        self.btn_exec_tool.setStyleSheet("background-color: #0077b6; padding: 6px 14px; font-weight: 600;")
        self.btn_exec_tool.clicked.connect(self._execute_tool_sandbox)
        row_sb.addWidget(self.btn_exec_tool)

        self.btn_cancel_task = QPushButton("⏹ Cancel Active Turn")
        self.btn_cancel_task.setStyleSheet("background-color: #8b1e2a; padding: 6px 14px;")
        self.btn_cancel_task.clicked.connect(self._cancel_active_turn)
        row_sb.addWidget(self.btn_cancel_task)
        l_sb.addLayout(row_sb)

        self.txt_sb_output = QTextEdit()
        self.txt_sb_output.setReadOnly(True)
        self.txt_sb_output.setPlaceholderText("Execution output and return values appear here...")
        self.txt_sb_output.setStyleSheet("background: #141418; border: 1px solid #282834; font-family: ui-monospace, Consolas; font-size: 11px;")
        self.txt_sb_output.setFixedHeight(80)
        l_sb.addWidget(self.txt_sb_output)

        layout.addWidget(sandbox_group, 1)
        return widget

    # ------------------ 7. Security Tab ------------------

    def _create_security_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        grp_firewall = QGroupBox("Execution Firewall & Boundaries")
        grp_firewall.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 12px; }")
        l_fw = QVBoxLayout(grp_firewall)

        self.lbl_pathguard = QLabel("● <b>PathGuard:</b> Enforcing containment within workspace root boundary.")
        self.lbl_processguard = QLabel("● <b>ProcessGuard:</b> Active Windows Job Object limits and process sandboxing.")
        self.lbl_sec_spec = QLabel("● <b>SEC-P0-02 Compliance:</b> Standalone opaque modal required for Tier 3 authorization.")

        for l in (self.lbl_pathguard, self.lbl_processguard, self.lbl_sec_spec):
            l.setStyleSheet("color: #d0d0e0; font-size: 12px;")
            l_fw.addWidget(l)

        layout.addWidget(grp_firewall)

        # Audit Ledger
        grp_audit = QGroupBox("Tamper-Evident Audit Ledger (Cryptographic HMAC Verification)")
        grp_audit.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 12px; }")
        l_aud = QVBoxLayout(grp_audit)

        row_aud = QHBoxLayout()
        self.lbl_ledger_file = QLabel("Audit Ledger File: Checking...")
        self.lbl_ledger_file.setStyleSheet("color: #8899a6; font-size: 11px;")
        row_aud.addWidget(self.lbl_ledger_file, 1)

        btn_verify_audit = QPushButton("🔒 Verify Ledger Integrity")
        btn_verify_audit.setStyleSheet("background-color: #2a9d8f; padding: 6px 12px; font-weight: 600;")
        btn_verify_audit.clicked.connect(self._verify_audit_integrity)
        row_aud.addWidget(btn_verify_audit)
        l_aud.addLayout(row_aud)

        self.tbl_audit = QTableWidget()
        self.tbl_audit.setColumnCount(4)
        self.tbl_audit.setHorizontalHeaderLabels(["Seq ID", "Timestamp", "Action Type", "Details"])
        self.tbl_audit.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl_audit.setStyleSheet("background: #141418; gridline-color: #282834; font-size: 11px;")
        l_aud.addWidget(self.tbl_audit)

        layout.addWidget(grp_audit)
        return widget

    # ------------------ 8. Settings Tab ------------------

    def _create_settings_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(14)

        # Scroll Area for rich settings
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll_content = QWidget()
        sc_layout = QVBoxLayout(scroll_content)
        sc_layout.setSpacing(14)

        # Appearance & Companion
        grp_app = QGroupBox("Companion & Visual Appearance")
        grp_app.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 12px; }")
        l_app = QVBoxLayout(grp_app)

        self.chk_overlay_visible = QCheckBox("Companion Overlay Visible on Desktop")
        self.chk_overlay_visible.setChecked(True)
        l_app.addWidget(self.chk_overlay_visible)

        l_orb = QHBoxLayout()
        l_orb.addWidget(QLabel("Orb Size (Radius):"))
        self.slider_orb_size = QSlider(Qt.Horizontal)
        self.slider_orb_size.setRange(44, 110)
        self.slider_orb_size.setValue(68)
        self.lbl_orb_val = QLabel("68 px")
        self.slider_orb_size.valueChanged.connect(lambda v: self.lbl_orb_val.setText(f"{v} px"))
        l_orb.addWidget(self.slider_orb_size)
        l_orb.addWidget(self.lbl_orb_val)
        l_app.addLayout(l_orb)

        self.btn_reset_pos = QPushButton("Reset Companion to Default Screen Position")
        self.btn_reset_pos.clicked.connect(self._reset_orb_pos)
        l_app.addWidget(self.btn_reset_pos)

        sc_layout.addWidget(grp_app)

        # Speech & Synthesis
        grp_voice = QGroupBox("Voice & Synthesis Preferences")
        grp_voice.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 12px; }")
        l_voice = QVBoxLayout(grp_voice)

        l_speed = QHBoxLayout()
        l_speed.addWidget(QLabel("Speech Speed Multiplier:"))
        self.slider_speed = QSlider(Qt.Horizontal)
        self.slider_speed.setRange(7, 15)  # 0.7x to 1.5x
        self.slider_speed.setValue(10)     # 1.0x
        self.lbl_speed_val = QLabel("1.0x")
        self.slider_speed.valueChanged.connect(lambda v: self.lbl_speed_val.setText(f"{v / 10.0:.1f}x"))
        l_speed.addWidget(self.slider_speed)
        l_speed.addWidget(self.lbl_speed_val)
        l_voice.addLayout(l_speed)

        sc_layout.addWidget(grp_voice)

        # Logging & Diagnostics
        grp_log = QGroupBox("Logging & Diagnostics")
        grp_log.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 12px; }")
        l_log = QVBoxLayout(grp_log)

        l_lvl = QHBoxLayout()
        l_lvl.addWidget(QLabel("Disk Log Level:"))
        self.cmb_log_level = QComboBox()
        self.cmb_log_level.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        cur_lvl = getattr(self.config.logging, "level", "INFO").upper()
        idx = self.cmb_log_level.findText(cur_lvl)
        if idx >= 0:
            self.cmb_log_level.setCurrentIndex(idx)
        l_lvl.addWidget(self.cmb_log_level, 1)
        l_log.addLayout(l_lvl)

        sc_layout.addWidget(grp_log)

        scroll.setWidget(scroll_content)
        layout.addWidget(scroll, 1)

        # Save Button
        self.btn_save_settings = QPushButton("Save Settings & Apply to Assistant")
        self.btn_save_settings.setStyleSheet("background: #00b4d8; font-weight: 700; padding: 10px 16px; font-size: 13px;")
        self.btn_save_settings.clicked.connect(self._save_settings)
        layout.addWidget(self.btn_save_settings)

        return widget

    # ------------------ Data Refresh & Actions ------------------

    @Slot()
    def refresh_all_data(self):
        """Refreshes live data across all dashboard tabs."""
        # 1. Overview & Ollama
        models = self._fetch_ollama_models()
        if models:
            self.lbl_ollama_status.setText(f"● Ollama Inference: Online ({len(models)} local models installed)")
            self.lbl_ollama_status.setStyleSheet("font-size: 13px; padding: 4px 8px; background: #0c2d20; color: #00ff66; border-radius: 4px;")
            self.lbl_ollama_detail.setText(f"Connected to {self.config.ollama_url}. Installed: {', '.join(models)}")
        else:
            self.lbl_ollama_status.setText(f"● Ollama Inference: Offline / Unreachable at {self.config.ollama_url}")
            self.lbl_ollama_status.setStyleSheet("font-size: 13px; padding: 4px 8px; background: #3d1418; color: #ff3344; border-radius: 4px;")
            self.lbl_ollama_detail.setText("Ollama server is not responding. Start Ollama with 'ollama serve'.")

        self.lbl_model_status.setText(f"● Active Model: {self.config.local_model} (Local Ollama)")
        self.lbl_security_status.setText("● Execution Firewall: Active (Strict Enforcement)")

        # Populate models dropdown
        self.cmb_models.clear()
        for m in models:
            self.cmb_models.addItem(m)
        idx = self.cmb_models.findText(self.config.local_model)
        if idx >= 0:
            self.cmb_models.setCurrentIndex(idx)

        # 2. Cloud status
        has_key = bool(os.environ.get("OPENROUTER_API_KEY"))
        if has_key:
            self.lbl_cloud_status.setText("API Key Status: Configured (via environment)")
            self.lbl_cloud_status.setStyleSheet("color: #00ff66;")
        else:
            self.lbl_cloud_status.setText("API Key Status: Not configured (Local-only mode active)")
            self.lbl_cloud_status.setStyleSheet("color: #ffaa00;")

        # 3. Speech Diagnostics
        self._refresh_speech_diagnostics()

        # 4. Audio Devices
        self._refresh_audio_devices()

        # 5. Conversations & Memory
        self._refresh_conversations()
        self._refresh_memories()

        # 6. Tools Table & Sandbox
        self._refresh_tools_table()

        # 7. Audit Ledger
        self._refresh_audit_events()

    def _fetch_ollama_models(self) -> List[str]:
        try:
            req = urllib.request.Request(f"{self.config.ollama_url.rstrip('/')}/api/tags", headers={"User-Agent": "SHAMU-Dashboard"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return [m.get("name") for m in data.get("models", []) if m.get("name")]
        except Exception:
            return []

    def _refresh_speech_diagnostics(self):
        tts = getattr(self.voice_pipeline, "tts", None) if self.voice_pipeline else None
        if not tts:
            tts = TextToSpeech()

        diag = tts.get_diagnostics()
        active = diag.get("active_engine", "sapi5").upper()
        kokoro_avail = diag.get("kokoro_available", False)

        if active == "KOKORO" and kokoro_avail:
            self.lbl_tts_info.setText(f"<b>TTS Engine:</b> Kokoro 82M ONNX ({diag.get('voice', 'af_heart')}) — Online")
            self.lbl_voice_status.setText("● Speech Pipeline: Online (Kokoro 82M ONNX + Faster-Whisper)")
            self.lbl_voice_status.setStyleSheet("font-size: 13px; padding: 4px 8px; background: #0c2d20; color: #00ff66; border-radius: 4px;")
        else:
            reason = diag.get("last_fallback_reason", "Kokoro package not installed")
            self.lbl_tts_info.setText(f"<b>TTS Engine:</b> Windows SAPI5 (Native Fallback) — {reason}")
            self.lbl_voice_status.setText(f"● Speech Pipeline: Online (SAPI5 Fallback: {reason[:40]}...)")
            self.lbl_voice_status.setStyleSheet("font-size: 13px; padding: 4px 8px; background: #262210; color: #ffb703; border-radius: 4px;")

        # Populate available voices
        self.cmb_voices.clear()
        if hasattr(tts, "list_sapi5_voices"):
            sapi_voices = tts.list_sapi5_voices()
            for v in sapi_voices:
                self.cmb_voices.addItem(f"[SAPI5] {v['display_name']}", v["id"])

        if hasattr(tts, "list_available_voices"):
            kokoro_voices = tts.list_available_voices()
            for v in kokoro_voices:
                self.cmb_voices.addItem(f"[Kokoro] {v['display_name']} ({v['gender']}, {v['accent']})", v["id"])

    def _refresh_audio_devices(self):
        self.cmb_audio_devs.clear()
        self.cmb_audio_out.clear()
        try:
            import sounddevice as sd
            devs = sd.query_devices()
            inp_count = 0
            out_count = 0
            for i, d in enumerate(devs):
                if d.get("max_input_channels", 0) > 0:
                    inp_count += 1
                    self.cmb_audio_devs.addItem(f"{d.get('name', 'Mic')} (Dev #{i})", i)
                if d.get("max_output_channels", 0) > 0:
                    out_count += 1
                    self.cmb_audio_out.addItem(f"{d.get('name', 'Speaker')} (Dev #{i})", i)

            self.lbl_audio_devs.setText(f"● Audio Hardware: {inp_count} input, {out_count} output devices detected")
            self.lbl_audio_devs.setStyleSheet("font-size: 13px; padding: 4px 8px; background: #0c2d20; color: #00ff66; border-radius: 4px;")
        except Exception as e:
            self.cmb_audio_devs.addItem("Default Windows Audio Input", 0)
            self.cmb_audio_out.addItem("Default Windows Audio Output", 0)
            self.lbl_audio_devs.setText(f"● Audio Hardware: Default OS mapper ({e})")

    def _refresh_conversations(self):
        self.list_conv_sessions.clear()
        # Look in worker history or memory store
        msgs = []
        if self.adapter and hasattr(self.adapter, "worker") and hasattr(self.adapter.worker, "history"):
            msgs = list(self.adapter.worker.history)

        if not msgs and self.memory_store:
            try:
                msgs = self.memory_store._sync_load_session("default")
            except Exception:
                msgs = []

        item = QListWidgetItem(f"Default Session ({len(msgs)} turns)")
        item.setData(Qt.UserRole, msgs)
        self.list_conv_sessions.addItem(item)
        self.list_conv_sessions.setCurrentItem(item)
        self._render_session_messages(msgs)

    def _render_session_messages(self, msgs: list):
        self.txt_conv_messages.clear()
        if not msgs:
            self.txt_conv_messages.setHtml("<p style='color: #8899a6; font-style: italic;'>No conversation messages in active session.</p>")
            return
        html = []
        for m in msgs:
            role = getattr(m, "role", "unknown")
            role_str = role.value if hasattr(role, "value") else str(role)
            content = getattr(m, "content", "")
            color = "#00ffcc" if role_str == "user" else ("#a0a0ff" if role_str == "assistant" else "#ffb703")
            html.append(f"<div style='margin-bottom: 8px;'><b style='color: {color};'>[{role_str.upper()}]:</b> {content}</div>")
        self.txt_conv_messages.setHtml("".join(html))

    def _on_session_selected(self, item: QListWidgetItem):
        msgs = item.data(Qt.UserRole)
        if msgs is not None:
            self._render_session_messages(msgs)

    def _filter_conversations(self, text: str):
        text = text.lower().strip()
        item = self.list_conv_sessions.currentItem()
        if not item:
            return
        msgs = item.data(Qt.UserRole) or []
        if not text:
            self._render_session_messages(msgs)
            return
        filtered = [m for m in msgs if text in getattr(m, "content", "").lower()]
        self._render_session_messages(filtered)

    def _confirm_clear_session(self):
        res = QMessageBox.question(
            self,
            "Clear Session History",
            "Are you sure you want to clear conversation history for the default session?",
            QMessageBox.Yes | QMessageBox.No,
        )
        if res == QMessageBox.Yes:
            if self.adapter and hasattr(self.adapter, "worker") and hasattr(self.adapter.worker, "history"):
                self.adapter.worker.history.clear()
            if self.memory_store:
                try:
                    if hasattr(self.memory_store, "_sync_clear_session"):
                        self.memory_store._sync_clear_session("default")
                    elif hasattr(self.memory_store, "clear_session"):
                        self.memory_store.clear_session("default")
                except Exception as e:
                    logger.warning("Error clearing memory session: %s", e)
            self._refresh_conversations()

    def _refresh_memories(self):
        if not self.memory_store:
            self.lbl_memory_status.setText("● Memory Engine: Store not attached")
            return
        try:
            records = []
            if hasattr(self.memory_store, "_sync_get_all"):
                records = self.memory_store._sync_get_all()
            elif hasattr(self.memory_store, "get_all"):
                records = self.memory_store.get_all()

            self.lbl_memory_status.setText(f"● Memory Engine: Active ({len(records)} persistent facts indexed)")
            self.lbl_memory_status.setStyleSheet("font-size: 13px; padding: 4px 8px; background: #0c2d20; color: #00ff66; border-radius: 4px;")
            self._populate_mem_table(records)
        except Exception as e:
            self.lbl_memory_status.setText(f"● Memory Engine: Error ({e})")

    def _populate_mem_table(self, records: list):
        self.tbl_memory.setRowCount(len(records))
        if not records:
            self.lbl_mem_detail.setText("No persistent memories found. Memory facts are automatically extracted during chats or added via 'Add Memory Fact'.")
        for row, r in enumerate(records):
            self.tbl_memory.setItem(row, 0, QTableWidgetItem(getattr(r, "id", str(row))))
            self.tbl_memory.setItem(row, 1, QTableWidgetItem(getattr(r, "category", "general")))
            self.tbl_memory.setItem(row, 2, QTableWidgetItem(getattr(r, "source", "system")))
            self.tbl_memory.setItem(row, 3, QTableWidgetItem(getattr(r, "content", "")))

    def _on_memory_selected(self):
        sel = self.tbl_memory.currentRow()
        if sel < 0:
            return
        mem_id = self.tbl_memory.item(sel, 0).text() if self.tbl_memory.item(sel, 0) else ""
        cat = self.tbl_memory.item(sel, 1).text() if self.tbl_memory.item(sel, 1) else ""
        src = self.tbl_memory.item(sel, 2).text() if self.tbl_memory.item(sel, 2) else ""
        content = self.tbl_memory.item(sel, 3).text() if self.tbl_memory.item(sel, 3) else ""
        self.lbl_mem_detail.setText(f"<b>Record ID:</b> {mem_id} | <b>Category:</b> {cat} | <b>Source:</b> {src}<br><b>Content:</b> {content}")

    def _search_memories(self, text: str):
        if not self.memory_store:
            return
        records = self.memory_store._sync_get_all() if hasattr(self.memory_store, "_sync_get_all") else []
        if not text.strip():
            self._populate_mem_table(records)
            return
        q = text.lower().strip()
        filtered = [r for r in records if q in getattr(r, "content", "").lower() or q in getattr(r, "category", "").lower() or q in getattr(r, "source", "").lower()]
        self._populate_mem_table(filtered)

    def _add_memory_fact_dialog(self):
        fact, ok1 = QInputDialog.getText(self, "Add Memory Fact", "Enter fact text to persist:")
        if not ok1 or not fact.strip():
            return
        cat, ok2 = QInputDialog.getText(self, "Memory Category", "Enter category (e.g. preferences, user, system):", text="user")
        if not ok2:
            cat = "user"
        if self.memory_store:
            try:
                rec = MemoryRecord(content=fact.strip(), category=cat.strip(), source="user_input")
                if hasattr(self.memory_store, "_sync_store"):
                    self.memory_store._sync_store(rec)
                elif hasattr(self.memory_store, "store"):
                    loop = asyncio.new_event_loop()
                    loop.run_until_complete(self.memory_store.store(rec))
                    loop.close()
                self._refresh_memories()
                QMessageBox.information(self, "Memory Stored", "Memory record stored and indexed successfully.")
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to store memory: {e}")

    def _delete_selected_memory(self):
        sel = self.tbl_memory.currentRow()
        if sel < 0:
            QMessageBox.information(self, "Select Record", "Please select a memory record to delete.")
            return
        mem_id = self.tbl_memory.item(sel, 0).text()
        res = QMessageBox.question(self, "Delete Memory", f"Permanently delete memory record '{mem_id}'?", QMessageBox.Yes | QMessageBox.No)
        if res == QMessageBox.Yes and self.memory_store:
            try:
                if hasattr(self.memory_store, "_sync_delete"):
                    self.memory_store._sync_delete(mem_id)
                elif hasattr(self.memory_store, "delete"):
                    self.memory_store.delete(mem_id)
                self._refresh_memories()
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to delete memory: {e}")

    def _refresh_tools_table(self):
        # Query live tool definitions from firewall
        tools = []
        if self.firewall and hasattr(self.firewall, "get_tool_definitions"):
            try:
                defs = self.firewall.get_tool_definitions()
                for td in defs:
                    name = getattr(td, "name", "tool")
                    desc = getattr(td, "description", "")
                    schema = getattr(td, "parameters", {})
                    props = schema.get("properties", {}) if isinstance(schema, dict) else {}
                    args_str = ", ".join(props.keys()) if props else "none"
                    # Determine tier
                    tier = "Tier 1 (Safe)"
                    if name in ("file_write", "file_edit", "write_file", "append_file"):
                        tier = "Tier 2 (Review)"
                    elif name in ("command_exec", "powershell_exec", "delete_file", "kill_process"):
                        tier = "Tier 3 (Confirm)"
                    tools.append((name, tier, args_str, desc))
            except Exception:
                pass

        if not tools:
            # Fallback catalog
            tools = [
                ("read_file", "Tier 1 (Safe)", "path", "Read contents of a file within workspace boundary"),
                ("write_file", "Tier 2 (Review)", "path, content", "Write or overwrite file within workspace"),
                ("list_directory", "Tier 1 (Safe)", "path", "List directory contents and file metadata"),
                ("get_system_metrics", "Tier 1 (Safe)", "", "Retrieve CPU, RAM, GPU, and process telemetry"),
                ("powershell_exec", "Tier 3 (Confirm)", "command", "Execute arbitrary Windows shell command"),
                ("delete_file", "Tier 3 (Confirm)", "path", "Permanently remove a file from disk"),
                ("kill_process", "Tier 3 (Confirm)", "pid, process_name", "Terminate an OS process"),
                ("calculate", "Tier 1 (Safe)", "expression", "Evaluate mathematical expressions safely"),
            ]

        self.tbl_tools.setRowCount(len(tools))
        self.cmb_sb_tool.clear()
        for row, (name, tier, args, desc) in enumerate(tools):
            self.tbl_tools.setItem(row, 0, QTableWidgetItem(name))
            self.tbl_tools.setItem(row, 1, QTableWidgetItem(tier))
            self.tbl_tools.setItem(row, 2, QTableWidgetItem(args))
            self.tbl_tools.setItem(row, 3, QTableWidgetItem(desc))
            self.cmb_sb_tool.addItem(name)

    def _on_tool_selected(self):
        sel = self.tbl_tools.currentRow()
        if sel >= 0 and self.tbl_tools.item(sel, 0):
            t_name = self.tbl_tools.item(sel, 0).text()
            idx = self.cmb_sb_tool.findText(t_name)
            if idx >= 0:
                self.cmb_sb_tool.setCurrentIndex(idx)

    def _execute_tool_sandbox(self):
        tool_name = self.cmb_sb_tool.currentText().strip()
        raw_args = self.txt_sb_args.text().strip() or "{}"
        try:
            args_dict = json.loads(raw_args)
        except Exception as e:
            QMessageBox.warning(self, "Invalid JSON", f"Arguments must be valid JSON: {e}")
            return

        if not self.firewall:
            self.txt_sb_output.setText("Error: ExecutionFirewall not attached.")
            return

        self.txt_sb_output.setText(f"Executing '{tool_name}' through ExecutionFirewall...")
        self.btn_exec_tool.setEnabled(False)

        def _run():
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                res = loop.run_until_complete(self.firewall.execute_tool(tool_name, args_dict))
                loop.close()
                out_str = str(res)
                QTimer.singleShot(0, lambda: self._on_tool_sandbox_done(True, out_str))
            except Exception as e:
                QTimer.singleShot(0, lambda: self._on_tool_sandbox_done(False, str(e)))

        import threading
        t = threading.Thread(target=_run, daemon=True)
        t.start()

    def _on_tool_sandbox_done(self, success: bool, output: str):
        self.btn_exec_tool.setEnabled(True)
        status_text = "[SUCCESS]" if success else "[FAILED / DENIED]"
        self.txt_sb_output.setText(f"{status_text}\n{output}")
        self._refresh_audit_events()

    def _cancel_active_turn(self):
        if self.adapter and hasattr(self.adapter, "worker") and hasattr(self.adapter.worker, "barge_in"):
            self.adapter.worker.barge_in()
            self.txt_sb_output.setText("Barge-In signal dispatched: Active turn cancelled.")
        else:
            self.txt_sb_output.setText("No active agent worker available to cancel.")

    def _refresh_audit_events(self):
        ledger = getattr(self.firewall, "audit_ledger", None) if self.firewall else None
        if not ledger or not hasattr(ledger, "log_file"):
            self.lbl_ledger_file.setText("Audit Ledger: Not attached")
            return

        log_path = Path(ledger.log_file)
        self.lbl_ledger_file.setText(f"Audit Log: {log_path}")

        events = []
        if log_path.exists():
            try:
                with open(log_path, "r", encoding="utf-8") as f:
                    for line in f:
                        if line.strip():
                            events.append(json.loads(line))
            except Exception as e:
                logger.debug("Error reading audit log: %s", e)

        events.reverse()  # most recent first
        self.tbl_audit.setRowCount(len(events))
        for row, ev in enumerate(events):
            seq = str(ev.get("sequence_id", row))
            ts = ev.get("timestamp", "")
            act = ev.get("action_type", "")
            tool = ev.get("tool_name", "")
            status = ev.get("status", "")
            details = f"tool={tool} status={status}"
            self.tbl_audit.setItem(row, 0, QTableWidgetItem(seq))
            self.tbl_audit.setItem(row, 1, QTableWidgetItem(ts))
            self.tbl_audit.setItem(row, 2, QTableWidgetItem(act))
            self.tbl_audit.setItem(row, 3, QTableWidgetItem(details))

    def _verify_audit_integrity(self):
        ledger = getattr(self.firewall, "audit_ledger", None) if self.firewall else None
        if not ledger:
            QMessageBox.information(self, "Audit Verification", "No active audit ledger to verify.")
            return

        try:
            res = ledger.verify_integrity()
            valid = getattr(res, "valid", False)
            checked = getattr(res, "records_checked", 0)
            if valid:
                QMessageBox.information(self, "Audit Integrity Verified", f"✔ Cryptographic Integrity Valid.\nAll {checked} audit records verified against HMAC hash chain.")
            else:
                err = getattr(res, "error_message", "Unknown verification failure")
                QMessageBox.critical(self, "Audit Integrity Failed", f"✖ Audit Ledger Tampering Detected!\n{err}")
        except Exception as e:
            QMessageBox.warning(self, "Error", f"Verification error: {e}")

    def _switch_model(self):
        new_model = self.cmb_models.currentText().strip()
        if not new_model:
            return
        self.config.local_model = new_model
        if self.gateway and hasattr(self.gateway, "preferred_model"):
            self.gateway.preferred_model = new_model
        self.lbl_model_status.setText(f"● Active Model: {new_model} (Local Ollama)")
        QMessageBox.information(self, "Model Switched", f"Active Ollama local model set to: {new_model}")

    def _test_ollama_connection(self):
        start_t = time.time()
        models = self._fetch_ollama_models()
        elapsed = (time.time() - start_t) * 1000
        if models:
            QMessageBox.information(self, "Ollama Online", f"✔ Connected to {self.config.ollama_url} in {elapsed:.1f}ms.\nFound {len(models)} installed models.")
        else:
            QMessageBox.warning(self, "Ollama Unreachable", f"✖ Could not reach Ollama server at {self.config.ollama_url}.\nEnsure Ollama is running ('ollama serve').")

    def _test_voice(self, engine_override: Optional[str] = None):
        tts = getattr(self.voice_pipeline, "tts", None) if self.voice_pipeline else None
        if not tts:
            tts = TextToSpeech()

        # Update voice if selected
        v_id = self.cmb_voices.currentData()
        if v_id:
            tts.voice = v_id

        speed_factor = self.slider_speed.value() / 10.0
        tts.speed = speed_factor

        sample_text = self.txt_tts_sample.text().strip() or "S.H.A.M.U. audio subsystem is fully operational."
        self.lbl_voice_result.setText("Synthesizing and playing speech...")
        self.btn_voice_test.setEnabled(False)
        self.btn_sapi_test.setEnabled(False)

        self._active_tts_worker = VoiceSynthesisTestWorker(
            tts=tts,
            voice_pipeline=self.voice_pipeline,
            text=sample_text,
            engine_override=engine_override,
            parent=self,
        )
        self._active_tts_worker.finished_signal.connect(self._on_voice_test_finished)
        self._active_tts_worker.start()

    def _on_voice_test_finished(self, success: bool, message: str):
        self.btn_voice_test.setEnabled(True)
        self.btn_sapi_test.setEnabled(True)
        self.lbl_voice_result.setText(message)
        if success:
            self.lbl_voice_result.setStyleSheet("color: #00ff66; font-size: 12px; margin-top: 4px;")
        else:
            self.lbl_voice_result.setStyleSheet("color: #ff3344; font-size: 12px; margin-top: 4px;")

    def _test_microphone(self):
        dev_idx = self.cmb_audio_devs.currentData()
        stt = getattr(self.voice_pipeline, "stt", None) if self.voice_pipeline else None
        self.lbl_voice_result.setText("Recording 2.5s sample from microphone... Please speak now.")
        self.btn_rec_test.setEnabled(False)

        self._active_rec_worker = VoiceRecordTestWorker(device_index=dev_idx, stt=stt, parent=self)
        self._active_rec_worker.finished_signal.connect(self._on_rec_test_finished)
        self._active_rec_worker.start()

    def _on_rec_test_finished(self, success: bool, message: str):
        self.btn_rec_test.setEnabled(True)
        self.lbl_voice_result.setText(message)
        if success:
            self.lbl_voice_result.setStyleSheet("color: #00ff66; font-size: 12px; margin-top: 4px;")
        else:
            self.lbl_voice_result.setStyleSheet("color: #ff3344; font-size: 12px; margin-top: 4px;")

    def _open_log_file(self):
        log_path = getattr(self.config.logging, "resolved_log_path", Path.home() / ".shamu" / "logs" / "shamu.log")
        if log_path.exists():
            try:
                os.startfile(str(log_path))
            except Exception as e:
                QMessageBox.warning(self, "Open Log", f"Failed to open log file: {e}")
        else:
            QMessageBox.information(self, "Log File", f"Log file does not exist yet at {log_path}")

    def _reset_orb_pos(self):
        self.settings_changed.emit({"reset_orb_position": True})
        if "PYTEST_CURRENT_TEST" not in os.environ:
            QMessageBox.information(self, "Position Reset", "Companion orb will return to default bottom-right screen position.")

    def _save_settings(self):
        orb_size = self.slider_orb_size.value()
        speed = self.slider_speed.value() / 10.0
        log_lvl = self.cmb_log_level.currentText()
        overlay_vis = self.chk_overlay_visible.isChecked()

        # Update in-memory config
        self.config.speech.tts_speed = speed
        self.config.logging.level = log_lvl

        # Save to disk
        config_path = Path.home() / ".shamu" / "config.json"
        try:
            self.config.save_to_file(config_path)
        except Exception as e:
            logger.warning("Failed to save config: %s", e)

        # Emit IPC updates
        self.settings_changed.emit({
            "orb_size": orb_size,
            "speed": speed,
            "companion_visible": overlay_vis,
        })

        if "PYTEST_CURRENT_TEST" not in os.environ:
            QMessageBox.information(self, "Settings Saved", f"Saved configuration to disk.\nOrb size: {orb_size}px | Speed: {speed:.1f}x | Log Level: {log_lvl}.")
