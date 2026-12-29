import ctypes
from ctypes import wintypes
from pathlib import Path

from caelus.win32_types import (
    OVERLAPPED,
    configure_advapi32,
    configure_crypt32,
    configure_kernel32,
    configure_user32,
)


class _FakeFunction:
    pass


class _FakeDll:
    def __init__(self):
        self.functions = {}

    def __getattr__(self, name):
        return self.functions.setdefault(name, _FakeFunction())


def test_kernel32_signatures_use_handle() -> None:
    kernel32 = configure_kernel32(_FakeDll())
    assert kernel32.CreateMutexW.restype is wintypes.HANDLE
    assert kernel32.CreateEventW.restype is wintypes.HANDLE
    assert kernel32.GetCurrentProcess.restype is wintypes.HANDLE
    assert kernel32.CloseHandle.argtypes == [wintypes.HANDLE]
    assert kernel32.WaitForSingleObject.argtypes == [wintypes.HANDLE, wintypes.DWORD]
    assert kernel32.LocalFree.argtypes == [wintypes.HANDLE]
    assert kernel32.LocalFree.restype is wintypes.HANDLE
    assert kernel32.ConnectNamedPipe.argtypes[0] is wintypes.HANDLE
    assert kernel32.ConnectNamedPipe.argtypes[1]._type_ is OVERLAPPED


def test_overlapped_event_field_uses_handle() -> None:
    fields = dict(OVERLAPPED._fields_)
    assert fields["hEvent"] is wintypes.HANDLE


def test_advapi32_signatures_use_handle() -> None:
    advapi32 = configure_advapi32(_FakeDll())
    assert advapi32.OpenProcessToken.argtypes[0] is wintypes.HANDLE
    assert advapi32.OpenProcessToken.argtypes[2]._type_ is wintypes.HANDLE
    assert advapi32.CreateRestrictedToken.argtypes[0] is wintypes.HANDLE
    assert advapi32.CreateRestrictedToken.argtypes[-1]._type_ is wintypes.HANDLE


def test_crypt32_and_user32_signatures_are_typed() -> None:
    class DataBlob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

    crypt32 = configure_crypt32(_FakeDll(), DataBlob)
    assert crypt32.CryptProtectData.argtypes[1] is wintypes.LPCWSTR
    assert crypt32.CryptUnprotectData.argtypes[1]._type_ is wintypes.LPWSTR
    assert crypt32.CryptProtectData.restype is wintypes.BOOL
    user32 = configure_user32(_FakeDll())
    assert user32.SetProcessDpiAwarenessContext.argtypes == [wintypes.HANDLE]


def test_scoped_modules_have_no_raw_void_pointer() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "caelus"
    paths = [
        root / "core" / "service.py",
        *sorted((root / "ipc").glob("*.py")),
        *sorted((root / "security").glob("*.py")),
    ]
    for path in paths:
        assert "c_void_p" not in path.read_text(encoding="utf_8"), path


def test_configure_tolerates_minimal_fake_dlls_and_caches() -> None:
    class Func:
        pass

    class Dll:
        def __init__(self) -> None:
            self.LocalFree = Func()
            self.GetCursorPos = Func()

    dll = Dll()
    configure_kernel32(dll)
    configure_user32(dll, point=wintypes.POINT)
    assert dll.LocalFree.argtypes == [wintypes.HANDLE]
    assert dll.GetCursorPos.restype is wintypes.BOOL
    replacement = Func()
    dll.LocalFree = replacement
    configure_kernel32(dll)
    assert not hasattr(replacement, "argtypes")
