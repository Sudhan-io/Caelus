"""Caelus Desktop Experience Subsystem (Phase 3)."""

from caelus.desktop.shell import CaelusDesktopShell
from caelus.desktop.adapter import DesktopBackendAdapter
from caelus.desktop.ipc_bridge import IPCMessage, CaelusWebChannelBridge
from caelus.desktop.main import main

__all__ = [
    "CaelusDesktopShell",
    "DesktopBackendAdapter",
    "CaelusWebChannelBridge",
    "IPCMessage",
    "main",
]
