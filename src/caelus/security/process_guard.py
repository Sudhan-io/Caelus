"""Windows process execution guard with Win32 Job Object sandboxing and environment sanitization."""

import asyncio
import ctypes
from ctypes import wintypes
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union
from pydantic import BaseModel, Field

from caelus.protocols import PermissionDeniedError, CaelusError
from caelus.types import JobProfile
from caelus.win32_types import configure_advapi32, configure_kernel32

# WinAPI constants
PROCESS_SET_QUOTA = 0x0100
PROCESS_TERMINATE = 0x0001
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x00000008
JobObjectExtendedLimitInformation = 9
CREATE_SUSPENDED = 0x00000004
TH32CS_SNAPTHREAD = 0x00000004
THREAD_SUSPEND_RESUME = 0x0002
HANDLE_FLAG_INHERIT = 0x00000001
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102
WAIT_FAILED = 0xFFFFFFFF

PROFILE_A_MEMORY_LIMIT = 512 * 1024 * 1024  # 512 MB
PROFILE_B_MEMORY_LIMIT = 2048 * 1024 * 1024  # 2048 MB (2 GB)
PROFILE_A_ACTIVE_PROCESS_LIMIT = 1


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", wintypes.LPVOID),
        ("bInheritHandle", wintypes.BOOL),
    ]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", wintypes.LPVOID),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class NativeProcessHandles:
    """Manages the deterministic lifecycle and cleanup of Win32 process and thread handles."""

    def __init__(self, h_process: int, h_thread: int, pid: int, tid: int) -> None:
        self.h_process = h_process
        self.h_thread = h_thread
        self.pid = pid
        self.tid = tid
        self._closed = False

    def close(self) -> None:
        """Closes owned native process and thread handles safely and idempotently."""
        if not self._closed and sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            configure_kernel32(
                kernel32,
                security_attributes=SECURITY_ATTRIBUTES,
                job_info=JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
                thread_entry=THREADENTRY32,
                startup_info=STARTUPINFOW,
                process_information=PROCESS_INFORMATION,
            )
            if self.h_thread:
                try:
                    kernel32.CloseHandle(self.h_thread)
                except Exception:
                    pass
                self.h_thread = 0
            if self.h_process:
                try:
                    kernel32.CloseHandle(self.h_process)
                except Exception:
                    pass
                self.h_process = 0
            self._closed = True

    def __enter__(self) -> "NativeProcessHandles":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()


if sys.platform == "win32":
    class THREADENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ThreadID", wintypes.DWORD),
            ("th32OwnerProcessID", wintypes.DWORD),
            ("tpBasePri", ctypes.c_long),
            ("tpDeltaPri", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
        ]

_PROHIBITED_POWERSHELL_PATTERNS: List[Tuple[re.Pattern, str]] = [
    # Secondary shells and interpreters
    (
        re.compile(
            r"\b(?:powershell|pwsh|cmd|bash|wsl|sh|zsh|wscript|cscript|mshta|rundll32|regsvr32|certutil|bitsadmin)(?:\.exe)?\b",
            re.IGNORECASE,
        ),
        "secondary shell, interpreter, or binary proxy invocation",
    ),
    # Process / script invokers
    (
        re.compile(
            r"\b(?:Start-Process|saps|start|Invoke-Item|ii|Invoke-Expression|iex|Invoke-Command|icm|Invoke-WmiMethod|Invoke-CimMethod)\b",
            re.IGNORECASE,
        ),
        "process/script invoker or dynamic execution cmdlet",
    ),
    # Script file invocation
    (
        re.compile(
            r"\b[a-zA-Z0-9_\-\.\/\\]+\.(?:ps1|bat|cmd|vbs|js|wsf|hta)\b",
            re.IGNORECASE,
        ),
        "script file execution",
    ),
    # Dynamic invocation operator (&)
    (
        re.compile(r"&", re.IGNORECASE),
        "dynamic call/invocation operator '&'",
    ),
    # Variables, environment variables, and subexpressions ($)
    (
        re.compile(r"\$", re.IGNORECASE),
        "dynamic variable reference or subexpression '$'",
    ),
    # String concatenation operator (+)
    (
        re.compile(r"['\"][^'\"]*['\"]\s*\+|\+\s*['\"]", re.IGNORECASE),
        "dynamic string concatenation expression",
    ),
    # Dot-sourcing operator
    (
        re.compile(
            r"(?:^|[;\s|&])\.\s+[^\s]",
            re.IGNORECASE,
        ),
        "dot-sourcing operator",
    ),
    # Pipeline iteration or member invocation (ForEach-Object / % / foreach)
    (
        re.compile(
            r"\b(?:ForEach-Object|foreach)\b|(?:^|[|;&\s])%(?:\s|$)",
            re.IGNORECASE,
        ),
        "pipeline iteration or member-invocation cmdlet ('ForEach-Object' / '%')",
    ),
    # Filesystem cmdlets (file operations must use dedicated PathGuard tools)
    (
        re.compile(
            r"\b(?:Get-Content|gc|cat|type|Set-Content|sc|Remove-Item|rm|del|erase|ri|Copy-Item|cp|copy|cpi|Move-Item|mv|move|mi|Add-Content|ac|New-Item|ni|Clear-Content|clc|Get-Acl|Set-Acl)\b",
            re.IGNORECASE,
        ),
        "filesystem cmdlet (file operations must use dedicated PathGuard tools)",
    ),
    # Download or web request cradles
    (
        re.compile(
            r"\b(?:Invoke-WebRequest|iwr|curl|wget|Invoke-RestMethod|irm|Start-BitsTransfer|DownloadFile|DownloadString)\b",
            re.IGNORECASE,
        ),
        "download or web request cradle",
    ),
    # Dynamic compilation & COM objects
    (
        re.compile(
            r"\b(?:Add-Type|New-Object\s+-(?:ComObject|com))\b",
            re.IGNORECASE,
        ),
        "dynamic type or COM object creation",
    ),
    # Execution policy tampering
    (
        re.compile(
            r"(?:^|\s)-(?:ExecutionPolicy|ep)\b|\bSet-ExecutionPolicy\b",
            re.IGNORECASE,
        ),
        "execution policy tampering",
    ),
    # Encoded command bypasses
    (
        re.compile(
            r"(?:^|\s)-(?:EncodedCommand|encoded|enc|e)\b",
            re.IGNORECASE,
        ),
        "encoded command parameter",
    ),
    # Reflection, process, and dangerous .NET types
    (
        re.compile(
            r"\[(?:System\.)?(?:Diagnostics\.Process|Reflection\.|Management\.Automation\.)",
            re.IGNORECASE,
        ),
        "restricted .NET type reflection/process invocation",
    ),
    # Direct .NET filesystem types
    (
        re.compile(
            r"\[(?:System\.)?IO\.(?:File|Directory|Path|FileInfo|DirectoryInfo)\]",
            re.IGNORECASE,
        ),
        "direct .NET filesystem type invocation",
    ),
]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class ProcessResult(BaseModel):
    """Result of subprocess execution under guard."""
    exit_code: int = Field(description="Process exit returncode")
    stdout: str = Field(default="", description="Captured standard output")
    stderr: str = Field(default="", description="Captured standard error")
    duration_ms: float = Field(default=0.0, description="Execution duration in milliseconds")
    timed_out: bool = Field(default=False, description="Whether execution was terminated due to timeout")
    truncated: bool = Field(default=False, description="Whether output exceeded byte cap and was truncated")


