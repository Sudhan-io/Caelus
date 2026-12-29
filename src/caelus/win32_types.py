"""Typed Win32 ctypes signatures shared by Windows facing modules."""

import ctypes
import weakref
from ctypes import wintypes
from typing import Any


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    ]


class OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("Sid", wintypes.LPVOID),
        ("Attributes", wintypes.DWORD),
    ]


class TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", SID_AND_ATTRIBUTES)]


class CRYPTPROTECT_PROMPTSTRUCT(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("dwPromptFlags", wintypes.DWORD),
        ("hwndApp", wintypes.HANDLE),
        ("szPrompt", wintypes.LPCWSTR),
    ]


_configured: "weakref.WeakKeyDictionary[Any, dict[str, tuple[tuple[Any, ...], Any]]]" = weakref.WeakKeyDictionary()


def _set_signature(dll: Any, name: str, argtypes: list, restype: Any) -> None:
    signature = (tuple(argtypes), restype)
    try:
        signatures = _configured.setdefault(dll, {})
    except TypeError:
        signatures = None
    if signatures is not None and signatures.get(name) == signature:
        return
    func = getattr(dll, name, None)
    if func is None:
        return
    func.argtypes = argtypes
    func.restype = restype
    if signatures is not None:
        signatures[name] = signature


def configure_kernel32(
    kernel32: Any,
    *,
    security_attributes: Any = SECURITY_ATTRIBUTES,
    overlapped: Any = OVERLAPPED,
    job_info: Any = None,
    thread_entry: Any = None,
    startup_info: Any = None,
    process_information: Any = None,
) -> Any:
    """Apply typed signatures to the kernel32 functions Caelus calls."""
    handle = wintypes.HANDLE
    dword = wintypes.DWORD
    boolean = wintypes.BOOL
    security_pointer = ctypes.POINTER(security_attributes)
    overlapped_pointer = ctypes.POINTER(overlapped)
    signatures = {
        "AssignProcessToJobObject": ([handle, handle], boolean),
        "CancelIoEx": ([handle, overlapped_pointer], boolean),
        "CloseHandle": ([handle], boolean),
        "ConnectNamedPipe": ([handle, overlapped_pointer], boolean),
        "CreateEventW": ([security_pointer, boolean, boolean, wintypes.LPCWSTR], handle),
        "CreateFileW": (
            [wintypes.LPCWSTR, dword, dword, security_pointer, dword, dword, handle],
            handle,
        ),
        "CreateJobObjectW": ([security_pointer, wintypes.LPCWSTR], handle),
        "CreateMutexW": ([security_pointer, boolean, wintypes.LPCWSTR], handle),
        "CreateNamedPipeW": (
            [wintypes.LPCWSTR, dword, dword, dword, dword, dword, dword, security_pointer],
            handle,
        ),
        "CreateToolhelp32Snapshot": ([dword, dword], handle),
        "DisconnectNamedPipe": ([handle], boolean),
        "FlushFileBuffers": ([handle], boolean),
        "GetCurrentProcess": ([], handle),
        "GetExitCodeProcess": ([handle, ctypes.POINTER(dword)], boolean),
        "GetLastError": ([], dword),
        "GetOverlappedResult": (
            [handle, overlapped_pointer, ctypes.POINTER(dword), boolean],
            boolean,
        ),
        "LocalFree": ([handle], handle),
        "OpenProcess": ([dword, boolean, dword], handle),
        "OpenThread": ([dword, boolean, dword], handle),
        "ReadFile": (
            [handle, wintypes.LPVOID, dword, ctypes.POINTER(dword), overlapped_pointer],
            boolean,
        ),
        "ReleaseMutex": ([handle], boolean),
        "ResetEvent": ([handle], boolean),
        "ResumeThread": ([handle], dword),
        "SetEvent": ([handle], boolean),
        "SetInformationJobObject": (
            [
                handle,
                dword,
                ctypes.POINTER(job_info) if job_info else wintypes.LPVOID,
                dword,
            ],
            boolean,
        ),
        "TerminateJobObject": ([handle, wintypes.UINT], boolean),
        "Thread32First": (
            [handle, ctypes.POINTER(thread_entry) if thread_entry else wintypes.LPVOID],
            boolean,
        ),
        "Thread32Next": (
            [handle, ctypes.POINTER(thread_entry) if thread_entry else wintypes.LPVOID],
            boolean,
        ),
        "GetFinalPathNameByHandleW": ([handle, wintypes.LPWSTR, dword, dword], dword),
        "GetFullPathNameW": ([wintypes.LPCWSTR, dword, wintypes.LPWSTR, ctypes.POINTER(wintypes.LPWSTR)], dword),
        "SetHandleInformation": ([handle, dword, dword], boolean),
        "TerminateProcess": ([handle, wintypes.UINT], boolean),
        "WaitForMultipleObjects": ([dword, ctypes.POINTER(handle), boolean, dword], dword),
        "WaitForSingleObject": ([handle, dword], dword),
        "WaitNamedPipeW": ([wintypes.LPCWSTR, dword], boolean),
        "WriteFile": (
            [handle, wintypes.LPCVOID, dword, ctypes.POINTER(dword), overlapped_pointer],
            boolean,
        ),
    }
    for name, (argtypes, restype) in signatures.items():
        _set_signature(kernel32, name, argtypes, restype)
    if startup_info is not None and process_information is not None:
        configure_create_process(
            kernel32,
            startup_info=startup_info,
            process_information=process_information,
            security_attributes=security_attributes,
        )
    return kernel32


