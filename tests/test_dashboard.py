"""Tests for S.H.A.M.U. Standalone Desktop Dashboard."""

import pytest
from PySide6.QtWidgets import QApplication

from shamu.config import ShamuConfig, MemoryConfig
from shamu.desktop.dashboard import ShamuDashboardWindow
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.security.firewall import ExecutionFirewall


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    return app


def test_dashboard_initialization_all_tabs(qapp, tmp_path):
    """Verifies that ShamuDashboardWindow instantiates with all 8 operational tabs."""
    db_path = tmp_path / "test_memory.db"
    store = SQLiteMemoryStore(config=MemoryConfig(db_path=str(db_path)))
    firewall = ExecutionFirewall()
    config = ShamuConfig()

    dashboard = ShamuDashboardWindow(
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
    dashboard = ShamuDashboardWindow(
        config=ShamuConfig(),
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