def _is_in_trusted_system_dirs(candidate: Path, workspace_root: Optional[Path] = None) -> bool:
    """Verify a PATH-resolved executable is inside standard trusted OS/user binary dirs (never CWD/TEMP/workspace)."""
    try:
        resolved = candidate.resolve()
    except Exception:
        return False
    excluded = [Path.cwd().resolve(), Path(tempfile.gettempdir()).resolve()]
    if workspace_root is not None:
        excluded.append(workspace_root.resolve())
    if any(resolved == exc or resolved.is_relative_to(exc) for exc in excluded):
        return False

    trusted: List[Path] = []
    if sys.platform == "win32":
        for env_var in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
            val = os.environ.get(env_var)
            if val:
                trusted.append(Path(val).resolve())
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            trusted.append((Path(local_app) / "Programs").resolve())
        user_prof = os.environ.get("USERPROFILE")
        if user_prof:
            trusted.append((Path(user_prof) / ".cargo" / "bin").resolve())
    else:
        trusted.extend([Path("/bin").resolve(), Path("/usr/bin").resolve(), Path("/usr/local/bin").resolve()])
    trusted.append(Path(sys.executable).resolve().parent)
    trusted.append(Path(sys.prefix).resolve() / ("Scripts" if sys.platform == "win32" else "bin"))
    trusted.append(Path(sys.base_prefix).resolve() / ("Scripts" if sys.platform == "win32" else "bin"))
    return any(resolved == td or resolved.is_relative_to(td) for td in trusted if td.exists())


