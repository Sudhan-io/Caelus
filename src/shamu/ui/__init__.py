"""SHAMU Native Windows GUI Subsystem."""

from shamu.ui.window import MainWindow, UIBridge
from shamu.ui.bridge import CompanionState
from shamu.ui.companion_window import CompanionWindow
from shamu.ui.speech_bubble import SpeechBubbleWidget, SpeechBubble
from shamu.ui.drawer import CompanionWorkspaceDrawer, WorkspaceDrawer
from shamu.ui.settings_card import CompanionSettingsWidget, query_audio_devices
from shamu.ui.tray import ShamuTrayIcon
from shamu.ui import hotkey
from shamu.ui.hotkey import GlobalHotkeyListener
from shamu.ui.approval_modal import ApprovalModal
from shamu.ui.theme import FLUENT_DARK_THEME
from shamu.ui.drawer_service import (
    DrawerPresenter,
    TaskHistoryItem,
    MemorySearchResultItem,
    get_drawer_presenter,
    get_drawer_task_history,
    search_drawer_memory,
    search_drawer_memory_async,
    get_drawer_memory_categories,
    format_drawer_dag_markdown,
    format_drawer_dag_html,
)

__all__ = [
    "MainWindow",
    "UIBridge",
    "CompanionState",
    "CompanionWindow",
    "SpeechBubbleWidget",
    "SpeechBubble",
    "CompanionWorkspaceDrawer",
    "WorkspaceDrawer",
    "CompanionSettingsWidget",
    "query_audio_devices",
    "ShamuTrayIcon",
    "GlobalHotkeyListener",
    "ApprovalModal",
    "FLUENT_DARK_THEME",
    "DrawerPresenter",
    "TaskHistoryItem",
    "MemorySearchResultItem",
    "get_drawer_presenter",
    "get_drawer_task_history",
    "search_drawer_memory",
    "search_drawer_memory_async",
    "get_drawer_memory_categories",
    "format_drawer_dag_markdown",
    "format_drawer_dag_html",
]

