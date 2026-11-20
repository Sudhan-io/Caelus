"""CAELUS Native Windows GUI Subsystem."""

from caelus.ui.window import MainWindow, UIBridge
from caelus.ui.bridge import CompanionState
from caelus.ui.companion_window import CompanionWindow
from caelus.ui.speech_bubble import SpeechBubbleWidget, SpeechBubble
from caelus.ui.drawer import CompanionWorkspaceDrawer, WorkspaceDrawer
from caelus.ui.settings_card import CompanionSettingsWidget, query_audio_devices
from caelus.ui.tray import CaelusTrayIcon
from caelus.ui import hotkey
from caelus.ui.hotkey import GlobalHotkeyListener
from caelus.ui.approval_modal import ApprovalModal
from caelus.ui.theme import FLUENT_DARK_THEME
from caelus.ui.drawer_service import (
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
    "CaelusTrayIcon",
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

