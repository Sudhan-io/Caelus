# S.H.A.M.U. — Milestone 0: Independent Review & Safety Audit

**Document ID:** `04_INDEPENDENT_REVIEW`  
**Classification:** Independent Quality Assurance & Safety Review  
**Reviewer:** Principal Systems Verification & Safety Engineer  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`  
**Review Date:** 2026-11-14  

---

## 1. Scope & Objective of Independent Review

In accordance with Phase 4 directives, an independent review of all modifications was conducted without relying on the implementation team's assertions.

The review specifically evaluated:
1. Every modified file and diff chunk.
2. Every changed process fixture and child lifecycle.
3. Whether any destructive host-level operation remains in the test harness or production code.
4. Whether cleanup mechanisms guarantee zero process leakage upon failure or timeout.
5. Whether critical process protection tests verify the intended security behavior.
6. Whether the Win32 Job Object memory limit is legitimately asserted against the operating system kernel.

---

## 2. Independent Inspection of Modified Files

### 2.1 `src/shamu/security/firewall.py`
- **Diff Inspection:**
  - Added `"explorer.exe"` and `"explorer"` to `CRITICAL_SYSTEM_PROCESSES`.
  - Added `(hasattr(os, "getppid") and pid == os.getppid())` checks in both `validate_process_target(pid)` (pre-authorization) and `ToolExecutor.execute()` (execution dispatch).
- **Safety Evaluation:**
  - **Does this weaken security?** No. It extends protection to the Windows Desktop Shell and the parent terminal session.
  - **Are bypasses possible?** The extension applies to both policy evaluation and runtime dispatch, preventing TOCTOU exploitation.
  - **Verdict:** **APPROVED.**

### 2.2 `tests/test_firewall.py`
- **Diff Inspection:**
  - Added `os.getppid()` assertion ensuring parent terminal cannot be killed.
  - Replaced unguarded child process with an isolated `subprocess.Popen` child process redirecting stdio to `DEVNULL`.
  - Added `asyncio.wait_for(..., timeout=5.0)` to prevent test suite hanging.
  - Implemented `sub.wait(timeout=3.0)` and `try/finally` block ensuring `sub.kill()` and `sub.wait(timeout=2.0)`.
- **Safety Evaluation:**
  - **Does any host process get targeted?** No. The test strictly targets the disposable child PID.
  - **Can the child process orphan?** No. The `finally` block executes unconditionally even if `assert` fails or the test times out.
  - **Verdict:** **APPROVED.**

### 2.3 `tests/test_security_firewall.py`
- **Diff Inspection:**
  - Added `os.getppid()` test verifying both exception raising and `PermissionTier.PROHIBITED` classification.
  - Added `"explorer.exe"` and `"explorer"` to `test_critical_windows_processes_blocked`.
  - Hardened `test_legitimate_user_process_termination` with `asyncio.wait_for` and deterministic timeout-bounded cleanup.
- **Safety Evaluation:**
  - **Does `test_critical_windows_processes_blocked` touch real processes?** No. It uses `unittest.mock.patch('psutil.Process')` with mock return values for `name` and `exe`. No host processes are inspected or signaled.
  - **Verdict:** **APPROVED.**

### 2.4 `tests/test_process_guard.py`
- **Diff Inspection:**
  - Added `test_process_guard_job_object_constants_and_memory_ceiling`.
  - Asserts `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0x2000`.
  - Asserts `JOB_OBJECT_LIMIT_JOB_MEMORY == 0x200`.
  - Asserts expected limit bytes equals `2147483648`.
  - Creates live Job Object and queries `kernel32.QueryInformationJobObject` to confirm the Windows kernel received and enforced the 2.0 GB limit.
  - Closes the job handle in a `finally` block to prevent Windows handle leaks.
- **Safety Evaluation:**
  - **Is the Job Object limit legitimately asserted?** Yes. Rather than checking mock properties, it issues a real Win32 WinAPI query against `kernel32.dll`.
  - **Verdict:** **APPROVED.**

---

## 3. Checklist of Milestone 0 Safety Invariants

| Invariant Checklist Item | Review Finding | Evidence / Code Location |
| :--- | :--- | :--- |
| **No Host Process Termination** | **VERIFIED** | Zero tests target real host processes (`explorer.exe`, `svchost.exe`, etc.). |
| **No Parent Terminal Termination** | **VERIFIED** | `os.getppid()` is protected in firewall and verified in tests. |
| **Deterministic Cleanup on Failure** | **VERIFIED** | All disposable child processes wrapped in `try/finally` with `sub.kill()` and `sub.wait()`. |
| **Explicit Timeouts on Async Operations** | **VERIFIED** | All process termination tests use `asyncio.wait_for(timeout=5.0)`. |
| **Job Object Memory Ceiling Verified** | **VERIFIED** | Queried via `QueryInformationJobObject` confirming `2,147,483,648 bytes`. |
| **No Scope Creep or M1 Integrations** | **VERIFIED** | Zero M1 wire repairs (`app.py`, `cli.py`, `compactor.py`) attempted. |

---

## 4. Reviewer Certification

The independent reviewer certifies that Milestone 0 has achieved all safety, containment, and test harness hardening objectives without introducing regressions, modifying out-of-scope files, or suppressing warnings.
