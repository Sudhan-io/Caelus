"""Companion and Workspace Settings Widget for Audio Devices, Kokoro Voice, and Hotkeys."""

import logging
from typing import Optional, Dict, Any, List, Tuple
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QComboBox,
    QPushButton,
    QSlider,
    QFrame,
    QScrollArea,
    QRadioButton,
    QButtonGroup,
)

logger = logging.getLogger(__name__)

# Fallback voice catalog if speech module is imported without dependencies
try:
    from shamu.speech.tts import KOKORO_VOICES, KokoroVoice
except ImportError:
    KOKORO_VOICES = {}


def query_audio_devices() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Queries system host audio devices via sounddevice safely.
    
    Returns:
        (input_devices, output_devices) lists of dicts with 'index', 'name', 'channels'.
    """
    inputs: List[Dict[str, Any]] = []
    outputs: List[Dict[str, Any]] = []
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        for idx, dev in enumerate(devices):
            in_ch = dev.get("max_input_channels", 0)
            out_ch = dev.get("max_output_channels", 0)
            if in_ch > 0:
                inputs.append({
                    "index": idx,
                    "name": dev.get("name", f"Microphone {idx}"),
                    "channels": in_ch,
                    "hostapi": dev.get("hostapi", 0),
                })
            if out_ch > 0:
                outputs.append({
                    "index": idx,
                    "name": dev.get("name", f"Speaker {idx}"),
                    "channels": out_ch,
                    "hostapi": dev.get("hostapi", 0),
                })
    except Exception as e:
        logger.debug("Failed to query sounddevice audio devices: %s", e)

    if not inputs:
        inputs = [{"index": -1, "name": "Default System Microphone", "channels": 1}]
    if not outputs:
        outputs = [{"index": -1, "name": "Default System Speakers", "channels": 2}]

    return inputs, outputs


class CompanionSettingsWidget(QWidget):
    """Integrated settings panel for S.H.A.M.U. desktop companion & drawer.
    
    Provides:
    1. Audio Input / Output device selector with live hardware enumeration.
    2. Kokoro Neural TTS voice selector with metadata cards and speech speed control.
    3. Accessible Push-to-Talk (PTT) key combination and mode selection (Hold vs Toggle).
    4. Screen-reader accessible semantics, high-contrast indicators, and keyboard navigation.
    """
    settings_saved = Signal(dict)
    voice_test_requested = Signal(str)
    closed = Signal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("CompanionSettingsWidget")

        self._active_voice_id = "af_heart"
        self._active_input_idx = -1
        self._active_output_idx = -1
        self._ptt_hotkey = "Ctrl+Space"
        self._ptt_mode = "hold"
        self._speech_speed = 1.0

        self._init_ui()
        self.refresh_devices()
        self.refresh_voices()

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.setSpacing(12)

        # Header with Back / Done button
        header_layout = QHBoxLayout()
        title_label = QLabel("⚙ <b>Settings & Preferences</b>", self)
        title_label.setStyleSheet("font-size: 14px; color: #00b4d8;")
        title_label.setAccessibleName("Settings and Preferences Header")
        header_layout.addWidget(title_label)

        header_layout.addStretch()

        self.back_btn = QPushButton("✕ Close", self)
        self.back_btn.setFixedSize(68, 26)
        self.back_btn.setStyleSheet("""
            QPushButton {
                background-color: #1e2530;
                color: #a8dadc;
                border: 1px solid #2f3e4e;
                border-radius: 4px;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: #2b394a;
                color: #ffffff;
            }
        """)
        self.back_btn.setToolTip("Return to Workspace Conversation")
        self.back_btn.setAccessibleName("Close Settings Panel")
        self.back_btn.clicked.connect(self.closed.emit)
        header_layout.addWidget(self.back_btn)

        main_layout.addLayout(header_layout)

        # Scrollable settings container
        scroll_area = QScrollArea(self)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        scroll_area.setStyleSheet("background: transparent; border: none;")

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(16)

        # ---------------------------------------------------------------------
        # Section 1: Audio Devices (Microphone & Speaker)
        # ---------------------------------------------------------------------
        audio_group = QFrame(container)
        audio_group.setObjectName("SettingsGroup")
        audio_group.setStyleSheet("""
            QFrame#SettingsGroup {
                background-color: #14171f;
                border: 1px solid #1e2633;
                border-radius: 8px;
                padding: 12px;
            }
        """)
        audio_layout = QVBoxLayout(audio_group)
        audio_layout.setSpacing(8)

        sec1_header = QHBoxLayout()
        sec1_title = QLabel("🎙 <b>Audio Devices</b>", audio_group)
        sec1_title.setStyleSheet("font-size: 12px; color: #78ffe2; font-weight: bold;")
        sec1_header.addWidget(sec1_title)
        sec1_header.addStretch()

        self.refresh_devices_btn = QPushButton("🔄 Refresh", audio_group)
        self.refresh_devices_btn.setFixedSize(74, 22)
        self.refresh_devices_btn.setStyleSheet("""
            QPushButton {
                background-color: #1a2430;
                color: #00b4d8;
                border: 1px solid #00b4d8;
                border-radius: 3px;
                font-size: 10px;
            }
            QPushButton:hover {
                background-color: #00b4d8;
                color: #14171f;
            }
        """)
        self.refresh_devices_btn.setAccessibleName("Refresh Audio Hardware Devices")
        self.refresh_devices_btn.clicked.connect(self.refresh_devices)
        sec1_header.addWidget(self.refresh_devices_btn)
        audio_layout.addLayout(sec1_header)

        # Microphone Input
        mic_label = QLabel("Microphone Input:", audio_group)
        mic_label.setStyleSheet("font-size: 11px; color: #ced4da;")
        audio_layout.addWidget(mic_label)

        self.input_combo = QComboBox(audio_group)
        self.input_combo.setStyleSheet("""
            QComboBox {
                background-color: #1a202c;
                color: #ffffff;
                border: 1px solid #2d3748;
                border-radius: 4px;
                padding: 5px 8px;
                font-size: 11px;
            }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background-color: #1a202c;
                color: #ffffff;
                selection-background-color: #00b4d8;
                selection-color: #000000;
            }
        """)
        self.input_combo.setAccessibleName("Microphone Input Device Selector")
        self.input_combo.setAccessibleDescription("Select which microphone hardware device S.H.A.M.U. listens to")
        self.input_combo.currentIndexChanged.connect(self._on_input_changed)
        audio_layout.addWidget(self.input_combo)

        # Speaker Output
        spk_label = QLabel("Speaker Output:", audio_group)
        spk_label.setStyleSheet("font-size: 11px; color: #ced4da;")
        audio_layout.addWidget(spk_label)

        self.output_combo = QComboBox(audio_group)
        self.output_combo.setStyleSheet("""
            QComboBox {
                background-color: #1a202c;
                color: #ffffff;
                border: 1px solid #2d3748;
                border-radius: 4px;
                padding: 5px 8px;
                font-size: 11px;
            }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background-color: #1a202c;
                color: #ffffff;
                selection-background-color: #00b4d8;
                selection-color: #000000;
            }
        """)
        self.output_combo.setAccessibleName("Speaker Output Device Selector")
        self.output_combo.setAccessibleDescription("Select which speaker or headphone hardware device S.H.A.M.U. plays audio through")
        self.output_combo.currentIndexChanged.connect(self._on_output_changed)
        audio_layout.addWidget(self.output_combo)

        self.device_status_label = QLabel("Enumerating devices...", audio_group)
        self.device_status_label.setStyleSheet("font-size: 10px; color: #8d99ae; font-style: italic;")
        audio_layout.addWidget(self.device_status_label)

        layout.addWidget(audio_group)

        # ---------------------------------------------------------------------
        # Section 2: Kokoro Neural Voice Selector & Pacing
        # ---------------------------------------------------------------------
        voice_group = QFrame(container)
        voice_group.setObjectName("SettingsGroup")
        voice_group.setStyleSheet("""
            QFrame#SettingsGroup {
                background-color: #14171f;
                border: 1px solid #1e2633;
                border-radius: 8px;
                padding: 12px;
            }
        """)
        voice_layout = QVBoxLayout(voice_group)
        voice_layout.setSpacing(8)

        sec2_title = QLabel("🗣 <b>Kokoro Neural TTS Voice</b>", voice_group)
        sec2_title.setStyleSheet("font-size: 12px; color: #78ffe2; font-weight: bold;")
        voice_layout.addWidget(sec2_title)

        # Voice Selector Dropdown
        self.voice_combo = QComboBox(voice_group)
        self.voice_combo.setStyleSheet("""
            QComboBox {
                background-color: #1a202c;
                color: #ffffff;
                border: 1px solid #2d3748;
                border-radius: 4px;
                padding: 5px 8px;
                font-size: 11px;
            }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background-color: #1a202c;
                color: #ffffff;
                selection-background-color: #00b4d8;
                selection-color: #000000;
            }
        """)
        self.voice_combo.setAccessibleName("Kokoro Neural TTS Voice Selector")
        self.voice_combo.setAccessibleDescription("Select the synthesis voice for S.H.A.M.U. speech output")
        self.voice_combo.currentIndexChanged.connect(self._on_voice_changed)
        voice_layout.addWidget(self.voice_combo)

        # Voice Details Card
        self.voice_info_frame = QFrame(voice_group)
        self.voice_info_frame.setStyleSheet("""
            QFrame {
                background-color: #0d1117;
                border: 1px solid #21262d;
                border-radius: 6px;
                padding: 8px;
            }
        """)
        info_layout = QVBoxLayout(self.voice_info_frame)
        info_layout.setContentsMargins(6, 6, 6, 6)
        info_layout.setSpacing(4)

        self.voice_badge_label = QLabel("Voice: Heart (Default) • American Female", self.voice_info_frame)
        self.voice_badge_label.setStyleSheet("font-size: 11px; color: #a8dadc; font-weight: bold;")
        info_layout.addWidget(self.voice_badge_label)

        self.voice_desc_label = QLabel("Language: English (en-US) • Identity: af_heart", self.voice_info_frame)
        self.voice_desc_label.setStyleSheet("font-size: 10px; color: #8d99ae;")
        info_layout.addWidget(self.voice_desc_label)

        voice_layout.addWidget(self.voice_info_frame)

        # Speech Speed Slider
        speed_header = QHBoxLayout()
        speed_label = QLabel("Speech Rate:", voice_group)
        speed_label.setStyleSheet("font-size: 11px; color: #ced4da;")
        speed_header.addWidget(speed_label)

        self.speed_value_label = QLabel("1.0x", voice_group)
        self.speed_value_label.setStyleSheet("font-size: 11px; color: #00b4d8; font-weight: bold;")
        speed_header.addWidget(self.speed_value_label)
        speed_header.addStretch()
        voice_layout.addLayout(speed_header)

        self.speed_slider = QSlider(Qt.Horizontal, voice_group)
        self.speed_slider.setRange(50, 200)  # 0.5x to 2.0x
        self.speed_slider.setValue(100)
        self.speed_slider.setStyleSheet("""
            QSlider::groove:horizontal {
                height: 4px;
                background: #2d3748;
                border-radius: 2px;
            }
            QSlider::sub-page:horizontal {
                background: #00b4d8;
                border-radius: 2px;
            }
            QSlider::handle:horizontal {
                background: #ffffff;
                border: 1px solid #00b4d8;
                width: 14px;
                margin-top: -5px;
                margin-bottom: -5px;
                border-radius: 7px;
            }
        """)
        self.speed_slider.setAccessibleName("Speech Rate Slider")
        self.speed_slider.valueChanged.connect(self._on_speed_changed)
        voice_layout.addWidget(self.speed_slider)

        # Voice Test Button
        self.test_voice_btn = QPushButton("🔊 Test Voice Preview", voice_group)
        self.test_voice_btn.setStyleSheet("""
            QPushButton {
                background-color: #1a2430;
                color: #78ffe2;
                border: 1px solid #78ffe2;
                border-radius: 4px;
                padding: 6px;
                font-size: 11px;
                font-weight: bold;
            }
            QPushButton:hover {
                background-color: #78ffe2;
                color: #14171f;
            }
        """)
        self.test_voice_btn.setAccessibleName("Test Selected Voice Preview")
        self.test_voice_btn.clicked.connect(self._on_test_voice)
        voice_layout.addWidget(self.test_voice_btn)

        layout.addWidget(voice_group)

        # ---------------------------------------------------------------------
        # Section 3: Accessible Push-to-Talk & Hotkeys
        # ---------------------------------------------------------------------
        hotkey_group = QFrame(container)
        hotkey_group.setObjectName("SettingsGroup")
        hotkey_group.setStyleSheet("""
            QFrame#SettingsGroup {
                background-color: #14171f;
                border: 1px solid #1e2633;
                border-radius: 8px;
                padding: 12px;
            }
        """)
        hotkey_layout = QVBoxLayout(hotkey_group)
        hotkey_layout.setSpacing(8)

        sec3_title = QLabel("⌨ <b>Accessible Push-to-Talk & Hotkeys</b>", hotkey_group)
        sec3_title.setStyleSheet("font-size: 12px; color: #78ffe2; font-weight: bold;")
        hotkey_layout.addWidget(sec3_title)

        # PTT Key Combination Dropdown
        ptt_lbl = QLabel("PTT Hotkey Combination:", hotkey_group)
        ptt_lbl.setStyleSheet("font-size: 11px; color: #ced4da;")
        hotkey_layout.addWidget(ptt_lbl)

        self.hotkey_combo = QComboBox(hotkey_group)
        self.hotkey_combo.setStyleSheet("""
            QComboBox {
                background-color: #1a202c;
                color: #ffffff;
                border: 1px solid #2d3748;
                border-radius: 4px;
                padding: 5px 8px;
                font-size: 11px;
            }
            QComboBox::drop-down { border: none; }
            QComboBox QAbstractItemView {
                background-color: #1a202c;
                color: #ffffff;
                selection-background-color: #00b4d8;
                selection-color: #000000;
            }
        """)
        self.hotkey_combo.addItems([
            "Ctrl + Space (Default)",
            "Alt + Space",
            "Shift + Space",
            "Ctrl + Shift + Space",
            "F13 (Dedicated Hardware Key)",
            "F24 (Assistive Switch Key)",
        ])
        self.hotkey_combo.setAccessibleName("Push to Talk Hotkey Selector")
        self.hotkey_combo.currentIndexChanged.connect(self._on_hotkey_changed)
        hotkey_layout.addWidget(self.hotkey_combo)

        # Interaction Mode: Hold to Speak vs Toggle Speak
        mode_lbl = QLabel("Activation Mode:", hotkey_group)
        mode_lbl.setStyleSheet("font-size: 11px; color: #ced4da;")
        hotkey_layout.addWidget(mode_lbl)

        self.mode_group = QButtonGroup(self)
        self.radio_hold = QRadioButton("Hold to Speak (Release to Send)", hotkey_group)
        self.radio_hold.setChecked(True)
        self.radio_hold.setStyleSheet("color: #e8fffa; font-size: 11px;")
        self.radio_hold.setAccessibleName("Hold to speak activation mode")
        self.mode_group.addButton(self.radio_hold, 1)
        hotkey_layout.addWidget(self.radio_hold)

        self.radio_toggle = QRadioButton("Toggle to Speak (Click/Press once to Start, again to Finish)", hotkey_group)
        self.radio_toggle.setStyleSheet("color: #e8fffa; font-size: 11px;")
        self.radio_toggle.setAccessibleName("Toggle to speak activation mode")
        self.mode_group.addButton(self.radio_toggle, 2)
        hotkey_layout.addWidget(self.radio_toggle)

        self.mode_group.buttonClicked.connect(self._on_mode_changed)

        # Accessibility Help Tip
        access_note = QLabel(
            "💡 <i>Tip: High-contrast shortcuts and screen-reader tags enabled. "
            "Press Escape or Click Close to return to conversation.</i>",
            hotkey_group
        )
        access_note.setWordWrap(True)
        access_note.setStyleSheet("font-size: 10px; color: #8d99ae; margin-top: 4px;")
        hotkey_layout.addWidget(access_note)

        layout.addWidget(hotkey_group)

        scroll_area.setWidget(container)
        main_layout.addWidget(scroll_area, stretch=1)

        # ---------------------------------------------------------------------
        # Bottom Action Bar: Save / Reset Defaults
        # ---------------------------------------------------------------------
        action_bar = QHBoxLayout()
        action_bar.setSpacing(8)

        self.reset_btn = QPushButton("↺ Defaults", self)
        self.reset_btn.setFixedSize(80, 30)
        self.reset_btn.setStyleSheet("""
            QPushButton {
                background-color: #21262d;
                color: #8d99ae;
                border: 1px solid #30363d;
                border-radius: 4px;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: #30363d;
                color: #ffffff;
            }
        """)
        self.reset_btn.setAccessibleName("Reset settings to default values")
        self.reset_btn.clicked.connect(self.reset_defaults)
        action_bar.addWidget(self.reset_btn)

        action_bar.addStretch()

        self.save_btn = QPushButton("✓ Save & Apply", self)
        self.save_btn.setFixedSize(110, 30)
        self.save_btn.setStyleSheet("""
            QPushButton {
                background-color: #00b4d8;
                color: #0d1117;
                font-weight: bold;
                border: none;
                border-radius: 4px;
                font-size: 11px;
            }
            QPushButton:hover {
                background-color: #78ffe2;
            }
        """)
        self.save_btn.setAccessibleName("Save and apply current settings")
        self.save_btn.clicked.connect(self.save_settings)
        action_bar.addWidget(self.save_btn)

        main_layout.addLayout(action_bar)

    # -------------------------------------------------------------------------
    # Hardware & Catalog Enumeration
    # -------------------------------------------------------------------------
    def refresh_devices(self):
        """Re-scans system audio hardware and populates combo boxes."""
        inputs, outputs = query_audio_devices()

        self.input_combo.blockSignals(True)
        self.input_combo.clear()
        for dev in inputs:
            self.input_combo.addItem(f"{dev['name']} ({dev['channels']} ch)", dev["index"])
        self.input_combo.blockSignals(False)

        self.output_combo.blockSignals(True)
        self.output_combo.clear()
        for dev in outputs:
            self.output_combo.addItem(f"{dev['name']} ({dev['channels']} ch)", dev["index"])
        self.output_combo.blockSignals(False)

        self.device_status_label.setText(
            f"Detected {len(inputs)} input device(s) and {len(outputs)} output device(s)."
        )

    def refresh_voices(self):
        """Populates Kokoro voices dropdown from authoritative catalog."""
        self.voice_combo.blockSignals(True)
        self.voice_combo.clear()

        # Prioritize high-quality curated voices first
        priority_ids = [
            "af_heart", "af_bella", "af_nicole", "af_sky", "af_aoede",
            "am_adam", "am_michael", "am_echo",
            "bf_emma", "bf_isabella", "bm_george", "bm_lewis",
            "hf_alpha", "hm_omega",
        ]

        added_ids = set()
        for vid in priority_ids:
            if vid in KOKORO_VOICES:
                v = KOKORO_VOICES[vid]
                name = getattr(v, "display_name", getattr(v, "name", vid))
                self.voice_combo.addItem(f"{name} ({v.accent} {v.gender}) - {v.language_name}", vid)
                added_ids.add(vid)

        # Add any remaining cataloged voices
        for vid, v in KOKORO_VOICES.items():
            if vid not in added_ids:
                name = getattr(v, "display_name", getattr(v, "name", vid))
                self.voice_combo.addItem(f"{name} ({v.accent} {v.gender}) - {v.language_name}", vid)
                added_ids.add(vid)

        if self.voice_combo.count() == 0:
            # Fallback entry
            self.voice_combo.addItem("Heart (Default American Female)", "af_heart")

        self.voice_combo.blockSignals(False)
        self._update_voice_info_display(self._active_voice_id)

    # -------------------------------------------------------------------------
    # Event Handlers & Value Synchronizers
    # -------------------------------------------------------------------------
    def _on_input_changed(self, idx: int):
        self._active_input_idx = self.input_combo.currentData()

    def _on_output_changed(self, idx: int):
        self._active_output_idx = self.output_combo.currentData()

    def _on_voice_changed(self, idx: int):
        vid = self.voice_combo.currentData() or "af_heart"
        self._active_voice_id = vid
        self._update_voice_info_display(vid)

    def _update_voice_info_display(self, voice_id: str):
        v = KOKORO_VOICES.get(voice_id)
        if v:
            name = getattr(v, "display_name", getattr(v, "name", voice_id))
            vid_str = getattr(v, "id", getattr(v, "voice_id", voice_id))
            self.voice_badge_label.setText(f"Voice: {name} • {v.accent} {v.gender}")
            self.voice_desc_label.setText(f"Language: {v.language_name} ({v.language_code}) • ID: {vid_str}")
        else:
            self.voice_badge_label.setText(f"Voice: {voice_id}")
            self.voice_desc_label.setText(f"ID: {voice_id}")

    def _on_speed_changed(self, val: int):
        self._speech_speed = val / 100.0
        self.speed_value_label.setText(f"{self._speech_speed:.1f}x")

    def _on_hotkey_changed(self, idx: int):
        raw = self.hotkey_combo.currentText().split("(")[0].strip()
        self._ptt_hotkey = raw

    def _on_mode_changed(self, btn):
        self._ptt_mode = "hold" if btn == self.radio_hold else "toggle"

    def _on_test_voice(self):
        self.voice_test_requested.emit(self._active_voice_id)

    # -------------------------------------------------------------------------
    # Public API & State Export
    # -------------------------------------------------------------------------
    def get_settings(self) -> Dict[str, Any]:
        """Returns the current settings snapshot."""
        return {
            "input_device_index": self._active_input_idx,
            "output_device_index": self._active_output_idx,
            "voice_id": self._active_voice_id,
            "speech_speed": self._speech_speed,
            "ptt_hotkey": self._ptt_hotkey,
            "ptt_mode": self._ptt_mode,
        }

    def set_settings(self, settings: Dict[str, Any]):
        """Populates widget controls from settings dictionary."""
        if "voice_id" in settings:
            vid = settings["voice_id"]
            self._active_voice_id = vid
            idx = self.voice_combo.findData(vid)
            if idx >= 0:
                self.voice_combo.setCurrentIndex(idx)
            self._update_voice_info_display(vid)

        if "speech_speed" in settings:
            spd = float(settings["speech_speed"])
            self._speech_speed = spd
            self.speed_slider.setValue(int(spd * 100))

        if "ptt_hotkey" in settings:
            hotkey = settings["ptt_hotkey"]
            self._ptt_hotkey = hotkey
            for i in range(self.hotkey_combo.count()):
                if hotkey.lower() in self.hotkey_combo.itemText(i).lower():
                    self.hotkey_combo.setCurrentIndex(i)
                    break

        if "ptt_mode" in settings:
            mode = settings["ptt_mode"]
            self._ptt_mode = mode
            if mode == "toggle":
                self.radio_toggle.setChecked(True)
            else:
                self.radio_hold.setChecked(True)

    def save_settings(self):
        """Emits settings_saved with active configurations."""
        snapshot = self.get_settings()
        self.settings_saved.emit(snapshot)

    def reset_defaults(self):
        """Restores default values across all controls."""
        self.set_settings({
            "input_device_index": -1,
            "output_device_index": -1,
            "voice_id": "af_heart",
            "speech_speed": 1.0,
            "ptt_hotkey": "Ctrl+Space",
            "ptt_mode": "hold",
        })
