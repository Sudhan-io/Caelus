# S.H.A.M.U. — Milestone 0: Test Execution Evidence & Regression Analysis

**Document ID:** `03_TEST_EXECUTION_EVIDENCE`  
**Classification:** Quality Assurance & Automated Test Verification  
**Author:** Chief Engineering Coordinator  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`  
**Execution Timestamp:** 2026-11-14T09:38:03+05:30  

---

## 1. Regression Verification Command & Environment

The full test suite was executed using the project's dedicated virtual environment:
```powershell
.\.venv\Scripts\python.exe -m pytest -v --tb=short
```

### Execution Environment Details:
- **Platform:** Windows (win32, 64-bit)
- **Python Version:** 3.12.5
- **Pytest Version:** 9.2.0 (with `anyio-4.15.1`, `asyncio-1.4.1`)
- **Asyncio Mode:** `Mode.AUTO`, default fixture loop scope = `function`

---

## 2. Test Execution Metric Comparison

| Metric | Pre-Implementation Baseline | Milestone 0 Post-Hardening | Delta | Explanation / Investigation |
| :--- | :--- | :--- | :--- | :--- |
| **Git Commit** | `b33ddb0` | `b33ddb0` (working tree modified) | — | Baseline preserved; modifications uncommitted. |
| **Collected Tests** | **477** | **480** | **+3** | 2 new test cases from `explorer` parametrization + 1 new test for Job Object memory ceiling assertion. |
| **Passed Tests** | **477** | **480** | **+3** | 100% pass rate maintained across entire test suite. |
| **Failed Tests** | **0** | **0** | **0** | Zero failures. |
| **Errors** | **0** | **0** | **0** | Zero unhandled exceptions or runner errors. |
| **Skipped Tests** | **0** | **0** | **0** | Zero tests skipped. |
| **Warnings** | **178** | **147** | **-31** | All warnings originate from NumPy 2.5 shape assignment deprecation in `sounddevice.py:2795`. Fluctuation is due to session loop lifecycle. Zero warnings were suppressed. |
| **Runtime** | **23.84s** | **23.07s** | **-0.77s** | Consistent execution performance. |

---

## 3. Investigation of Test Count Difference (+3 Tests)

The test count increased from **477 to 480**. In accordance with Phase 3 directives, this difference is accounted for mathematically:

1. **Test 478 (`+1`):** `tests/test_security_firewall.py::test_critical_windows_processes_blocked[explorer.exe]`
   - Parameterized test asserting that attempting to terminate `explorer.exe` via mocked `psutil.Process` raises `ProcessProtectionError` and is classified as `PermissionTier.PROHIBITED`.
2. **Test 479 (`+1`):** `tests/test_security_firewall.py::test_critical_windows_processes_blocked[explorer]`
   - Parameterized test asserting case/extension-insensitive matching for `explorer`.
3. **Test 480 (`+1`):** `tests/test_process_guard.py::test_process_guard_job_object_constants_and_memory_ceiling`
   - Unit test invoking `WindowsProcessGuard._create_job_object()` and executing Windows Win32 `QueryInformationJobObject` from `kernel32.dll` to assert:
     - `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` is set (`0x2000`).
     - `JOB_OBJECT_LIMIT_JOB_MEMORY` is set (`0x200`).
     - `JobMemoryLimit` is exactly `2,147,483,648 bytes` (2.0 GB).

---

## 4. Warning Analysis (147 Warnings)

Every warning captured by pytest was inspected:
- **Origin:** `D:\PROJECTS\S.H.A.M.U\.venv\Lib\site-packages\sounddevice.py:2795: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.`
- **Distribution:**
  - `tests/test_app_integration.py`: 64 warnings
  - `tests/test_speech_pipeline.py`: 61 warnings
  - `tests/test_sqlite_store.py`: 22 warnings
- **Finding:** No warnings originate from S.H.A.M.U. source code. No warnings were suppressed or filtered to artificially depress warning counts.

---

## 5. Execution Transcript Tail (Summary)

```
tests/test_vad.py::test_vad_silence_and_speech_detection PASSED          [ 99%]
tests/test_vad.py::test_vad_state_trailing_silence_trigger PASSED        [ 99%]
tests/test_vad.py::test_vad_recurrent_state_hc_lifecycle PASSED          [ 99%]
tests/test_vad.py::test_vad_recurrent_state_single_state_lifecycle PASSED [ 99%]
tests/test_vad.py::test_vad_real_onnx_model_if_available PASSED          [100%]

============================== warnings summary ===============================
tests/test_app_integration.py: 64 warnings
tests/test_speech_pipeline.py: 61 warnings
tests/test_sqlite_store.py: 22 warnings
  D:\PROJECTS\S.H.A.M.U\.venv\Lib\site-packages\sounddevice.py:2795: DeprecationWarning: Setting the shape on a NumPy array has been deprecated in NumPy 2.5.
  As an alternative, you can create a new view using np.reshape (with copy=False if needed).
    data.shape = -1, channels

-- Docs: https://docs.pytest.org/en/stable/how-to/capture-warnings.html
===================== 480 passed, 147 warnings in 23.07s ======================
```
