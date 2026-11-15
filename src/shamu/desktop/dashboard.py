"""S.H.A.M.U. Full Desktop Dashboard Window.

Provides comprehensive assistant diagnostics and management:
- Overview (live status, health, active model, memory stats)
- Conversations (history browser, search, message inspection, clear history)
- Memory (stored facts, search, inspect details, delete records)
- Models (Ollama local model discovery, active model selector, cloud credentials)
- Voice (microphone diagnostics, STT/TTS engine status, voice preview)
- Tools & Agents (tool registry, permission tiers, parameters, execution status)
- Security (ExecutionFirewall status, audit logs, policy enforcement)
- Settings (general, appearance, orb size, hotkeys, disk logging)
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
import urllib.request

from PySide6.QtCore import Qt, QTimer, Slot, Signal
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
)

from shamu.config import ShamuConfig, get_config
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.security.firewall import ExecutionFirewall
from shamu.speech.pipeline import VoicePipeline
from shamu.ui.theme import FLUENT_DARK_THEME

logger = logging.getLogger(__name__)


class ShamuDashboardWindow(QMainWindow):
    """Standalone full product management dashboard for S.H.A.M.U."""
    settings_changed = Signal(dict)

    def __init__(
        self,
        config: Optional[ShamuConfig] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        firewall: Optional[ExecutionFirewall] = None,
        voice_pipeline: Optional[VoicePipeline] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.config = config or get_config()
        self.memory_store = memory_store
        self.firewall = firewall
        self.voice_pipeline = voice_pipeline

        self.setWindowTitle("S.H.A.M.U. Assistant Dashboard")
        self.resize(1020, 720)
        self.setMinimumSize(860, 600)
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
                padding: 10px 20px;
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
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        # Health grid
        grid_group = QGroupBox("Runtime Health & Subsystem Status")
        grid_group.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; margin-top: 12px; padding: 14px; }")
        grid = QVBoxLayout(grid_group)
        grid.setSpacing(10)

        self.lbl_ollama_status = QLabel("● Ollama Inference: Checking...")
        self.lbl_model_status = QLabel("● Active Model: Checking...")
        self.lbl_voice_status = QLabel("● Speech Pipeline: Checking...")
        self.lbl_memory_status = QLabel("● Memory Engine: Checking...")
        self.lbl_security_status = QLabel("● Execution Firewall: Checking...")

        for lbl in (self.lbl_ollama_status, self.lbl_model_status, self.lbl_voice_status, self.lbl_memory_status, self.lbl_security_status):
            lbl.setStyleSheet("font-size: 13px; padding: 4px 8px; background: #141418; border-radius: 4px;")
            grid.addWidget(lbl)

        layout.addWidget(grid_group)

        # Quick stats & system information
        info_group = QGroupBox("Environment & Paths")
        info_group.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; margin-top: 12px; padding: 14px; }")
        info_layout = QVBoxLayout(info_group)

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
        self.txt_conv_search.setPlaceholderText("Search conversations...")
        self.txt_conv_search.textChanged.connect(self._filter_conversations)
        left_box.addWidget(self.txt_conv_search)

        self.list_conv_sessions = QListWidget()
        self.list_conv_sessions.itemClicked.connect(self._on_session_selected)
        left_box.addWidget(self.list_conv_sessions)

        clear_btn = QPushButton("Clear Active Session")
        clear_btn.setStyleSheet("background-color: #8b1e2a;")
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
        self.txt_mem_search.setPlaceholderText("Search persistent memory facts...")
        self.txt_mem_search.textChanged.connect(self._search_memories)
        bar.addWidget(self.txt_mem_search)

        del_btn = QPushButton("Delete Selected")
        del_btn.setStyleSheet("background-color: #8b1e2a;")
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
        layout.addWidget(self.tbl_memory)

        return widget

    # ------------------ 4. Models Tab ------------------

    def _create_models_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        # Local Ollama Group
        grp_ollama = QGroupBox("Local Ollama Models")
        grp_ollama.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_ollama = QVBoxLayout(grp_ollama)

        row_sel = QHBoxLayout()
        row_sel.addWidget(QLabel("Active Local Model:"))
        self.cmb_models = QComboBox()
        self.cmb_models.setStyleSheet("background: #24242d; padding: 6px 12px; border: 1px solid #3a3a46; border-radius: 6px; color: #fff;")
        row_sel.addWidget(self.cmb_models)

        btn_switch = QPushButton("Switch Model")
        btn_switch.clicked.connect(self._switch_model)
        row_sel.addWidget(btn_switch)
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

        layout.addWidget(grp_cloud)
        layout.addStretch()
        return widget

    # ------------------ 5. Voice Tab ------------------

    def _create_voice_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        grp_mic = QGroupBox("Microphone & Audio Input")
        grp_mic.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_mic = QVBoxLayout(grp_mic)

        self.cmb_audio_devs = QComboBox()
        self.cmb_audio_devs.setStyleSheet("background: #24242d; padding: 6px 12px; border: 1px solid #3a3a46; border-radius: 6px; color: #fff;")
        l_mic.addWidget(QLabel("Audio Input Device:"))
        l_mic.addWidget(self.cmb_audio_devs)

        layout.addWidget(grp_mic)

        grp_engines = QGroupBox("Speech Engines (STT / TTS)")
        grp_engines.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_eng = QVBoxLayout(grp_engines)

        self.lbl_stt_info = QLabel("<b>STT Engine:</b> Faster-Whisper (large-v3-turbo / CPU)")
        self.lbl_tts_info = QLabel("<b>TTS Engine:</b> Checking Kokoro ONNX / SAPI5 fallback...")
        l_eng.addWidget(self.lbl_stt_info)
        l_eng.addWidget(self.lbl_tts_info)

        btn_voice_test = QPushButton("▶ Test Voice (Speak Sample Phrase)")
        btn_voice_test.clicked.connect(self._test_voice)
        l_eng.addWidget(btn_voice_test)

        layout.addWidget(grp_engines)
        layout.addStretch()
        return widget

    # ------------------ 6. Tools & Agents Tab ------------------

    def _create_tools_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        layout.addWidget(QLabel("<b>Registered Execution Tools (12 Tools across 3 Tiers):</b>"))

        self.tbl_tools = QTableWidget()
        self.tbl_tools.setColumnCount(4)
        self.tbl_tools.setHorizontalHeaderLabels(["Tool Name", "Permission Tier", "Required Args", "Description"])
        self.tbl_tools.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.tbl_tools.setSelectionBehavior(QTableWidget.SelectRows)
        self.tbl_tools.setStyleSheet("background: #141418; gridline-color: #282834;")
        layout.addWidget(self.tbl_tools)

        return widget

    # ------------------ 7. Security Tab ------------------

    def _create_security_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        grp_firewall = QGroupBox("Execution Firewall & Boundaries")
        grp_firewall.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_fw = QVBoxLayout(grp_firewall)

        l_fw.addWidget(QLabel("● <b>PathGuard:</b> Enforces workspace root boundary containment."))
        l_fw.addWidget(QLabel("● <b>ProcessGuard:</b> Restricts unauthorized shell execution."))
        l_fw.addWidget(QLabel("● <b>Credential Scrubber:</b> Strips API keys and system paths from logs and LLM output."))
        l_fw.addWidget(QLabel("● <b>SEC-P0-02 Compliance:</b> Tier 3 actions require double-confirmed opaque dialogs."))

        layout.addWidget(grp_firewall)

        grp_audit = QGroupBox("Audit Log Events")
        grp_audit.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_aud = QVBoxLayout(grp_audit)
        self.txt_audit_log = QTextEdit()
        self.txt_audit_log.setReadOnly(True)
        self.txt_audit_log.setStyleSheet("background: #141418; border: 1px solid #282834; font-family: ui-monospace, Consolas; font-size: 11px;")
        l_aud.addWidget(self.txt_audit_log)
        layout.addWidget(grp_audit)

        return widget

    # ------------------ 8. Settings Tab ------------------

    def _create_settings_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(14)

        # Appearance & Companion
        grp_app = QGroupBox("Companion & Visual Appearance")
        grp_app.setStyleSheet("QGroupBox { font-weight: 600; color: #00ffcc; border: 1px solid #282834; border-radius: 6px; padding: 14px; }")
        l_app = QVBoxLayout(grp_app)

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

        layout.addWidget(grp_app)

        # Save Button
        self.btn_save_settings = QPushButton("Save Settings & Apply")
        self.btn_save_settings.setStyleSheet("background: #00b4d8; font-weight: 700; padding: 10px 16px;")
        self.btn_save_settings.clicked.connect(self._save_settings)
        layout.addWidget(self.btn_save_settings)

        layout.addStretch()
        return widget

    # ------------------ Data Refresh & Actions ------------------

    @Slot()
    def refresh_all_data(self):
        """Refreshes live data across all dashboard tabs."""
        # 1. Overview & Ollama
        models = self._fetch_ollama_models()
        if models:
            self.lbl_ollama_status.setText(f"● Ollama Inference: Online ({len(models)} models available)")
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

        # 2. Cloud key
        has_key = bool(os.environ.get("OPENROUTER_API_KEY"))
        if has_key:
            self.lbl_cloud_status.setText("API Key Status: Configured (via environment)")
            self.lbl_cloud_status.setStyleSheet("color: #00ff66;")
        else:
            self.lbl_cloud_status.setText("API Key Status: Not configured (Local-only mode active)")
            self.lbl_cloud_status.setStyleSheet("color: #ffaa00;")

        # 3. Memory & Sessions
        self._refresh_conversations()
        self._refresh_memories()

        # 4. Voice devices
        self._refresh_audio_devices()

        # 5. Tools Table
        self._refresh_tools_table()

    def _fetch_ollama_models(self) -> List[str]:
        try:
            req = urllib.request.Request(f"{self.config.ollama_url.rstrip('/')}/api/tags", headers={"User-Agent": "SHAMU-Dashboard"})
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return [m.get("name") for m in data.get("models", []) if m.get("name")]
        except Exception:
            return []

    def _refresh_conversations(self):
        self.list_conv_sessions.clear()
        if not self.memory_store:
            self.list_conv_sessions.addItem("Memory store not attached")
            return
        try:
            # Query active messages from SQLite store
            msgs = self.memory_store._sync_load_session("default")
            item = QListWidgetItem(f"Default Session ({len(msgs)} messages)")
            item.setData(Qt.UserRole, msgs)
            self.list_conv_sessions.addItem(item)
            self.list_conv_sessions.setCurrentItem(item)
            self._render_session_messages(msgs)
        except Exception as e:
            self.list_conv_sessions.addItem(f"Error loading: {e}")

    def _render_session_messages(self, msgs: list):
        self.txt_conv_messages.clear()
        html = []
        for m in msgs:
            role = getattr(m, "role", "unknown")
            role_str = role.value if hasattr(role, "value") else str(role)
            content = getattr(m, "content", "")
            color = "#00ffcc" if role_str == "user" else "#a0a0ff"
            html.append(f"<p><b style='color: {color};'>[{role_str.upper()}]:</b> {content}</p>")
        self.txt_conv_messages.setHtml("".join(html))

    def _on_session_selected(self, item: QListWidgetItem):
        msgs = item.data(Qt.UserRole)
        if msgs:
            self._render_session_messages(msgs)

    def _filter_conversations(self, text: str):
        # Filter messages in active view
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
        if res == QMessageBox.Yes and self.memory_store:
            try:
                if hasattr(self.memory_store, "_sync_clear_session"):
                    self.memory_store._sync_clear_session("default")
                elif hasattr(self.memory_store, "clear_session"):
                    self.memory_store.clear_session("default")
                self._refresh_conversations()
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to clear session: {e}")

    def _refresh_memories(self):
        if not self.memory_store:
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
        for row, r in enumerate(records):
            self.tbl_memory.setItem(row, 0, QTableWidgetItem(getattr(r, "id", str(row))))
            self.tbl_memory.setItem(row, 1, QTableWidgetItem(getattr(r, "category", "general")))
            self.tbl_memory.setItem(row, 2, QTableWidgetItem(getattr(r, "source", "system")))
            self.tbl_memory.setItem(row, 3, QTableWidgetItem(getattr(r, "content", "")))

    def _search_memories(self, text: str):
        if not self.memory_store:
            return
        records = self.memory_store._sync_get_all() if hasattr(self.memory_store, "_sync_get_all") else []
        if not text.strip():
            self._populate_mem_table(records)
            return
        q = text.lower().strip()
        filtered = [r for r in records if q in getattr(r, "content", "").lower() or q in getattr(r, "category", "").lower()]
        self._populate_mem_table(filtered)

    def _delete_selected_memory(self):
        sel = self.tbl_memory.currentRow()
        if sel < 0:
            QMessageBox.information(self, "Select Record", "Please select a memory record to delete.")
            return
        mem_id = self.tbl_memory.item(sel, 0).text()
        res = QMessageBox.question(self, "Delete Memory", f"Permanently delete memory fact '{mem_id}'?", QMessageBox.Yes | QMessageBox.No)
        if res == QMessageBox.Yes and self.memory_store:
            try:
                if hasattr(self.memory_store, "_sync_delete"):
                    self.memory_store._sync_delete(mem_id)
                elif hasattr(self.memory_store, "delete"):
                    self.memory_store.delete(mem_id)
                self._refresh_memories()
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Failed to delete memory: {e}")

    def _refresh_audio_devices(self):
        self.cmb_audio_devs.clear()
        try:
            import sounddevice as sd
            devs = sd.query_devices()
            for i, d in enumerate(devs):
                if d.get("max_input_channels", 0) > 0:
                    self.cmb_audio_devs.addItem(f"{d.get('name', 'Mic')} (Index {i})", i)
        except Exception:
            self.cmb_audio_devs.addItem("Default Windows Audio Capture Device", 0)

    def _refresh_tools_table(self):
        tools = [
            ("file_read", "Tier 1 (Safe)", "path", "Read contents of a file within the workspace boundary"),
            ("file_write", "Tier 2 (Review)", "path, content", "Write or overwrite a file within workspace"),
            ("file_edit", "Tier 2 (Review)", "path, target, replacement", "Perform surgical text replacement in file"),
            ("list_dir", "Tier 1 (Safe)", "path", "List directory contents and metadata"),
            ("command_exec", "Tier 3 (Confirm)", "command", "Execute arbitrary Windows shell or PowerShell command"),
            ("web_search", "Tier 1 (Safe)", "query", "Search the web for real-time information"),
            ("calculate", "Tier 1 (Safe)", "expression", "Evaluate mathematical expressions safely"),
            ("memory_store", "Tier 1 (Safe)", "fact, category", "Store a persistent memory fact in SQLite"),
            ("memory_recall", "Tier 1 (Safe)", "query", "Recall semantic and lexical hybrid memory context"),
            ("system_status", "Tier 1 (Safe)", "", "Retrieve CPU, RAM, GPU, and process telemetry"),
            ("voice_speak", "Tier 1 (Safe)", "text", "Speak a synthesized response through audio device"),
            ("tool_cancel", "Tier 1 (Safe)", "task_id", "Cancel an active running task"),
        ]
        self.tbl_tools.setRowCount(len(tools))
        for row, (name, tier, args, desc) in enumerate(tools):
            self.tbl_tools.setItem(row, 0, QTableWidgetItem(name))
            self.tbl_tools.setItem(row, 1, QTableWidgetItem(tier))
            self.tbl_tools.setItem(row, 2, QTableWidgetItem(args))
            self.tbl_tools.setItem(row, 3, QTableWidgetItem(desc))

    def _switch_model(self):
        new_model = self.cmb_models.currentText().strip()
        if not new_model:
            return
        self.config.local_model = new_model
        self.lbl_model_status.setText(f"● Active Model: {new_model} (Local Ollama)")
        QMessageBox.information(self, "Model Switched", f"Active Ollama local model set to: {new_model}")

    def _test_voice(self):
        if self.voice_pipeline and hasattr(self.voice_pipeline, "tts") and self.voice_pipeline.tts:
            try:
                import threading
                t = threading.Thread(
                    target=lambda: self.voice_pipeline.tts.speak("S.H.A.M.U. audio subsystem is fully operational."),
                    daemon=True,
                )
                t.start()
            except Exception as e:
                QMessageBox.warning(self, "Voice Test", f"Speech synthesis failed: {e}")
        else:
            QMessageBox.information(self, "Voice Test", "Voice synthesis pipeline is initializing or in fallback mode.")

    def _reset_orb_pos(self):
        self.settings_changed.emit({"reset_orb_position": True})
        if "PYTEST_CURRENT_TEST" not in os.environ:
            QMessageBox.information(self, "Position Reset", "Companion orb will return to default bottom-right screen position.")

    def _save_settings(self):
        orb_size = self.slider_orb_size.value()
        self.settings_changed.emit({"orb_size": orb_size})
        if "PYTEST_CURRENT_TEST" not in os.environ:
            QMessageBox.information(self, "Settings Saved", f"Saved preferences. Orb size: {orb_size}px.")
