"""Win32 HKCU\\Software\\Caelus\\Security sync-root anchor for M3 deletion tombstones."""

from __future__ import annotations

import sys
from typing import Dict, Optional, Protocol

SYNC_ROOT_KEY_PATH = r"Software\Caelus\Security"


class SyncRootBackend(Protocol):
    """Protocol allowing deterministic unit testing without mutating real HKCU."""

    def read_anchor(self) -> Dict[str, object]: ...
    def write_anchor(self, seq: int, tail_hmac: str, memory_epoch: int = 1) -> None: ...


class WindowsRegistrySyncRoot:
    """Persists monotonic tombstone ledger sequence and tail HMAC in HKCU\\Software\\Caelus\\Security."""

    def __init__(self, subkey: str = SYNC_ROOT_KEY_PATH) -> None:
        self.subkey = subkey

    def read_anchor(self) -> Dict[str, object]:
        if sys.platform != "win32":
            return {"seq": 0, "tail_hmac": "", "memory_epoch": 1}
        import winreg

        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.subkey, 0, winreg.KEY_READ)
        except FileNotFoundError:
            return {"seq": 0, "tail_hmac": "", "memory_epoch": 1}

        with key:
            try:
                seq, seq_type = winreg.QueryValueEx(key, "DeletionLedgerSeq")
                tail, tail_type = winreg.QueryValueEx(key, "DeletionLedgerTailHmac")
            except FileNotFoundError as exc:
                raise RuntimeError(f"Corrupt HKCU sync-root anchor: missing required value ({exc}).") from exc
            if seq_type not in (winreg.REG_QWORD, winreg.REG_DWORD) or tail_type != winreg.REG_SZ:
                raise RuntimeError("Corrupt HKCU sync-root anchor: unexpected registry value type.")
            try:
                epoch, _ = winreg.QueryValueEx(key, "MemoryEpoch")
            except FileNotFoundError:
                epoch = 1
            return {
                "seq": int(seq),
                "tail_hmac": str(tail),
                "memory_epoch": int(epoch),
            }

    def write_anchor(self, seq: int, tail_hmac: str, memory_epoch: int = 1) -> None:
        if sys.platform != "win32":
            return
        import winreg

        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER,
            self.subkey,
            0,
            winreg.KEY_WRITE,
        ) as key:
            winreg.SetValueEx(key, "DeletionLedgerSeq", 0, winreg.REG_QWORD, int(seq))
            winreg.SetValueEx(key, "DeletionLedgerTailHmac", 0, winreg.REG_SZ, str(tail_hmac))
            winreg.SetValueEx(key, "MemoryEpoch", 0, winreg.REG_QWORD, int(memory_epoch))


class InMemorySyncRoot:
    """In-memory sync-root backend for isolated tests."""

    def __init__(self, seq: int = 0, tail_hmac: str = "", memory_epoch: int = 1) -> None:
        self._state: Dict[str, object] = {
            "seq": seq,
            "tail_hmac": tail_hmac,
            "memory_epoch": memory_epoch,
        }

    def read_anchor(self) -> Dict[str, object]:
        return dict(self._state)

    def write_anchor(self, seq: int, tail_hmac: str, memory_epoch: int = 1) -> None:
        self._state = {
            "seq": int(seq),
            "tail_hmac": str(tail_hmac),
            "memory_epoch": int(memory_epoch),
        }
