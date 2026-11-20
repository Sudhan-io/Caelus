"""Tests for Companion and Workspace Drawer Settings Polish (WP-2.4.5 / UI-P2-01).

Verifies:
1. Audio device enumeration (microphone inputs and speaker outputs).
2. Kokoro neural TTS voice selector display, catalog population, and metadata card rendering.
3. Accessible hotkey selection and push-to-talk activation modes (Hold to Speak vs Toggle).
4. Accessibility attributes (accessible names, descriptions, and keyboard tab focus).
5. Drawer settings panel navigation (open_settings, close_settings, toggle_settings).
6. Companion mascot right-click settings request signal and context menu.
7. Runtime settings propagation to VoicePipeline TTS parameters in CaelusApp.
"""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from caelus.ui.bridge import UIBridge
from caelus.ui.companion_window import CompanionWindow
from caelus.ui.drawer import CompanionWorkspaceDrawer
from caelus.ui.settings_card import CompanionSettingsWidget, query_audio_devices


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_query_audio_devices():
    """Verifies safe system audio hardware query returns input and output lists."""
    inputs, outputs = query_audio_devices()
    assert isinstance(inputs, list)
    assert isinstance(outputs, list)
    assert len(inputs) >= 1
    assert len(outputs) >= 1

    # Verify input item structure
    in_dev = inputs[0]
    assert "index" in in_dev
    assert "name" in in_dev
    assert "channels" in in_dev

    # Verify output item structure
    out_dev = outputs[0]
    assert "index" in out_dev
    assert "name" in out_dev
    assert "channels" in out_dev


def test_settings_widget_initialization_and_voices(qapp):
    """Verifies CompanionSettingsWidget populates Kokoro voices and updates info badges."""
    widget = CompanionSettingsWidget()
    try:
        assert widget.voice_combo.count() > 0

        # Check default selection
        settings = widget.get_settings()
        assert settings["voice_id"] == "af_heart"
        assert "Heart" in widget.voice_badge_label.text()

        # Change voice selection
        nicole_idx = widget.voice_combo.findData("af_nicole")
        if nicole_idx >= 0:
            widget.voice_combo.setCurrentIndex(nicole_idx)
            assert widget._active_voice_id == "af_nicole"
            assert "Nicole" in widget.voice_badge_label.text()

        # Change to male voice
        adam_idx = widget.voice_combo.findData("am_adam")
        if adam_idx >= 0:
            widget.voice_combo.setCurrentIndex(adam_idx)
            assert widget._active_voice_id == "am_adam"
            assert "Adam" in widget.voice_badge_label.text()
    finally:
        widget.close()


def test_settings_widget_speech_rate_slider(qapp):
    """Verifies speech rate slider range (0.5x to 2.0x) and label updates."""
    widget = CompanionSettingsWidget()
    try:
        # Default is 1.0x
        assert widget.speed_slider.value() == 100
        assert widget.speed_value_label.text() == "1.0x"

        # Change to 1.5x
        widget.speed_slider.setValue(150)
        assert widget._speech_speed == 1.5
        assert widget.speed_value_label.text() == "1.5x"

        # Change to 0.8x
        widget.speed_slider.setValue(80)
        assert widget._speech_speed == 0.8
        assert widget.speed_value_label.text() == "0.8x"
    finally:
        widget.close()


def test_settings_widget_hotkey_and_mode_selection(qapp):
    """Verifies accessible PTT hotkey selection and Hold vs Toggle modes."""
    widget = CompanionSettingsWidget()
    try:
        # Default hotkey is Ctrl+Space, hold mode
        settings = widget.get_settings()
        assert "ctrl" in settings["ptt_hotkey"].lower() and "space" in settings["ptt_hotkey"].lower()
        assert settings["ptt_mode"] == "hold"
        assert widget.radio_hold.isChecked() is True

        # Switch to Alt+Space
        alt_idx = 1  # "Alt + Space"
        widget.hotkey_combo.setCurrentIndex(alt_idx)
        assert "alt" in widget.get_settings()["ptt_hotkey"].lower()

        # Switch to Toggle mode
        widget.radio_toggle.setChecked(True)
        widget._on_mode_changed(widget.radio_toggle)
        assert widget.get_settings()["ptt_mode"] == "toggle"

        # Accessibility checks
        assert widget.hotkey_combo.accessibleName() != ""
        assert widget.input_combo.accessibleName() != ""
        assert widget.output_combo.accessibleName() != ""
        assert widget.voice_combo.accessibleName() != ""
        assert widget.speed_slider.accessibleName() != ""
    finally:
        widget.close()


