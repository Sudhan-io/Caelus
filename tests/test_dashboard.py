"""Tests for Caelus Standalone Desktop Dashboard."""

import pytest
from PySide6.QtWidgets import QApplication

from caelus.config import CaelusConfig, MemoryConfig
from caelus.desktop.dashboard import CaelusDashboardWindow, VoiceSynthesisTestWorker
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.firewall import ExecutionFirewall
from caelus.speech.tts import TextToSpeech
from caelus.types import MemoryRecord


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def test_dashboard_initialization_all_tabs(qapp, tmp_path):
    """Verifies that CaelusDashboardWindow instantiates with all 8 operational tabs."""
    db_path = tmp_path / "test_memory.db"
    store = SQLiteMemoryStore(config=MemoryConfig(db_path=str(db_path)))
    firewall = ExecutionFirewall()
    config = CaelusConfig()

    dashboard = CaelusDashboardWindow(
        config=config,
        memory_store=store,
        firewall=firewall,
        voice_pipeline=None,
    )

    assert dashboard.tabs.count() == 8
    tab_titles = [dashboard.tabs.tabText(i) for i in range(dashboard.tabs.count())]
    assert "Overview" in tab_titles[0]
    assert "Conversations" in tab_titles[1]
    assert "Memory" in tab_titles[2]
    assert "Models" in tab_titles[3]
    assert "Voice" in tab_titles[4]
    assert "Tools" in tab_titles[5]
    assert "Security" in tab_titles[6]
    assert "Settings" in tab_titles[7]

    # Refresh data does not throw
    dashboard.refresh_all_data()

    store.close()
    dashboard.close()


def test_dashboard_settings_signals(qapp, tmp_path):
    """Verifies settings signal emission from dashboard."""
    db_path = tmp_path / "test_memory_settings.db"
    store = SQLiteMemoryStore(config=MemoryConfig(db_path=str(db_path)))
    dashboard = CaelusDashboardWindow(
        config=CaelusConfig(),
        memory_store=store,
    )

    emitted_settings = []
    dashboard.settings_changed.connect(emitted_settings.append)

    # Change orb size slider & trigger save
    dashboard.slider_orb_size.setValue(88)
    dashboard.btn_save_settings.click()
    assert any("orb_size" in s and s["orb_size"] == 88 for s in emitted_settings)

    # Trigger reset position
    dashboard.btn_reset_pos.click()
    assert any("reset_orb_position" in s and s["reset_orb_position"] is True for s in emitted_settings)

    store.close()
    dashboard.close()


def test_dashboard_memory_inspection(qapp, tmp_path):
    """Verifies memory records display and inspection in dashboard."""
    db_path = tmp_path / "test_mem_inspect.db"
    store = SQLiteMemoryStore(config=MemoryConfig(db_path=str(db_path)))
    store._sync_store(MemoryRecord(id="mem_1", content="User prefers dark mode", category="preferences", source="user"))

    dashboard = CaelusDashboardWindow(
        config=CaelusConfig(),
        memory_store=store,
    )

    dashboard._refresh_memories()
    assert dashboard.tbl_memory.rowCount() >= 1

    # Select row 0
    dashboard.tbl_memory.selectRow(0)
    dashboard._on_memory_selected()
    assert "preferences" in dashboard.lbl_mem_detail.text()
    assert "dark mode" in dashboard.lbl_mem_detail.text()

    store.close()
    dashboard.close()


def test_voice_synthesis_worker_thread_safe(qapp):
    """Verifies VoiceSynthesisTestWorker runs asynchronously and emits finished signal."""
    tts = TextToSpeech()
    worker = VoiceSynthesisTestWorker(tts=tts, voice_pipeline=None, text="Test", engine_override="sapi5")

    results = []
    worker.finished_signal.connect(lambda ok, msg: results.append((ok, msg)))
    worker.start()
    worker.wait(10000)
    qapp.processEvents()

    assert len(results) == 1
    ok, msg = results[0]
    assert ok is True
    assert "SAPI5" in msg or "succeeded" in msg
