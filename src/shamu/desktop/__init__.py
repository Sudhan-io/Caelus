"""S.H.A.M.U. Desktop Experience Subsystem (Phase 3)."""

from shamu.desktop.shell import ShamuDesktopShell
from shamu.desktop.adapter import DesktopBackendAdapter
from shamu.desktop.ipc_bridge import IPCMessage, ShamuWebChannelBridge
from shamu.desktop.main import main

__all__ = [
    "ShamuDesktopShell",
    "DesktopBackendAdapter",
    "ShamuWebChannelBridge",
    "IPCMessage",
    "main",
]
