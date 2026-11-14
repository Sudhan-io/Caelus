# S.H.A.M.U. — Swarm B Deliverable 04: Windows Process and Subprocess Security

**Document:** `SWARM_B_REPORTS/04_PROCESS_SECURITY_VERIFICATION.md`  
**Agent:** Agent 04 — Windows Process Guard & Subprocess Security Verification  
**Commit Baseline:** `218dbca`  
**Date:** November 14, 2026  
**Status:** Complete — Empirical Verification  

---

## 1. Executive Summary

Agent 04 conducted an independent audit of process execution, subprocess sandboxing, Win32 Job Object isolation, and process termination controls.

### Key Verdicts:
1. **`FINDING-P1-02` / `SEC-VULN-09` (Host Crash / BSOD Risk in `kill_process`): VERIFIED (CONFIRMED P1 / HIGH RISK).**
   - `src/shamu/security/firewall.py:504` blocks only `pid <= 4 or pid == os.getpid()`.
   - Critical Windows system processes (`csrss.exe`, `lsass.exe`, `smss.exe`, `services.exe`, `wininit.exe`) operate with dynamically assigned PIDs greater than 4 (e.g. PID 640, PID 892).
   - If executed under elevated privileges, terminating these PIDs immediately crashes the host with a Blue Screen of Death (`CRITICAL_PROCESS_DIED`).
2. **`FINDING-P1-01` / `SEC-VULN-03` (Subprocess Sandboxing Bypass in Speech Subsystem): VERIFIED (CONFIRMED P1 / HIGH RISK).**
   - `src/shamu/speech/tts.py:49` (`piper.exe`) and `tts.py:92` (`powershell.exe -ExecutionPolicy Bypass`) invoke `asyncio.create_subprocess_exec` directly.
   - Neither process is registered with `WindowsProcessGuard` or assigned to a Win32 Job Object, escaping CPU/RAM limits and job termination hierarchies.
3. **PowerShell AST & Execution Guard: VERIFIED ROBUST.**
   - In `src/shamu/security/process_guard.py:656-683` (invoked via `run_powershell`), PowerShell execution is strictly gated by an in-engine AST allowlist parsing over `stdin`.
   - Pre-execution validation in `validate_powershell_command` (`process_guard.py:605-644`) applies regex checks (`_PROHIBITED_POWERSHELL_PATTERNS`, lines 39-151) and workspace boundary enforcement.
   - Only 11 safe inspection cmdlets and 11 AST node types are permitted.
   - Dynamic call operators (`&`), variables/subexpressions (`$`), string concatenation (`+`), filesystem cmdlets, and `ForEach-Object` member invocations are rejected fail-closed.
4. **`cmd_exec` Removal: VERIFIED.**
   - `cmd_exec` is completely absent from `ToolRegistry`, `DEFAULT_ALLOWLIST`, and all source code. Invocations are rejected as unregistered tools and logged to `AuditLedger` (verified by `test_cmd_exec_rejected_by_firewall`). All 91 `test_process_guard.py` tests pass cleanly.

---

## 2. Deep Dive: `kill_process` Windows Kernel Bugcheck Vector

### 2.1 Code Vulnerability Analysis
In `src/shamu/security/firewall.py:502-530`:
```python
        if tool_name == "kill_process":
            pid = int(arguments["pid"])
            if pid <= 4 or pid == os.getpid():
                raise ProcessProtectionError(pid)

            def _kill():
                try:
                    proc = psutil.Process(pid)
                    proc.terminate()
                    try:
                        proc.wait(timeout=3.0)
                    except psutil.TimeoutExpired:
                        proc.kill()
                    return f"Process {pid} terminated successfully."
                except psutil.NoSuchProcess:
                    return f"Process {pid} not found (may have already terminated)."
                except psutil.AccessDenied as exc:
                    raise ToolExecutionError(...)
```

### 2.2 Root Cause & Windows Kernel Mechanics
- On Windows, PID 0 is the `System Idle Process` and PID 4 is `System` (kernel NTOSKRNL).
- However, the core user-mode system processes that the Windows kernel depends on run in Session 0 with PIDs assigned dynamically by the process manager:
  - `smss.exe` (Session Manager Subsystem)
  - `csrss.exe` (Client/Server Runtime Subsystem) — Marked `BreakOnTermination`
  - `wininit.exe` (Windows Initialization) — Marked `BreakOnTermination`
  - `services.exe` (Service Control Manager)
  - `lsass.exe` (Local Security Authority Subsystem)
  - `dwm.exe` (Desktop Window Manager)
- In the Windows kernel, any process flagged with `BreakOnTermination` (set via `NtSetInformationProcess(ProcessBreakOnTermination)`) causes the kernel to immediately bugcheck with `CRITICAL_PROCESS_DIED (0xEF)` if terminated.
- Because `firewall.py` only verifies `pid <= 4`, if SHAMU is run with administrator privileges (or if `SeDebugPrivilege` is enabled), passing the PID of `csrss.exe` to `kill_process` terminates the critical subsystem and instantly crashes the operating system.