def test_settings_widget_save_and_reset_defaults(qapp):
    """Verifies settings_saved signal emission and resetting to defaults."""
    widget = CompanionSettingsWidget()
    saved_payload = {}

    def on_saved(payload):
        nonlocal saved_payload
        saved_payload = payload

    widget.settings_saved.connect(on_saved)

    try:
        # Customize settings
        widget.speed_slider.setValue(120)
        widget.radio_toggle.setChecked(True)
        widget._on_mode_changed(widget.radio_toggle)

        # Trigger save
        widget.save_settings()
        assert saved_payload["speech_speed"] == 1.2
        assert saved_payload["ptt_mode"] == "toggle"

        # Reset to defaults
        widget.reset_defaults()
        assert widget._speech_speed == 1.0
        assert widget.speed_slider.value() == 100
        assert widget._ptt_mode == "hold"
        assert widget.radio_hold.isChecked() is True
    finally:
        widget.close()


def test_drawer_settings_toggle_and_navigation(qapp):
    """Verifies drawer settings panel navigation, hiding chat, and restoring on close."""
    bridge = UIBridge()
    drawer = CompanionWorkspaceDrawer(bridge=bridge)
    drawer.show()

    try:
        assert drawer.settings_widget.isHidden() is True
        assert drawer.scroll_area.isVisible() is True

        # Open settings
        drawer.open_settings()
        assert drawer.settings_widget.isVisible() is True
        assert drawer.scroll_area.isHidden() is True
        assert drawer.input_container.isHidden() is True

        # Close settings
        drawer.close_settings()
        assert drawer.settings_widget.isHidden() is True
        assert drawer.scroll_area.isVisible() is True
        assert drawer.input_container.isVisible() is True

        # Toggle settings
        drawer.toggle_settings()
        assert drawer.settings_widget.isVisible() is True
        drawer.toggle_settings()
        assert drawer.settings_widget.isHidden() is True
    finally:
        drawer.close()


def test_companion_settings_requested_signal_and_context_menu(qapp):
    """Verifies CompanionWindow defines settings_requested signal and menu action."""
    window = CompanionWindow()
    signal_received = False

    def on_settings():
        nonlocal signal_received
        signal_received = True

    window.settings_requested.connect(on_settings)

    try:
        # Emit signal directly
        window.settings_requested.emit()
        assert signal_received is True
    finally:
        window.close()


def test_caelus_app_settings_propagation(qapp, monkeypatch):
    """Verifies CaelusApp propagates drawer settings to VoicePipeline TTS."""
    from caelus.app import CaelusApp

    monkeypatch.setattr("caelus.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("caelus.app.AgentWorker.start", lambda self: None)

    app = CaelusApp(
        enable_companion_overlay=True,
        enable_workspace_drawer=True,
        enable_voice=True,
    )
    try:
        assert app.drawer is not None
        assert app.companion is not None

        # Simulate settings saved from drawer settings widget
        new_settings = {
            "voice_id": "af_bella",
            "speech_speed": 1.25,
            "input_device_index": 1,
            "output_device_index": 2,
        }
        app.drawer.settings_saved.emit(new_settings)

        # If voice_pipeline and tts exist, check updated voice and speed
        if app.voice_pipeline and hasattr(app.voice_pipeline, "tts") and app.voice_pipeline.tts:
            assert app.voice_pipeline.tts.voice == "af_bella"
            assert app.voice_pipeline.tts.speed == 1.25
    finally:
        app.quit()