def configure_create_process(
    kernel32: Any,
    *,
    startup_info: Any,
    process_information: Any,
    security_attributes: Any = SECURITY_ATTRIBUTES,
) -> Any:
    """Apply the typed CreateProcessW signature on kernel32."""
    security_pointer = ctypes.POINTER(security_attributes)
    _set_signature(
        kernel32,
        "CreateProcessW",
        [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            security_pointer,
            security_pointer,
            wintypes.BOOL,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.LPCWSTR,
            ctypes.POINTER(startup_info),
            ctypes.POINTER(process_information),
        ],
        wintypes.BOOL,
    )
    return kernel32


def configure_advapi32(
    advapi32: Any,
    *,
    sid_and_attributes: Any = SID_AND_ATTRIBUTES,
    token_mandatory_label: Any = TOKEN_MANDATORY_LABEL,
    startup_info: Any = None,
    process_information: Any = None,
    security_attributes: Any = SECURITY_ATTRIBUTES,
) -> Any:
    """Apply typed signatures to the advapi32 functions Caelus calls."""
    handle = wintypes.HANDLE
    dword = wintypes.DWORD
    boolean = wintypes.BOOL
    sid_pointer = ctypes.POINTER(sid_and_attributes)
    signatures = {
        "ConvertSidToStringSidW": (
            [wintypes.LPVOID, ctypes.POINTER(wintypes.LPWSTR)],
            boolean,
        ),
        "ConvertStringSecurityDescriptorToSecurityDescriptorW": ([wintypes.LPCWSTR, dword, ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(dword)], boolean),
        "CreateRestrictedToken": (
            [
                handle,
                dword,
                dword,
                sid_pointer,
                dword,
                sid_pointer,
                dword,
                sid_pointer,
                ctypes.POINTER(handle),
            ],
            boolean,
        ),
        "GetTokenInformation": (
            [handle, dword, wintypes.LPVOID, dword, ctypes.POINTER(dword)],
            boolean,
        ),
        "OpenProcessToken": ([handle, dword, ctypes.POINTER(handle)], boolean),
        "SetTokenInformation": (
            [handle, dword, ctypes.POINTER(token_mandatory_label), dword],
            boolean,
        ),
    }
    for name, (argtypes, restype) in signatures.items():
        _set_signature(advapi32, name, argtypes, restype)
    if startup_info is not None and process_information is not None:
        security_pointer = ctypes.POINTER(security_attributes)
        _set_signature(advapi32, "CreateProcessAsUserW",
            [
                handle,
                wintypes.LPCWSTR,
                wintypes.LPWSTR,
                security_pointer,
                security_pointer,
                boolean,
                dword,
                wintypes.LPVOID,
                wintypes.LPCWSTR,
                ctypes.POINTER(startup_info),
                ctypes.POINTER(process_information),
            ],
            boolean,
        )
    return advapi32


def configure_crypt32(crypt32: Any, data_blob: Any) -> Any:
    """Apply typed signatures to the DPAPI functions Caelus calls."""
    blob_pointer = ctypes.POINTER(data_blob)
    prompt_pointer = ctypes.POINTER(CRYPTPROTECT_PROMPTSTRUCT)
    _set_signature(crypt32, "CryptProtectData",
        [
            blob_pointer,
            wintypes.LPCWSTR,
            blob_pointer,
            wintypes.LPVOID,
            prompt_pointer,
            wintypes.DWORD,
            blob_pointer,
        ],
        wintypes.BOOL,
    )
    _set_signature(crypt32, "CryptUnprotectData",
        [
            blob_pointer,
            ctypes.POINTER(wintypes.LPWSTR),
            blob_pointer,
            wintypes.LPVOID,
            prompt_pointer,
            wintypes.DWORD,
            blob_pointer,
        ],
        wintypes.BOOL,
    )
    return crypt32


def configure_user32(user32: Any, *, point: Any = None) -> Any:
    """Apply typed signatures to the user32 functions Caelus calls."""
    _set_signature(user32, "SetProcessDpiAwarenessContext",
        [wintypes.HANDLE],
        wintypes.BOOL,
    )
    if point is not None:
        _set_signature(user32, "GetCursorPos", [ctypes.POINTER(point)], wintypes.BOOL)
    _set_signature(user32, "EnumWindows", [wintypes.LPVOID, wintypes.LPARAM], wintypes.BOOL)
    _set_signature(user32, "IsWindowVisible", [wintypes.HANDLE], wintypes.BOOL)
    _set_signature(user32, "GetWindowTextLengthW", [wintypes.HANDLE], ctypes.c_int)
    _set_signature(user32, "GetWindowTextW", [wintypes.HANDLE, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int)
    _set_signature(user32, "ShowWindow", [wintypes.HANDLE, ctypes.c_int], wintypes.BOOL)
    _set_signature(user32, "SetForegroundWindow", [wintypes.HANDLE], wintypes.BOOL)
    return user32


def configure_version(version: Any) -> Any:
    """Apply typed signatures to the version functions Caelus calls."""
    _set_signature(version, "GetFileVersionInfoSizeW", [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
    _set_signature(version, "GetFileVersionInfoW", [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID], wintypes.BOOL)
    _set_signature(version, "VerQueryValueW", [wintypes.LPVOID, wintypes.LPCWSTR, ctypes.POINTER(wintypes.LPVOID), ctypes.POINTER(wintypes.UINT)], wintypes.BOOL)
    return version


def configure_shcore(shcore: Any) -> Any:
    """Apply typed signatures to the shcore functions Caelus calls."""
    _set_signature(shcore, "SetProcessDpiAwareness", [ctypes.c_int], ctypes.c_long)
    return shcore