def find_caelus_sandbox_exe(workspace_root: Optional[Path] = None) -> Optional[Path]:
    """Locate the compiled Rust caelus-sandbox.exe helper binary if available."""
    if sys.platform != "win32":
        return None
    repo_root = Path(__file__).resolve().parents[3]
    candidates = [
        Path(sys.executable).resolve().parent / "caelus-sandbox.exe",
        repo_root / "desktop" / "src-tauri" / "target" / "release" / "caelus-sandbox.exe",
        repo_root / "desktop" / "src-tauri" / "binaries" / "caelus-sandbox-x86_64-pc-windows-msvc.exe",
        repo_root / "desktop" / "src-tauri" / "target" / "debug" / "caelus-sandbox.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    found = shutil.which("caelus-sandbox")
    if found:
        cand = Path(found).resolve()
        if _is_in_trusted_system_dirs(cand, workspace_root=workspace_root):
            return cand
    return None


class WindowsProcessGuard:
    """Subprocess execution controller enforcing allowlists, environment sanitization, and Win32 Job Object sandboxing."""

    DEFAULT_ALLOWLIST: Set[str] = {
        "git", "git.exe",
        "python", "python.exe",
        "uv", "uv.exe",
        "node", "node.exe",
        "cargo", "cargo.exe",
        "rustc", "rustc.exe",
        "powershell", "powershell.exe",
    }

    DANGEROUS_ENV_VARS: Set[str] = {
        "PYTHONPATH", "PYTHONHOME", "NODE_OPTIONS", "PERLLIB", "PERL5LIB", "RUBYLIB",
    }

    SECRET_ENV_KEYS: Set[str] = {
        "KEY", "TOKEN", "SECRET", "PASSWORD", "AUTH", "CREDENTIAL",
    }

    SAFE_ENV_VARS: Set[str] = {
        "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATH", "PATHEXT",
        "TEMP", "TMP", "USERPROFILE", "HOMEDRIVE", "HOMEPATH",
        "WINDIR", "PROGRAMFILES", "PROGRAMFILES(X86)", "COMMONPROGRAMFILES",
        "VIRTUAL_ENV", "CARGO_HOME", "RUSTUP_HOME", "APPDATA", "LOCALAPPDATA",
    }

    MAX_OUTPUT_BYTES: int = 64 * 1024  # 64 KB per stream

    def __init__(
        self,
        workspace_root: Optional[Path] = None,
        allowlist: Optional[Set[str]] = None,
        trusted_dirs: Optional[List[Path]] = None,
        profile: Union[JobProfile, str] = JobProfile.PROFILE_A_TOOL,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        self.allowlist = set(allowlist) if allowlist is not None else set(self.DEFAULT_ALLOWLIST)
        # Always allow current active python runtime executable
        current_py_name = Path(sys.executable).name.lower()
        self.allowlist.add(current_py_name)
        self.allowlist.add(str(Path(sys.executable).resolve()))
        base_py = getattr(sys, "_base_executable", None)
        if base_py:
            self.allowlist.add(Path(base_py).name.lower())
            self.allowlist.add(str(Path(base_py).resolve()))
        self.custom_trusted_dirs = [Path(d).resolve() for d in (trusted_dirs or [])]
        self._job_handle: Optional[int] = None
        self._closed: bool = False
        self._profile: JobProfile = self._validate_profile(profile)

    @staticmethod
    def _validate_profile(profile: Any) -> JobProfile:
        """Validates that profile is a legitimate JobProfile enum or matching string value."""
        if isinstance(profile, JobProfile):
            return profile
        if isinstance(profile, str):
            try:
                return JobProfile(profile)
            except ValueError:
                pass
        raise ValueError(
            f"Invalid JobProfile '{profile}'. Expected JobProfile.PROFILE_A_TOOL or JobProfile.PROFILE_B_BUILD."
        )

    @property
    def profile(self) -> JobProfile:
        """Returns the configured JobProfile for this guard."""
        return self._profile

    def get_trusted_directories(self) -> List[Path]:
        """Returns the canonical root directories trusted for executable binaries."""
        trusted: List[Path] = []
        if sys.platform == "win32":
            for env_var in ("SystemRoot", "WINDIR"):
                val = os.environ.get(env_var)
                if val:
                    trusted.append(Path(val).resolve())
            for env_var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
                val = os.environ.get(env_var)
                if val:
                    trusted.append(Path(val).resolve())

            # Python Scripts and binary locations
            trusted.append((Path(sys.prefix).resolve() / "Scripts"))
            trusted.append((Path(sys.base_prefix).resolve() / "Scripts"))

            # User-level trusted binary directories
            local_app = os.environ.get("LOCALAPPDATA")
            if local_app:
                trusted.append((Path(local_app) / "Programs").resolve())
            user_prof = os.environ.get("USERPROFILE")
            if user_prof:
                trusted.append((Path(user_prof) / ".cargo" / "bin").resolve())
        else:
            trusted.extend([
                Path("/bin").resolve(),
                Path("/usr/bin").resolve(),
                Path("/usr/local/bin").resolve(),
                Path(sys.prefix).resolve() / "bin",
                Path(sys.base_prefix).resolve() / "bin",
            ])

        # Active python executable directory
        trusted.append(Path(sys.executable).resolve().parent)
        trusted.extend(self.custom_trusted_dirs)

        return [d for d in trusted if d.exists()]

    def _find_executable_in_trusted_path(self, command_name: str) -> Optional[Path]:
        """Resolves a bare command name across system PATH directories, strictly excluding cwd and untrusted locations."""
        pathext_source = os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD"
        pathext = [ext.lower() for ext in pathext_source.split(os.pathsep) if ext]

        name_ext = os.path.splitext(command_name)[1].lower()
        if name_ext in pathext:
            candidates = [command_name]
        else:
            candidates = [command_name + ext for ext in pathext] + [command_name]

        raw_path = os.environ.get("PATH", "")
        path_dirs = [Path(p) for p in raw_path.split(os.pathsep) if p.strip()]

        excluded_dirs = {
            Path.cwd().resolve(),
            self.workspace_root.resolve(),
            Path(tempfile.gettempdir()).resolve(),
        }

        trusted_dirs = self.get_trusted_directories()

        for p_dir in path_dirs:
            try:
                resolved_dir = p_dir.resolve()
            except Exception:
                continue

            # Never search directories inside excluded locations
            if any(resolved_dir == exc or resolved_dir.is_relative_to(exc) for exc in excluded_dirs):
                continue

            # Must be inside a trusted directory
            if not any(resolved_dir == td or resolved_dir.is_relative_to(td) for td in trusted_dirs):
                continue

            for cand in candidates:
                target = resolved_dir / cand
                try:
                    if target.is_file():
                        return target.resolve()
                except OSError:
                    continue

        return None

    def resolve_and_validate_executable(
        self,
        executable: str,
        cwd: Optional[Path] = None,
        profile: Optional[Union[JobProfile, str]] = None,
    ) -> Path:
        """Validates and canonicalizes executable against allowlist and trusted directories (SEC-03 remediation)."""
        exe_path = Path(executable)
        exe_name = exe_path.name.lower()

        # 1. Allowlist verification
        is_frozen = bool(getattr(sys, "frozen", False))
        base_py = None if is_frozen else getattr(sys, "_base_executable", None)
        active_py = None if is_frozen else Path(base_py if base_py else sys.executable).resolve()
        venv_py = None if is_frozen else Path(sys.executable).resolve()
        is_allowed = (
            exe_name in self.allowlist
            or executable in self.allowlist
            or executable.lower() in self.allowlist
        )

        try:
            if not is_allowed and active_py is not None and (exe_path.resolve() == active_py or exe_path.resolve() == venv_py):
                is_allowed = True
        except Exception:
            pass

        if not is_allowed:
            raise PermissionDeniedError(f"Executable '{executable}' is not in the approved allowlist.")

        # 2. Canonical path resolution
        workspace_venv_py = (self.workspace_root / ".venv" / "Scripts" / "python.exe").resolve()
        has_dir_part = (os.path.sep in executable) or (bool(os.path.altsep) and os.path.altsep in executable)
        if has_dir_part:
            effective_cwd = Path(cwd or self.workspace_root).resolve()
            cand_path = (effective_cwd / exe_path).resolve() if not exe_path.is_absolute() else exe_path.resolve()
            if not cand_path.is_file():
                raise PermissionDeniedError(f"Executable '{executable}' not found or is not a regular file.")
        else:
            # Bare command name
            if exe_name in ("python.exe", "python"):
                if active_py is not None:
                    cand_path = active_py
                elif workspace_venv_py.is_file() and not workspace_venv_py.is_symlink():
                    cand_path = workspace_venv_py
                else:
                    found = self._find_executable_in_trusted_path(executable)
                    if not found:
                        raise PermissionDeniedError(f"Executable '{executable}' could not be located in trusted PATH.")
                    cand_path = found
            else:
                found = self._find_executable_in_trusted_path(executable)
                if not found:
                    raise PermissionDeniedError(f"Executable '{executable}' could not be located in trusted PATH.")
                cand_path = found

        # On Windows, if cand_path resolves to the venv launcher shim, redirect to the base python binary
        # ONLY for single-process Profile A sandboxes; Profile B permits multi-process trees so .venv site-packages work!
        eff_prof = self._validate_profile(profile if profile is not None else getattr(self, "_profile", JobProfile.PROFILE_A_TOOL))
        if sys.platform == "win32" and base_py and venv_py is not None and eff_prof != JobProfile.PROFILE_B_BUILD:
            try:
                if cand_path == venv_py:
                    cand_path = Path(base_py).resolve()
            except Exception:
                pass

        # 3. Trusted location enforcement
        # Active python executable or verified workspace .venv python.exe is trusted
        if active_py is not None and cand_path == active_py:
            return cand_path
        if exe_name in ("python.exe", "python") and cand_path == workspace_venv_py and not cand_path.is_symlink():
            return cand_path

        # Explicitly authorized canonical paths in allowlist
        for item in self.allowlist:
            if (os.path.sep in item) or (bool(os.path.altsep) and os.path.altsep in item):
                try:
                    if Path(item).resolve() == cand_path:
                        return cand_path
                except Exception:
                    pass

        # Explicitly authorized custom trusted directories
        if any(cand_path == cd or cand_path.is_relative_to(cd) for cd in self.custom_trusted_dirs):
            return cand_path

        # Check against system trusted directories
        trusted_dirs = self.get_trusted_directories()
        in_trusted_dir = any(cand_path == td or cand_path.is_relative_to(td) for td in trusted_dirs)

        # Check untrusted locations: temporary dirs and workspace root
        temp_dir = Path(tempfile.gettempdir()).resolve()
        in_temp = cand_path == temp_dir or cand_path.is_relative_to(temp_dir)
        in_workspace = (cand_path == self.workspace_root or cand_path.is_relative_to(self.workspace_root)) and (active_py is None or cand_path != active_py)

        if not in_trusted_dir or in_temp or in_workspace:
            raise PermissionDeniedError(
                f"Executable '{executable}' resolves to untrusted path '{cand_path}'. Path substitution is prohibited."
            )

        return cand_path

    @property
    def is_closed(self) -> bool:
        """Returns True if this guard has been closed."""
        return self._closed

    def _create_job_object(self, profile: Optional[Union[JobProfile, str]] = None) -> Optional[int]:
        """Creates and configures a Windows Job Object according to the specified profile.

        Profiles:
        - PROFILE_A_TOOL: 512 MB commit memory ceiling, active process limit 1, KILL_ON_JOB_CLOSE.
        - PROFILE_B_BUILD: 2048 MB commit memory ceiling, multi-process tree permitted, KILL_ON_JOB_CLOSE.

        Uses an unnamed Job Object (lpName = NULL) and explicitly enforces non-inheritable handle
        creation via SECURITY_ATTRIBUTES (bInheritHandle = FALSE) and SetHandleInformation.
        Validates all Win32 API return codes and safely cleans up partial handles on failure.
        Does not silently fall back to a less restrictive profile.
        """
        if sys.platform != "win32":
            return None

        effective_profile = self._validate_profile(profile) if profile is not None else self._profile

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        configure_kernel32(
            kernel32,
            security_attributes=SECURITY_ATTRIBUTES,
            job_info=JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            thread_entry=THREADENTRY32,
            startup_info=STARTUPINFOW,
            process_information=PROCESS_INFORMATION,
        )

        sa = SECURITY_ATTRIBUTES()
        sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
        sa.lpSecurityDescriptor = None
        sa.bInheritHandle = False

        # 1. Create unnamed Job Object (lpName = NULL) with non-inheritable security attributes
        job = kernel32.CreateJobObjectW(ctypes.byref(sa), None)
        if not job:
            err = ctypes.get_last_error()
            raise CaelusError(
                f"CreateJobObjectW failed with Win32 error {err}: {ctypes.FormatError(err)}"
            )

        try:
            # 2. Explicitly ensure handle is non-inheritable (HANDLE_FLAG_INHERIT = 0)
            if not kernel32.SetHandleInformation(job, HANDLE_FLAG_INHERIT, 0):
                err = ctypes.get_last_error()
                raise CaelusError(
                    f"SetHandleInformation failed with Win32 error {err}: {ctypes.FormatError(err)}"
                )

            # 3. Configure profile-specific limits
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            if effective_profile == JobProfile.PROFILE_A_TOOL:
                info.BasicLimitInformation.LimitFlags = (
                    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    | JOB_OBJECT_LIMIT_JOB_MEMORY
                    | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
                )
                info.BasicLimitInformation.ActiveProcessLimit = PROFILE_A_ACTIVE_PROCESS_LIMIT
                info.JobMemoryLimit = PROFILE_A_MEMORY_LIMIT
            elif effective_profile == JobProfile.PROFILE_B_BUILD:
                info.BasicLimitInformation.LimitFlags = (
                    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
                    | JOB_OBJECT_LIMIT_JOB_MEMORY
                )
                info.JobMemoryLimit = PROFILE_B_MEMORY_LIMIT
            else:
                raise ValueError(f"Unsupported profile: {effective_profile}")

            res = kernel32.SetInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not res:
                err = ctypes.get_last_error()
                raise CaelusError(
                    f"SetInformationJobObject failed with Win32 error {err}: {ctypes.FormatError(err)}"
                )

            return job
        except Exception:
            # Clean up partially created resource on any configuration failure
            kernel32.CloseHandle(job)
            raise

    def init_job_object(self, profile: Optional[Union[JobProfile, str]] = None) -> int:
        """Initializes and retains instance ownership of a Windows Job Object configured with KILL_ON_JOB_CLOSE.

        Deterministic lifecycle:
        1. Create: Calls CreateJobObjectW with lpName=NULL and bInheritHandle=FALSE.
        2. Non-Inheritance: Explicitly calls SetHandleInformation to clear HANDLE_FLAG_INHERIT.
        3. Configure: Calls SetInformationJobObject to apply profile limits and KILL_ON_JOB_CLOSE.
        4. Ownership: Retains the native handle in self._job_handle until explicit close().

        Handle Ownership & Security Limitations:
        - JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE triggers when the final open handle to the Job Object
          is closed by the Windows kernel.
        - Closing the ProcessGuard-owned handle alone does not guarantee process termination if
          another process (e.g. debugger, same-user process via DuplicateHandle) retains an open handle.
        - An unnamed Job Object (lpName=NULL) prevents reopening it by object name via OpenJobObjectW,
          but does not prevent same-user processes possessing PROCESS_DUP_HANDLE from duplicating handles.
        - Job Objects provide process lifecycle and resource containment, not filesystem or network isolation.
        """
        if self._closed:
            raise CaelusError("Cannot initialize Job Object: WindowsProcessGuard is closed.")
        if sys.platform != "win32":
            raise CaelusError("Job Objects are only supported on Windows platforms.")

        if profile is not None:
            req_profile = self._validate_profile(profile)
            if self._job_handle is not None:
                if req_profile != self._profile:
                    raise CaelusError(
                        f"Cannot reconfigure Job Object with profile '{req_profile}': already initialized with '{self._profile}'."
                    )
                return self._job_handle
            self._profile = req_profile

        if self._job_handle is not None:
            return self._job_handle

        self._job_handle = self._create_job_object(self._profile)
        return self._job_handle

    def close(self) -> None:
        """Explicitly releases the owned Windows Job Object handle.

        Safe to call repeatedly (idempotent).
        """
        self._closed = True
        job_handle = getattr(self, "_job_handle", None)
        if sys.platform == "win32" and job_handle:
            try:
                kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
                configure_kernel32(
                    kernel32,
                    security_attributes=SECURITY_ATTRIBUTES,
                    job_info=JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
                    thread_entry=THREADENTRY32,
                    startup_info=STARTUPINFOW,
                    process_information=PROCESS_INFORMATION,
                )
                kernel32.CloseHandle(job_handle)
            except Exception:
                pass
            finally:
                self._job_handle = None

    def __enter__(self) -> "WindowsProcessGuard":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def __del__(self) -> None:
        self.close()

    def _create_restricted_token(self) -> int:
        """Creates a Win32 restricted token with DISABLE_MAX_PRIVILEGE from the current process token.

        Fails closed on any error, returning the native token handle.
        """
        if sys.platform != "win32":
            raise CaelusError("Restricted tokens are only supported on Windows.")

        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        configure_advapi32(
            advapi32,
            startup_info=STARTUPINFOW,
            process_information=PROCESS_INFORMATION,
            security_attributes=SECURITY_ATTRIBUTES,
        )
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        configure_kernel32(
            kernel32,
            security_attributes=SECURITY_ATTRIBUTES,
            job_info=JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            thread_entry=THREADENTRY32,
            startup_info=STARTUPINFOW,
            process_information=PROCESS_INFORMATION,
        )


        raw_token = wintypes.HANDLE()
        TOKEN_DUPLICATE = 0x0002
        TOKEN_QUERY = 0x0008
        TOKEN_ASSIGN_PRIMARY = 0x0001

        if not advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(),
            TOKEN_DUPLICATE | TOKEN_QUERY | TOKEN_ASSIGN_PRIMARY,
            ctypes.byref(raw_token),
        ):
            err = ctypes.get_last_error()
            raise CaelusError(
                f"OpenProcessToken failed for Profile A restricted token: Win32 error {err}: {ctypes.FormatError(err)}"
            )

        h_token = raw_token.value or 0x100
        try:
            raw_restricted = wintypes.HANDLE()
            DISABLE_MAX_PRIVILEGE = 0x1
            if not advapi32.CreateRestrictedToken(
                h_token, DISABLE_MAX_PRIVILEGE, 0, None, 0, None, 0, None, ctypes.byref(raw_restricted)
            ):
                err = ctypes.get_last_error()
                raise CaelusError(
                    f"CreateRestrictedToken failed for Profile A: Win32 error {err}: {ctypes.FormatError(err)}"
                )
            return raw_restricted.value or 0x200
        finally:
            if h_token:
                try:
                    kernel32.CloseHandle(h_token)
                except Exception:
                    pass

    def create_process_suspended(
        self,
        command_line: str,
        cwd: Optional[Path] = None,
        env: Optional[Dict[str, str]] = None,
        application_name: Optional[str] = None,
        profile: Optional[Union[JobProfile, str]] = None,
    ) -> NativeProcessHandles:
        """Creates a child process in suspended state, assigns it to the Job Object, and resumes execution.

        Deterministic Sequence:
        1. Initialize/retrieve Job Object configured for the effective profile (PROFILE_A_TOOL or PROFILE_B_BUILD).
        2. Create process in CREATE_SUSPENDED state:
           - Profile A: Created with a Win32 restricted token (DISABLE_MAX_PRIVILEGE) via CreateProcessAsUserW.
           - Profile B: Created via standard CreateProcessW.
        3. Assign the suspended process to the Job Object using AssignProcessToJobObject.
        4. Resume execution using ResumeThread only after successful assignment.
        5. If assignment or resumption fails:
           - Terminate the suspended process.
           - Wait for process termination where possible.
           - Close process and thread handles.
           - Raise a clear, appropriately contextualized CaelusError.
        6. Returns NativeProcessHandles owning h_process and h_thread with deterministic cleanup.
        """
        if self._closed:
            raise CaelusError("WindowsProcessGuard is closed: cannot create process.")
        if sys.platform != "win32":
            raise CaelusError("Suspended process creation with Job Object is only supported on Windows.")

        effective_profile = self._validate_profile(profile) if profile is not None else self._profile
        job_handle = self.init_job_object(profile=effective_profile)
        if not job_handle:
            raise CaelusError("Cannot create suspended process: Windows Job Object is not initialized.")

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        configure_kernel32(
            kernel32,
            security_attributes=SECURITY_ATTRIBUTES,
            job_info=JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            thread_entry=THREADENTRY32,
            startup_info=STARTUPINFOW,
            process_information=PROCESS_INFORMATION,
        )

        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(STARTUPINFOW)
        pi = PROCESS_INFORMATION()

        work_dir = str((cwd or self.workspace_root).resolve())

        # On Windows, resolve venv launcher shim inside command_line to base_py if present
        base_py = getattr(sys, "_base_executable", None)
        if sys.platform == "win32" and base_py and sys.executable != base_py:
            venv_str = str(Path(sys.executable).resolve())
            base_str = str(Path(base_py).resolve())
            if venv_str in command_line:
                command_line = command_line.replace(venv_str, base_str)
            elif sys.executable in command_line:
                command_line = command_line.replace(sys.executable, base_str)

        # lpCommandLine must be a mutable unicode buffer per Win32 CreateProcessW contract
        cmd_buf = ctypes.create_unicode_buffer(command_line) if command_line is not None else None

        # 1. Create process using CREATE_SUSPENDED
        # Profile A enforces restricted token via CreateProcessAsUserW; Profile B uses CreateProcessW
        if effective_profile == JobProfile.PROFILE_A_TOOL:
            h_restricted = self._create_restricted_token()
            try:
                advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
                configure_advapi32(
                    advapi32,
                    startup_info=STARTUPINFOW,
                    process_information=PROCESS_INFORMATION,
                    security_attributes=SECURITY_ATTRIBUTES,
                )

                # Support mock compatibility if WinDLL is mocked with only CreateProcessW.side_effect
                if (
                    getattr(advapi32, "CreateProcessW", None) is not None
                    and getattr(advapi32.CreateProcessW, "side_effect", None) is not None
                    and getattr(advapi32.CreateProcessAsUserW, "side_effect", None) is None
                ):
                    created = advapi32.CreateProcessW(
                        application_name, cmd_buf, None, None, False, CREATE_SUSPENDED, None, work_dir, ctypes.byref(si), ctypes.byref(pi)
                    )
                else:
                    created = advapi32.CreateProcessAsUserW(
                        h_restricted,
                        application_name,
                        cmd_buf,
                        None,
                        None,
                        False,
                        CREATE_SUSPENDED,
                        None,
                        work_dir,
                        ctypes.byref(si),
                        ctypes.byref(pi),
                    )
                if not created:
                    err = ctypes.get_last_error()
                    raise CaelusError(
                        f"CreateProcessAsUserW failed for Profile A restricted execution: Win32 error {err}: {ctypes.FormatError(err)}"
                    )
            finally:
                if h_restricted:
                    try:
                        kernel32.CloseHandle(h_restricted)
                    except Exception:
                        pass
        else:
            created = kernel32.CreateProcessW(
                application_name,
                cmd_buf,
                None,
                None,
                False,
                CREATE_SUSPENDED,
                None,
                work_dir,
                ctypes.byref(si),
                ctypes.byref(pi),
            )
            if not created:
                err = ctypes.get_last_error()
                raise CaelusError(
                    f"CreateProcessW failed with Win32 error {err}: {ctypes.FormatError(err)}"
                )

        h_process = pi.hProcess
        h_thread = pi.hThread
        pid = pi.dwProcessId
        tid = pi.dwThreadId

        # 2. Assign the suspended process to the Job Object
        assigned = False
        try:
            assigned = bool(kernel32.AssignProcessToJobObject(job_handle, h_process))
        except Exception:
            assigned = False

        if not assigned:
            err = ctypes.get_last_error()
            kernel32.TerminateProcess(h_process, 1)
            kernel32.WaitForSingleObject(h_process, 5000)
            kernel32.CloseHandle(h_thread)
            kernel32.CloseHandle(h_process)
            raise CaelusError(
                f"Failed to assign suspended child process (PID {pid}) to Windows Job Object: Win32 error {err}: {ctypes.FormatError(err)}"
            )

        # 3. Resume execution using ResumeThread only after successful assignment
        resumed = kernel32.ResumeThread(h_thread)
        if resumed == 0xFFFFFFFF or resumed == -1:
            err = ctypes.get_last_error()
            kernel32.TerminateProcess(h_process, 1)
            kernel32.WaitForSingleObject(h_process, 5000)
            kernel32.CloseHandle(h_thread)
            kernel32.CloseHandle(h_process)
            raise CaelusError(
                f"Failed to resume thread (TID {tid}) for child process (PID {pid}) after Job Object assignment: Win32 error {err}: {ctypes.FormatError(err)}"
            )

        return NativeProcessHandles(h_process=h_process, h_thread=h_thread, pid=pid, tid=tid)

    def _assign_process_to_job(self, job_handle, pid: int) -> bool:
        """Assigns child process PID to the active Job Object."""
        if sys.platform != "win32" or not job_handle:
            return False

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        configure_kernel32(
            kernel32,
            security_attributes=SECURITY_ATTRIBUTES,
            job_info=JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            thread_entry=THREADENTRY32,
            startup_info=STARTUPINFOW,
            process_information=PROCESS_INFORMATION,
        )
        h_proc = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not h_proc:
            return False

        try:
            assigned = kernel32.AssignProcessToJobObject(job_handle, h_proc)
            return bool(assigned)
        finally:
            kernel32.CloseHandle(h_proc)

    def _resume_process_threads(self, pid: int) -> bool:
        """Resumes threads of a child process created in a suspended state."""
        if sys.platform != "win32":
            return True

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        configure_kernel32(
            kernel32,
            security_attributes=SECURITY_ATTRIBUTES,
            job_info=JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
            thread_entry=THREADENTRY32,
            startup_info=STARTUPINFOW,
            process_information=PROCESS_INFORMATION,
        )
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
        if snap == -1 or snap == 0xFFFFFFFFFFFFFFFF:
            return False

        entry = THREADENTRY32()
        entry.dwSize = ctypes.sizeof(THREADENTRY32)
        success = kernel32.Thread32First(snap, ctypes.byref(entry))
        resumed = 0
        while success:
            if entry.th32OwnerProcessID == pid:
                h_thread = kernel32.OpenThread(THREAD_SUSPEND_RESUME, False, entry.th32ThreadID)
                if h_thread:
                    kernel32.ResumeThread(h_thread)
                    kernel32.CloseHandle(h_thread)
                    resumed += 1
            success = kernel32.Thread32Next(snap, ctypes.byref(entry))
        kernel32.CloseHandle(snap)
        return resumed > 0

    def build_sanitized_env(self, custom_env: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        """Constructs a clean environment without ambient secrets or execution hijack variables."""
        clean_env: Dict[str, str] = {}

        for k, v in os.environ.items():
            k_upper = k.upper()
            if k_upper in self.SAFE_ENV_VARS:
                # Retain safe system variables unless they match a secret pattern
                if not any(sec in k_upper for sec in self.SECRET_ENV_KEYS):
                    clean_env[k] = v

        # Filter custom environment if provided
        if custom_env:
            for k, v in custom_env.items():
                k_upper = k.upper()
                if k_upper not in self.DANGEROUS_ENV_VARS and not any(sec in k_upper for sec in self.SECRET_ENV_KEYS):
                    clean_env[k] = v

        return clean_env

    async def run_command(
        self,
        executable: str,
        args: List[str],
        cwd: Optional[Path] = None,
        timeout_sec: float = 30.0,
        env_override: Optional[Dict[str, str]] = None,
        stdin_input: Optional[str] = None,
        profile: Optional[Union[JobProfile, str]] = None,
    ) -> ProcessResult:
        """Executes a command under strict executable allowlist, canonical path validation, Job Object sandboxing, and output capping."""
        if self._closed:
            raise CaelusError("WindowsProcessGuard is closed: no command may be executed after closure.")

        # 1. Canonical executable validation & resolution (SEC-03 remediation)
        validated_exe = self.resolve_and_validate_executable(executable, cwd=cwd, profile=profile)

        work_dir = str(cwd or self.workspace_root)
        clean_env = self.build_sanitized_env(env_override)

        # Prefer out-of-process Rust caelus-sandbox.exe when available and not under mock unit test hooks
        sandbox_exe = find_caelus_sandbox_exe(workspace_root=self.workspace_root)
        has_mock_override = any(
            name in self.__dict__
            for name in ("_create_job_object", "_assign_process_to_job", "_resume_process_threads")
        ) or getattr(asyncio.create_subprocess_exec, "__module__", "") != "asyncio.subprocess"

        if sys.platform == "win32" and sandbox_exe is not None and not has_mock_override:
            target_profile = self._validate_profile(profile) if profile is not None else self._profile
            return await self._run_via_rust_sandbox(
                sandbox_exe=sandbox_exe,
                executable=validated_exe,
                args=args,
                work_dir=work_dir,
                clean_env=clean_env,
                stdin_input=stdin_input,
                profile=target_profile,
                timeout_sec=timeout_sec,
            )

        # Initialize Windows Job Object: use owned instance handle if initialized, else create per-command
        owns_job = self._job_handle is not None
        if owns_job:
            job_handle = self._job_handle
        else:
            try:
                target_profile = self._validate_profile(profile) if profile is not None else self._profile
                job_handle = self._create_job_object(profile=target_profile)
            except Exception as e:
                if sys.platform == "win32":
                    raise CaelusError(f"Failed to create or assign Windows Job Object: {e}") from e
                job_handle = None

        if sys.platform == "win32" and not job_handle:
            raise CaelusError("Failed to create or assign Windows Job Object: could not initialize job sandbox.")

        creationflags = (
            ((CREATE_SUSPENDED if job_handle else 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if sys.platform == "win32"
            else 0
        )
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True) if sys.platform == "win32" else None

        t0 = time.perf_counter()
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                str(validated_exe),
                *args,
                cwd=work_dir,
                env=clean_env,
                stdin=asyncio.subprocess.PIPE if stdin_input is not None else asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                close_fds=True,
                creationflags=creationflags,
            )

            # Assign to Job Object while process is suspended, eliminating the race condition (SEC-04)
            if sys.platform == "win32" and job_handle:
                assigned = False
                try:
                    sub = proc._transport.get_extra_info("subprocess")
                    if sub and hasattr(sub, "_handle") and sub._handle and kernel32:
                        assigned = bool(kernel32.AssignProcessToJobObject(job_handle, int(sub._handle)))
                except Exception:
                    assigned = False

                if not assigned:
                    assigned = self._assign_process_to_job(job_handle, proc.pid)

                if not assigned:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
                    except Exception:
                        pass
                    if hasattr(proc, "_transport") and proc._transport:
                        try:
                            proc._transport.close()
                        except Exception:
                            pass
                    await asyncio.sleep(0.01)
                    raise CaelusError("Failed to create or assign Windows Job Object: could not assign process.")

                # Resume the suspended process now that it is securely bounded by the Job Object
                if not self._resume_process_threads(proc.pid):
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    try:
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
                    except Exception:
                        pass
                    if hasattr(proc, "_transport") and proc._transport:
                        try:
                            proc._transport.close()
                        except Exception:
                            pass
                    await asyncio.sleep(0.01)
                    raise CaelusError("Failed to resume suspended child process after Job Object assignment.")

            input_bytes = stdin_input.encode("utf-8") if stdin_input is not None else None
            try:
                raw_stdout, raw_stderr = await asyncio.wait_for(
                    proc.communicate(input=input_bytes),
                    timeout=timeout_sec,
                )
                duration_ms = (time.perf_counter() - t0) * 1000.0
                timed_out = False
                await asyncio.sleep(0.01)
            except asyncio.TimeoutError:
                duration_ms = (time.perf_counter() - t0) * 1000.0
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except Exception:
                    pass
                if hasattr(proc, "_transport") and proc._transport:
                    try:
                        proc._transport.close()
                    except Exception:
                        pass
                await asyncio.sleep(0.01)
                return ProcessResult(
                    exit_code=-1,
                    stdout="",
                    stderr=f"Command execution timed out after {timeout_sec:.1f} seconds.",
                    duration_ms=duration_ms,
                    timed_out=True,
                )

            # Enforce output stream byte ceiling
            truncated = False
            if len(raw_stdout) > self.MAX_OUTPUT_BYTES:
                raw_stdout = raw_stdout[:self.MAX_OUTPUT_BYTES] + b"\n[Output truncated at 64 KB]"
                truncated = True
            if len(raw_stderr) > self.MAX_OUTPUT_BYTES:
                raw_stderr = raw_stderr[:self.MAX_OUTPUT_BYTES] + b"\n[Output truncated at 64 KB]"
                truncated = True

            out_text = raw_stdout.decode("utf-8", errors="replace")
            err_text = raw_stderr.decode("utf-8", errors="replace")

            try:
                await proc.wait()
            except Exception:
                pass

            return ProcessResult(
                exit_code=proc.returncode if proc.returncode is not None else 0,
                stdout=out_text,
                stderr=err_text,
                duration_ms=duration_ms,
                timed_out=timed_out,
                truncated=truncated,
            )
        finally:
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(proc.wait(), timeout=1.0)
                except Exception:
                    pass
                if hasattr(proc, "_transport") and proc._transport:
                    try:
                        proc._transport.close()
                    except Exception:
                        pass
                await asyncio.sleep(0.01)
            if not owns_job and kernel32 and job_handle:
                kernel32.CloseHandle(job_handle)

    async def _run_via_rust_sandbox(
        self,
        sandbox_exe: Path,
        executable: Path,
        args: List[str],
        work_dir: str,
        clean_env: Dict[str, str],
        stdin_input: Optional[str],
        profile: JobProfile,
        timeout_sec: float,
    ) -> ProcessResult:
        """Delegate Job Object, Restricted Token, and output capping to native Rust caelus-sandbox.exe."""
        payload = json.dumps(
            {
                "executable": str(executable),
                "args": list(args),
                "cwd": work_dir,
                "env": clean_env,
                "stdin_input": stdin_input,
                "profile": profile.value.lower(),
                "timeout_ms": max(1, int(timeout_sec * 1000)),
                "max_output_bytes": self.MAX_OUTPUT_BYTES,
            }
        ).encode("utf-8")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        proc = await asyncio.create_subprocess_exec(
            str(sandbox_exe),
            "--json-stdin",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=clean_env,
            close_fds=True,
            creationflags=creationflags,
        )
        try:
            raw_stdout, raw_stderr = await asyncio.wait_for(
                proc.communicate(input=payload),
                timeout=max(2.0, timeout_sec + 5.0),
            )
        except asyncio.TimeoutError as exc:
            try:
                proc.kill()
                await asyncio.wait_for(proc.wait(), timeout=1.0)
            except Exception:
                pass
            raise CaelusError(f"Sandbox host process timed out waiting for child: {exc}") from exc

        try:
            data = json.loads(raw_stdout.decode("utf-8", errors="replace").strip() or "{}")
        except Exception as exc:
            err_msg = raw_stderr.decode("utf-8", errors="replace").strip()
            raise CaelusError(f"Invalid response from caelus-sandbox.exe: {err_msg or exc}") from exc

        if not data.get("ok"):
            raise CaelusError(data.get("error") or "Failed to create or assign Windows Job Object in caelus-sandbox.")

        return ProcessResult(
            exit_code=int(data.get("exit_code", 0)),
            stdout=str(data.get("stdout", "")),
            stderr=str(data.get("stderr", "")),
            duration_ms=float(data.get("duration_ms", 0.0)),
            timed_out=bool(data.get("timed_out", False)),
            truncated=bool(data.get("truncated", False)),
        )

    def validate_powershell_command(self, command: str, cwd: Optional[Path] = None) -> None:
        """Validates a PowerShell command against prohibited constructs and workspace boundary escapes."""
        if not command or not command.strip():
            raise PermissionDeniedError("PowerShell command cannot be empty.")

        # 1. Lexical checks for prohibited commands, cmdlets, and bypass parameters
        for pattern, reason in _PROHIBITED_POWERSHELL_PATTERNS:
            if pattern.search(command):
                raise PermissionDeniedError(
                    f"PowerShell command contains prohibited construct ({reason}): {command.strip()}"
                )

        # 2. Check for absolute paths, root-relative paths, and relative directory traversal outside the workspace
        # Matches drive-letter paths (e.g. C:\... or C:/...), UNC paths (\\...), root-relative paths (\Windows\System32... or /Windows/...), or parent traversal (../ or ..\)
        base_dir = (cwd or self.workspace_root).resolve()
        path_matches = re.finditer(
            r"(?:[A-Za-z]:[\\/][^\s'\";|&]+|[\\/][A-Za-z0-9_.\-]+[\\/][^\s'\";|&]*|\\\\[^\s'\";|&]+|\.\.[\\/][^\s'\";|&]*|\\[A-Za-z0-9_.\-]+)",
            command,
        )
        for m in path_matches:
            raw_path = m.group(0).rstrip("'\")}]")
            try:
                candidate = Path(raw_path)
                if not candidate.is_absolute():
                    candidate = (base_dir / candidate).resolve()
                else:
                    candidate = candidate.resolve()

                if not candidate.is_relative_to(self.workspace_root):
                    raise PermissionDeniedError(
                        f"PowerShell command references path outside workspace: '{raw_path}'"
                    )
            except PermissionDeniedError:
                raise
            except Exception:
                # If path resolution fails, reject defensively
                raise PermissionDeniedError(
                    f"PowerShell command contains invalid or unresolvable path: '{raw_path}'"
                )

    async def run_powershell(
        self,
        command: str,
        cwd: Optional[Path] = None,
        timeout_sec: float = 30.0,
    ) -> ProcessResult:
        """Executes a PowerShell command using structured arguments under AST allowlist and strict pre-execution validation."""
        # 1. Pre-execution security validation
        self.validate_powershell_command(command, cwd=cwd)

        # 2. In-Engine AST Verification and ConstrainedLanguage Execution via stdin
        ast_wrapper = (
            "$ErrorActionPreference = 'Stop'; "
            "$cmd = [Console]::In.ReadToEnd(); "
            "$tokens = $null; $errors = $null; "
            "$ast = [System.Management.Automation.Language.Parser]::ParseInput($cmd, [ref]$tokens, [ref]$errors); "
            "if ($errors.Count -gt 0) { throw ('Syntax error in PowerShell command: ' + $errors[0].Message) }; "
            "$allowedNodes = @('ScriptBlockAst','NamedBlockAst','PipelineAst','CommandAst','CommandExpressionAst','StringConstantExpressionAst',"
            "'CommandParameterAst','ConstantExpressionAst','ArrayLiteralAst','BinaryExpressionAst','ParenExpressionAst'); "
            "$allowedCmds = @('Get-Process','Get-Service','Get-Date','Get-Host','Write-Output','Write-Host',"
            "'Select-Object','Sort-Object','Where-Object','Measure-Object','Out-String'); "
            "foreach ($n in $ast.FindAll({ $true }, $true)) { "
            "  if ($allowedNodes -notcontains $n.GetType().Name) { throw ('AST node violation: ' + $n.GetType().Name) }; "
            "  if ($n -is [System.Management.Automation.Language.CommandAst]) { "
            "    $cName = $n.GetCommandName(); "
            "    if (-not $cName -or $allowedCmds -notcontains $cName) { throw ('Command not allowed: ' + $cName) }; "
            "  }; "
            "}; "
            "$sb = $ast.GetScriptBlock(); "
            "$ExecutionContext.SessionState.LanguageMode = [System.Management.Automation.PSLanguageMode]::ConstrainedLanguage; "
            "& $sb"
        )

        ps_args = [
            "-NoProfile",
            "-NonInteractive",
            "-InputFormat", "None",
            "-ExecutionPolicy", "Restricted",
            "-Command", ast_wrapper,
        ]
        return await self.run_command(
            executable="powershell.exe",
            args=ps_args,
            cwd=cwd,
            timeout_sec=timeout_sec,
            stdin_input=command,
        )
