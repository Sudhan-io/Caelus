# S.H.A.M.U. — Milestone 0: Pre-Implementation Inspection & Baseline Audit

**Document ID:** `01_BASELINE_AND_INSPECTION`  
**Classification:** Quality Assurance & Test Harness Safety Audit  
**Author:** Chief Engineering Coordinator  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`  
**Execution Timestamp:** 2026-11-14T09:30:00+05:30  

---

## 1. Pre-Implementation Environment Verification

Prior to modifying any source code or test fixtures, the engineering environment was verified against the canonical Swarm F.2 specification:

### 1.1 Git Working Tree & Branch Integrity
- **Branch:** `remediation/swarm-c`
- **Head Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`
- **Working Tree State:** Clean. No modified tracked files existed prior to Milestone 0 execution.
- **Untracked Directories:** Only previous audit and blueprint artifacts existed under `docs/research/` and `SWARM_*_REPORTS/`.

### 1.2 Python Runtime & Test Harness
- **Python Version:** 3.12.5 (64-bit Windows)
- **Pytest Version:** 9.2.0 (with `pytest-asyncio` 1.4.1 and `anyio` 4.15.1)
- **Virtual Environment Path:** `D:\PROJECTS\S.H.A.M.U\.venv`

---

## 2. Process Termination & Safety Inspection

A comprehensive static analysis of all test files and source modules was conducted to identify any operations capable of terminating critical host processes, the current Python test runner, or parent terminal processes:

### 2.1 Host Process Protection Audit (`src/shamu/security/firewall.py`)
- **Core System Process Checks:**
  `validate_process_target` and `ToolExecutor.execute` enforced hard rejections for:
  - `pid <= 4` (System Idle and System Kernel PID).
  - `pid == os.getpid()` (Current Python process).
- **Windows Critical System Binaries:**
  `CRITICAL_SYSTEM_PROCESSES` blocked:
  `smss.exe`, `csrss.exe`, `wininit.exe`, `services.exe`, `lsass.exe`, `winlogon.exe`, `dwm.exe`, `svchost.exe`, `fontdrvhost.exe`, `sihost.exe`, `lsaiso.exe`, `securityhealthservice.exe`.
- **Identified Safety Gaps:**
  1. **Omission of Desktop Shell (`explorer.exe`):** While `sihost.exe` and `dwm.exe` were protected, `explorer.exe` (the Windows desktop shell host) was omitted from `CRITICAL_SYSTEM_PROCESSES`. Terminating `explorer.exe` on a developer workstation crashes the taskbar and desktop shell.
  2. **Omission of Parent Terminal Protection (`os.getppid()`):** If a test or tool target matched `os.getppid()`, the test runner or parent PowerShell console could be terminated.

### 2.2 Test Fixture Process Lifecycle Inspection
- In `tests/test_firewall.py:205` and `tests/test_security_firewall.py:225`, tests executed real child process termination using:
  ```python
  sub = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
  ```
  - Both tests relied on a 30-second sleep and raw `sub.kill()` without explicit timeouts (`sub.wait(timeout=...)`), risking leaked zombie processes or test runner hangs if an assertion failed prior to termination.
  - No mocks were used to test `explorer.exe` rejection.

---

## 3. Win32 Job Object Configuration & Memory Limit Inspection

`src/shamu/security/process_guard.py` lines 398–424 were inspected to verify Windows Job Object sandboxing:

### 3.1 WinAPI Constants & Limit Flags
```python
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000  # Enforces child tree termination on handle close
JOB_OBJECT_LIMIT_JOB_MEMORY        = 0x00000200  # Enforces aggregate job memory ceiling
```

### 3.2 Configured Memory Ceiling
```python
info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY
info.JobMemoryLimit = 2 * 1024 * 1024 * 1024  # 2 GB limit (2,147,483,648 bytes)
```
- **Verified Value:** Exactly $2 \times 1024 \times 1024 \times 1024 = 2,147,483,648 \text{ bytes}$.
- **Gap:** Prior to Milestone 0, no test in the test suite asserted or queried `JobMemoryLimit` or the `LimitFlags` from the operating system kernel.

---

## 4. Pre-Implementation Test Baseline Execution

The test suite was executed against the clean baseline commit `b33ddb0`:
```powershell
.\.venv\Scripts\python.exe -m pytest -v --tb=short
```

### Baseline Execution Results:
- **Collected Test Items:** 477
- **Passed:** 477
- **Failed:** 0
- **Errors:** 0
- **Skipped:** 0
- **Warnings:** 178 (all from NumPy 2.5 shape deprecation in `sounddevice.py:2795`)
- **Execution Duration:** 23.84 seconds

The codebase possesses 100% passing tests on its core kernel components. Milestone 0 proceeds to harden test fixtures and lock down safety boundaries.
