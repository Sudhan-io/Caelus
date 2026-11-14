# S.H.A.M.U. — Milestone 0: Implementation Changes Specification

**Document ID:** `02_IMPLEMENTATION_CHANGES`  
**Classification:** Engineering Change Record & Security Hardening  
**Author:** Chief Engineering Coordinator  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`  
**Delivery Date:** 2026-11-14  

---

## 1. Summary of Changes

Milestone 0 executed four surgical, safety-focused enhancements strictly limited to test harness hardening, process protection, and Job Object verification:

| File Modified | Modification Scope | Safety Objective |
| :--- | :--- | :--- |
| `src/shamu/security/firewall.py` | Production Kernel Security | Add `explorer.exe` to `CRITICAL_SYSTEM_PROCESSES`; protect parent terminal process (`os.getppid()`). |
| `tests/test_firewall.py` | Test Fixture Hardening | Add parent terminal protection test; replace raw sleep with timeout-bounded child process cleanup. |
| `tests/test_security_firewall.py` | Test Suite Hardening | Add parent PID protection check; parameterize `explorer.exe` in mocked process protection test; harden disposable child process fixture. |
| `tests/test_process_guard.py` | Kernel Verification | Add unit test querying Windows `kernel32` to assert `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, `JOB_OBJECT_LIMIT_JOB_MEMORY`, and exact 2,147,483,648-byte limit. |

---

## 2. Detailed Code Modifications

### 2.1 Hardening Process Protection (`src/shamu/security/firewall.py`)

#### Addition to `CRITICAL_SYSTEM_PROCESSES`:
Added `"explorer.exe"` and `"explorer"` under `# Shell & Security Isolation`:
```python
CRITICAL_SYSTEM_PROCESSES: Set[str] = {
    ...
    # Shell & Security Isolation
    "sihost.exe",
    "lsaiso.exe",
    "securityhealthservice.exe",
    "explorer.exe",
    "explorer",
    # Memory Compression
    "memory compression",
}
```

#### Parent Terminal Protection in `validate_process_target` & `ToolExecutor`:
Updated both validation checkpoints to reject `os.getppid()`:
```python
# In validate_process_target() and ToolExecutor.execute()
if pid <= 4 or pid == os.getpid() or (hasattr(os, "getppid") and pid == os.getppid()):
    raise ProcessProtectionError(
        pid,
        reason="Cannot terminate core system (PID <= 4), current process, or parent terminal.",
    )
```

### 2.2 Hardening Disposable Child Process Fixture (`tests/test_firewall.py`)

Refactored `test_kill_process_protection_and_execution`:
1. Added validation that attempting to kill `os.getppid()` raises `ProcessProtectionError`.
2. Replaced unguarded 30-second child process with a 10-second process redirecting stdio to `DEVNULL`.
3. Wrapped execution in `asyncio.wait_for(timeout=5.0)`.
4. Enforced explicit wait (`sub.wait(timeout=3.0)`) and guaranteed `try/finally` cleanup with `sub.kill()` and `sub.wait(timeout=2.0)`.

```python
    # Protection validation: current process and parent process must be blocked
    with pytest.raises((PermissionDeniedError, ToolExecutionError)) as exc_info:
        await firewall.execute_tool("kill_process", {"pid": os.getpid()})
    assert isinstance(exc_info.value, ProcessProtectionError)

    if hasattr(os, "getppid"):
        with pytest.raises((PermissionDeniedError, ToolExecutionError)) as exc_info:
            await firewall.execute_tool("kill_process", {"pid": os.getppid()})
        assert isinstance(exc_info.value, ProcessProtectionError)

    # 4. Successful termination of real disposable child process
    sub = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(10)"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        pid = sub.pid
        result_kill = await asyncio.wait_for(
            firewall.execute_tool("kill_process", {"pid": pid}),
            timeout=5.0,
        )
        assert "terminated successfully" in result_kill
        sub.wait(timeout=3.0)
        assert sub.poll() is not None
    finally:
        if sub.poll() is None:
            try:
                sub.kill()
                sub.wait(timeout=2.0)
            except Exception:
                pass
```

### 2.3 Parameterizing Shell Protection & Hardening (`tests/test_security_firewall.py`)

1. **Parameterizing Mocked Protection:** Added `"explorer.exe"` and `"explorer"` to `test_critical_windows_processes_blocked`. This tests via `unittest.mock.patch('psutil.Process')` that attempts to target `explorer.exe` are blocked with `ProcessProtectionError` without touching any host processes.
2. **Parent PID Protection Assertion:** In `test_system_and_self_pid_protection`, verified that `kill_process` targeting `os.getppid()` raises `ProcessProtectionError` and is classified as `PermissionTier.PROHIBITED`.
3. **Hardened Child Process:** Refactored `test_legitimate_user_process_termination` with `asyncio.wait_for`, explicit child exit timeout, and deterministic cleanup.

### 2.4 Asserting Win32 Job Object Memory Ceiling (`tests/test_process_guard.py`)

Added `test_process_guard_job_object_constants_and_memory_ceiling`:
```python
def test_process_guard_job_object_constants_and_memory_ceiling(process_guard):
    """M0 Safety: Asserts that Job Object limits are configured with KILL_ON_JOB_CLOSE and 2 GB memory ceiling."""
    import ctypes
    from ctypes import wintypes
    from shamu.security.process_guard import (
        JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
        JOB_OBJECT_LIMIT_JOB_MEMORY,
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION,
        JobObjectExtendedLimitInformation,
    )

    # Assert WinAPI constants
    assert JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0x2000
    assert JOB_OBJECT_LIMIT_JOB_MEMORY == 0x200

    # 2 GB limit must equal exactly 2,147,483,648 bytes
    expected_limit_bytes = 2 * 1024 * 1024 * 1024
    assert expected_limit_bytes == 2147483648

    if sys.platform == "win32":
        job = process_guard._create_job_object()
        assert job is not None
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            return_len = wintypes.DWORD()
            success = kernel32.QueryInformationJobObject(
                job,
                JobObjectExtendedLimitInformation,
                ctypes.byref(info),
                ctypes.sizeof(info),
                ctypes.byref(return_len),
            )
            assert success != 0
            assert bool(info.BasicLimitInformation.LimitFlags & JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
            assert bool(info.BasicLimitInformation.LimitFlags & JOB_OBJECT_LIMIT_JOB_MEMORY)
            assert info.JobMemoryLimit == 2147483648
        finally:
            kernel32.CloseHandle(job)
```

---

## 3. Scope Boundary Adherence

In accordance with Milestone 0 directives:
- Zero Milestone 1 integration repairs were executed.
- Architecture was not redesigned.
- No new features were added.
- Memory subsystem was not modified.
- No conversation embeddings were added.
- No background services were created.
- Existing security checks were strengthened, never weakened.