### 2.3 Safe Empirical Reproduction
Tested safely in Python using `psutil` without terminating any process:
```python
import psutil, os

critical = ['csrss.exe', 'lsass.exe', 'smss.exe', 'wininit.exe', 'services.exe', 'System']
found = []
for p in psutil.process_iter(['pid', 'name']):
    try:
        name_lower = (p.info['name'] or '').lower()
        if name_lower in critical:
            found.append((p.info['pid'], p.info['name']))
    except Exception:
        pass
found.sort()
for pid, name in found:
    blocked = pid <= 4 or pid == os.getpid()
    print(f'PID={pid:6d}  name={name:20s}  blocked_by_guard={blocked}')
```
**Empirical Output on Target Host:**
```text
PID=     4  name=System                blocked_by_guard=True
PID=   828  name=smss.exe              blocked_by_guard=False
PID=  1224  name=csrss.exe             blocked_by_guard=False
PID=  1332  name=csrss.exe             blocked_by_guard=False
PID=  1340  name=wininit.exe           blocked_by_guard=False
PID=  1408  name=services.exe          blocked_by_guard=False
PID=  1436  name=lsass.exe             blocked_by_guard=False

Own PID: 7448
Guard condition: pid <= 4 OR pid == os.getpid()
```
Every single critical system process has a PID well above 4 (e.g. smss.exe at 828, csrss.exe at 1224/1332, wininit.exe at 1340, services.exe at 1408, lsass.exe at 1436). None of them are protected by `pid <= 4`. If an elevated agent calls `kill_process` targeting these PIDs, it immediately triggers BSOD (`CRITICAL_PROCESS_DIED`).

### 2.4 Required Remediation
Before attempting termination, query the target process executable name and cross-reference against a protected system process blacklist:
```python
PROTECTED_SYSTEM_BINARIES = {
    "csrss.exe", "smss.exe", "wininit.exe", "services.exe",
    "lsass.exe", "winlogon.exe", "fontdrvhost.exe", "dwm.exe"
}

def _kill():
    try:
        proc = psutil.Process(pid)
        proc_name = proc.name().lower()
        if proc_name in PROTECTED_SYSTEM_BINARIES:
            raise ProcessProtectionError(pid, f"Refusing to terminate critical system process: {proc_name}")
        ...
```

---

## 3. Subprocess Sandboxing in Speech Layer (`src/shamu/speech/tts.py`)

### 3.1 Mechanism
In `src/shamu/speech/tts.py:92-104`:
```python
process = await asyncio.create_subprocess_exec(
    "powershell.exe",
    "-NoProfile",
    "-NonInteractive",
    "-ExecutionPolicy",
    "Bypass",
    "-Command",
    ps_cmd,
    stdin=asyncio.subprocess.PIPE,
    stdout=asyncio.subprocess.DEVNULL,
    stderr=asyncio.subprocess.DEVNULL,
    env=_get_safe_subprocess_env(),
)
```
And in `tts.py:49-55` (`piper.exe`).

### 3.2 Security Implications
1. **No Job Object Assignment:** If `piper.exe` hangs or consumes excessive RAM (e.g. 4 GB on a large text payload), the OS does not constrain it. `WindowsProcessGuard` enforces a 2 GB memory ceiling and `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, but TTS subprocesses are completely unmanaged.
2. **Process Orphan Risk:** If SHAMU crashes or terminates abruptly while `powershell.exe` or `piper.exe` is running, child processes are not automatically reaped by the OS because they are not attached to a Job Object configured with `KILL_ON_JOB_CLOSE`.
3. **ExecutionPolicy Bypass:** Passing `-ExecutionPolicy Bypass` explicitly circumvents Windows PowerShell execution policies.

### 3.3 Remediation
Unify all subprocess invocations through `WindowsProcessGuard.run_command()`, or migrate SAPI5 speech synthesis to native Win32 COM (`SAPI.SpVoice`) via `comtypes` / `ctypes`, completely removing the need to spawn `powershell.exe` for voice output.

---

## 4. Verification of PowerShell AST Sandbox & Controls

The SEC-02 remediation in `src/shamu/security/process_guard.py` was independently verified:
- **Location:** In-engine AST wrapper located at `process_guard.py:656-683`, pre-execution lexical validation at lines 605-644, regex patterns at lines 39-151.
- **Parse Mode:** Commands are read from `stdin` and parsed into AST via `[System.Management.Automation.Language.Parser]::ParseInput()`.
- **AST Recursion:** `$ast.FindAll({ $true }, $true)` recursively visits every node.
- **Allowed Nodes:** Exactly 11 AST node types are permitted. Any forbidden node (`ScriptBlockExpressionAst`, `HashtableAst`, `FileRedirectionAst`, `MemberExpressionAst`, `TypeExpressionAst`, `VariableExpressionAst`) throws `AST node violation` and halts.
- **Allowed Cmdlets:** Exactly 11 safe cmdlets are permitted (`Get-Process`, `Get-Service`, `Get-Date`, `Get-Host`, `Write-Output`, `Write-Host`, `Select-Object`, `Sort-Object`, `Where-Object`, `Measure-Object`, `Out-String`).
- **`ForEach-Object` Elimination:** `ForEach-Object`, `foreach`, and `%` are completely absent from `$allowedCmds` and rejected in pre-validation, preventing process termination via `.Kill()` or member invocation.
- **Test Evidence:** All 91 unit and security regression tests in `tests/test_process_guard.py` pass without error (`91 passed in 5.83s`), validating that secondary shells, string concatenation, dynamic invocation, and traversal escapes are completely blocked.

---

## 5. Summary of Process Security Findings

| Finding ID | Title | Severity | Status | Technical Cause |
| :--- | :--- | :---: | :---: | :--- |
| `FINDING-P1-02` | Host Crash / BSOD in `kill_process` | P1 | **VERIFIED** | Only blocks `pid <= 4`; critical system processes have PIDs > 4. |
| `FINDING-P1-01` | TTS Subprocess Sandboxing Bypass | P1 | **VERIFIED** | `tts.py` spawns `powershell.exe` and `piper.exe` without Job Object limits. |
| `SEC-02` | PowerShell Arbitrary Script Execution | P0 | **RESOLVED** | AST parser allowlist + ConstrainedLanguage + Win32 Job Object fully verified. |
| `SEC-02-CMD`| `cmd_exec` Shell Bypass | P0 | **RESOLVED** | `cmd_exec` deleted from registry and allowlist; fails closed. |
