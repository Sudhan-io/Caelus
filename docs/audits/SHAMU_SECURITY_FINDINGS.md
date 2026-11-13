# S.H.A.M.U. — Detailed Security Findings Register

> **Audit Date:** October 30, 2026  
> **Auditor:** Independent Senior Application Security Auditor & Systems Engineer  
> **Scope:** S.H.A.M.U. Repository (`D:\PROJECTS\S.H.A.M.U`) Post-Phase 3 Security Implementation  
> **Target Release:** `sudhan-io/S.H.A.M.U`  

---

## 1. Summary of Vulnerabilities by Severity

| Finding ID | Title | Severity | Confidence | Affected Component | Verification Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SEC-01** | Execution Firewall Completely Disconnected in Desktop UI (`AgentWorker`) | **HIGH** | CERTAIN | [`src/shamu/app.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/app.py#L27-L77) | Confirmed via AST & Execution Trace |
| **SEC-02** | PowerShell and CMD Execution Allow Arbitrary Unrestricted Execution | **HIGH** | CERTAIN | [`src/shamu/security/process_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/process_guard.py#L260-L277) | Confirmed via Live Windows Shell Probe |
| **SEC-03** | Executable Allowlist Bypass via Basename Check (`Path.name.lower()`) | **HIGH** | CERTAIN | [`src/shamu/security/process_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/process_guard.py) | **REMEDIATED** (Verified via TDD & Canonical Path Resolution) |
| **SEC-04** | Windows Job Object Sandbox Race Condition on Subprocess Creation | **MEDIUM** | CERTAIN | [`src/shamu/security/process_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/process_guard.py#L192-L207) | Confirmed via Win32 API Analysis |
| **SEC-05** | Illusory Double Confirmation for Tier 3 High-Impact Actions in UI | **MEDIUM** | CERTAIN | [`src/shamu/app.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/app.py#L138-L143) | Confirmed via UI Modal Integration Trace |
| **SEC-06** | Audit Ledger `verify_integrity()` Never Invoked in Production Pipeline | **MEDIUM** | CERTAIN | [`src/shamu/security/firewall.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L161-L163) | Confirmed via Code Search & Live Test |
| **SEC-07** | Non-Transactional Audit Append Occurs After Tool Execution | **MEDIUM** | CERTAIN | [`src/shamu/security/firewall.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L264-L329) | Confirmed via Control Flow Analysis |
| **SEC-08** | Windows SAPI5 Speech Synthesizer Direct PowerShell Invocation & Injection | **MEDIUM** | CERTAIN | [`src/shamu/speech/tts.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/tts.py#L46-L68) | Confirmed via Code Inspection |
| **SEC-09** | DOS Device Names `CONIN$` and `CONOUT$` Bypass `WindowsPathGuard` | **LOW** | CERTAIN | [`src/shamu/security/path_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/path_guard.py#L11-L69) | Confirmed via Live Python REPL Test |
| **SEC-10** | Checkpoint Co-Location Allows Simultaneous Log & Checkpoint Rollback | **LOW** | CERTAIN | [`src/shamu/security/audit_ledger.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/audit_ledger.py#L86-L93) | Confirmed via Storage Architecture Review |
| **SEC-11** | Plaintext Persistence of Sensitive Tool Arguments in Audit Ledger | **LOW** | CERTAIN | [`src/shamu/security/audit_ledger.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/audit_ledger.py#L250-L267) | Confirmed via Data Flow Analysis |
| **SEC-12** | Tracked Build Metadata and Missing Essential `.gitignore` Rules | **LOW** | CERTAIN | [`.gitignore`](file:///D:/PROJECTS/S.H.A.M.U/.gitignore), `src/shamu.egg-info/` | Confirmed via Git Tracking Audit |

---

## 2. Detailed Vulnerability Dossiers

### Finding SEC-01: Execution Firewall Completely Disconnected in Desktop UI (`AgentWorker`)

* **Severity:** **HIGH** (CVSS: 7.5 - High)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/app.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/app.py#L27-L77), Lines 27–77, 100–105
* **Vulnerability Description:**
  `ShamuApp` creates an instance of `ExecutionFirewall` and injects it into `AgentWorker`. However, in `AgentWorker._process_chat(user_text)`:
  1. No tool definitions (`tools=...`) are passed to `self.gateway.stream_chat(self.history)`.
  2. The chunk consumer only extracts `chunk.text_delta`, completely discarding `chunk.tool_call_delta` or tool calls.
  3. `self.firewall.execute_tool(...)` is never called anywhere in `AgentWorker` or `ShamuApp`.
* **Impact:**
  The entire Phase 3 security architecture (PathGuard, ToolRegistry, ProcessGuard, ApprovalManager, AuditLedger) is effectively dormant and unreachable in production desktop usage. If a developer later attaches tool calling without strictly channeling requests through `firewall.execute_tool`, tools will execute completely unmonitored.
* **Safe Reproduction / Verification:**
  Inspect [`src/shamu/app.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/app.py#L57-L77). Note that `self.firewall` is assigned at line 37, but is never referenced again in `AgentWorker`.
* **Remediation:**
  Implement a tool execution loop in `AgentWorker`:
  1. Pass `tools=[cap.to_tool_definition() for cap in self.firewall.registry.list_all()]` to `self.gateway.stream_chat`.
  2. Assemble incoming `chunk.tool_call_delta` into complete `ToolCall` objects.
  3. Dispatch approved calls through `await self.firewall.execute_tool(tool_name, arguments)`.
  4. Feed tool execution results back into `self.history` as `Role.TOOL` messages.

---

### Finding SEC-02: PowerShell and CMD Execution Allow Arbitrary Unrestricted Execution

* **Severity:** **HIGH** (CVSS: 8.8 - High)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/process_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/process_guard.py#L260-L277), [`src/shamu/security/firewall.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L297-L302), [`src/shamu/security/tool_registry.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/tool_registry.py#L156-L182)
* **Vulnerability Description:**
  The `powershell_exec` tool executes:
  ```python
  ps_args = [
      "-NoProfile",
      "-NonInteractive",
      "-ExecutionPolicy", "Restricted",
      "-Command", command,
  ]
  ```
  On Windows, `-ExecutionPolicy Restricted` only restricts the execution of `.ps1` script files on disk. It has **zero effect** on commands passed directly to `-Command`. Furthermore, `WindowsPathGuard` is never applied to `powershell_exec` or `cmd_exec` because `path_arg_names` is empty.
* **Evidence:**
  Tested directly in Windows PowerShell:
  ```powershell
  powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Restricted -Command "Get-Process; [System.IO.File]::ReadAllText('C:\Windows\win.ini')"
  ```
  Execution succeeded completely without restriction.
* **Impact:**
  Any tool call with `powershell_exec` can bypass all workspace confinement: read or overwrite arbitrary user files outside the workspace, download remote binaries via `Invoke-WebRequest`, read environment credentials, or edit Windows Registry entries.
* **Remediation:**
  1. Enforce PowerShell ConstrainedLanguage mode or run inside an isolated AppContainer / restricted runspace:
     `-Command "& { [System.Management.Automation.Runspaces.InitialSessionState]::CreateRestricted(...) }"`
  2. Parse commands with AST verification or restrict PowerShell commands to a declarative allowlist of commandlets.
  3. Ensure that path arguments in shell commands are explicitly extracted and validated against `WindowsPathGuard`.

---

### Finding SEC-03: Executable Allowlist Bypass via Basename Check (`Path.name.lower()`)

* **Severity:** **HIGH** (CVSS: 7.8 - High)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/process_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/process_guard.py#L176-L178)
* **Vulnerability Description:**
  `WindowsProcessGuard.run_command` validates the executable argument as follows:
  ```python
  exe_name = Path(executable).name.lower()
  if exe_name not in self.allowlist and executable not in self.allowlist and executable != sys.executable:
      raise PermissionDeniedError(f"Executable '{executable}' is not in the approved allowlist.")
  ```
  Because `Path(executable).name.lower()` extracts only the filename component, supplying `executable = "C:\\evil\\git.exe"` or `.\\untrusted\\python.exe` evaluates `exe_name` as `"git.exe"` or `"python.exe"`.
* **Impact:**
  An attacker can place an arbitrary malicious executable named `git.exe` or `python.exe` in any accessible folder, and `WindowsProcessGuard` will permit its execution.
* **Remediation & Verification (Implemented):**
  - Implemented `WindowsProcessGuard.resolve_and_validate_executable()` and `_find_executable_in_trusted_path()`.
  - Enforced canonical path resolution via `Path.resolve()` for all executable arguments.
  - Prohibited bare command searches from scanning `.` / current working directory, workspace root, and temporary directory trees.
  - Validated that canonical binaries reside in explicitly trusted system roots (`SystemRoot`, `ProgramFiles`, Python virtualenv `Scripts`), unless explicitly authorized via `trusted_dirs` or explicit full path allowlist.
  - Subprocess execution now passes the canonical path `str(validated_exe)` to `create_subprocess_exec`, neutralizing Windows CWD / PATH substitution attacks.
  - Verified with 7 targeted automated tests in `tests/test_process_guard.py` covering absolute path substitution, relative path substitution (`./git.exe`), path traversal breakout, custom trusted directories, and legitimate system binary launches.

---

### Finding SEC-04: Windows Job Object Sandbox Race Condition on Subprocess Creation

* **Severity:** **MEDIUM** (CVSS: 5.9 - Medium)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/process_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/process_guard.py#L192-L207)
* **Vulnerability Description:**
  In `WindowsProcessGuard.run_command`:
  ```python
  proc = await asyncio.create_subprocess_exec(...)
  if sys.platform == "win32" and job_handle:
      if not self._assign_process_to_job(job_handle, proc.pid):
          proc.kill()
          raise ShamuError(...)
  ```
  `asyncio.create_subprocess_exec` spawns the target process immediately. The child process begins executing instructions before `_assign_process_to_job` opens the process handle and assigns it to the Job Object.
* **Impact:**
  A rapidly executing child process can spawn grandchild processes or allocate unbounded memory before the Job Object limits and `KILL_ON_JOB_CLOSE` flags are applied. Furthermore, if the child process exits immediately, `OpenProcess` fails, triggering an unhandled race error.
* **Remediation:**
  Use Win32 `CreateProcessW` with `CREATE_SUSPENDED` (0x00000004), assign the suspended process to the Job Object, and subsequently call `ResumeThread`.

---

### Finding SEC-05: Illusory Double Confirmation for Tier 3 High-Impact Actions in UI

* **Severity:** **MEDIUM** (CVSS: 6.5 - Medium)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/app.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/app.py#L138-L143), [`src/shamu/ui/modal.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/ui/modal.py#L17-L100)
* **Vulnerability Description:**
  In `src/shamu/app.py`:
  ```python
  ApprovalResponse(
      request_id=req.request_id,
      approved=modal.approved,
      double_confirmed=modal.approved,
      reason="Approved by user in security dialog" if modal.approved else "Rejected by user",
  )
  ```
  `ApprovalModal` only displays a single dialog with a single "Approve & Execute" button. Setting `double_confirmed=modal.approved` automatically satisfies the `requires_double_confirmation` check for Tier 3 actions (`powershell_exec`, `cmd_exec`, `delete_file`, `kill_process`).
* **Impact:**
  The security distinction between Tier 2 (single approval) and Tier 3 (mandatory double confirmation) is collapsed in the UI layer. High-risk operations require only one click.
* **Remediation:**
  If `req.requires_double_confirmation` is `True`, prompt the user with a secondary explicit confirmation step (e.g. typing the tool name or clicking a secondary "Confirm Destructive Action" button).

---

### Finding SEC-06: Audit Ledger `verify_integrity()` Never Invoked in Production Pipeline

* **Severity:** **MEDIUM** (CVSS: 5.5 - Medium)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/firewall.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L161-L163), [`src/shamu/security/audit_ledger.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/audit_ledger.py#L275-L374)
* **Vulnerability Description:**
  `ExecutionFirewall.execute_tool` checks `if self.audit_ledger.is_locked: raise AuditIntegrityError(...)`. However, `is_locked` is only set to `True` when `verify_integrity()` is called and fails. In `src/`, `verify_integrity()` is never called—not during application startup, not periodically, and not prior to tool execution.
* **Evidence:**
  Verified via dynamic test: When `audit.jsonl` was corrupted, `execute_tool` succeeded without locking or raising an error because `verify_integrity()` had not been triggered.
* **Impact:**
  Log tampering or truncation goes completely undetected during production runs.
* **Remediation:**
  Call `self.audit_ledger.verify_integrity()` during `ExecutionFirewall.__init__` and periodically in background maintenance cycles.

---

### Finding SEC-07: Non-Transactional Audit Append Occurs After Tool Execution

* **Severity:** **MEDIUM** (CVSS: 5.3 - Medium)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/firewall.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L264-L329)
* **Vulnerability Description:**
  In `ExecutionFirewall.execute_tool`, the actual operation (`write_file`, `powershell_exec`, `delete_file`) executes inside `try: ...`. The audit ledger `append_event` is called in the `finally:` block.
* **Impact:**
  If `append_event` fails (e.g., due to disk exhaustion, file lock, or OS write error), the high-impact or destructive tool action has **already occurred**. The system does not enforce "audit record committed prior to side-effect execution".
* **Remediation:**
  Implement a two-phase audit protocol:
  1. Append an `INTENT` record to the audit ledger before executing the tool.
  2. If the `INTENT` write fails, abort tool execution immediately (fail closed).
  3. Append the `COMPLETION` record in the `finally:` block.

---

### Finding SEC-08: Windows SAPI5 Speech Synthesizer Direct PowerShell Invocation & Injection

* **Severity:** **MEDIUM** (CVSS: 6.3 - Medium)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/speech/tts.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/tts.py#L46-L68)
* **Vulnerability Description:**
  When Piper TTS is unavailable, `TextToSpeech._speak_windows_sapi` invokes:
  ```python
  clean_text = text.replace("'", "''")
  ps_cmd = (
      f"Add-Type -AssemblyName System.Speech; "
      f"$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
      f"$synth.Speak('{clean_text}')"
  )
  process = await asyncio.create_subprocess_exec("powershell.exe", "-NoProfile", "-Command", ps_cmd, ...)
  await process.wait()
  ```
* **Impact:**
  1. Bypasses `WindowsProcessGuard` and `ExecutionFirewall` completely.
  2. Spawns an unconfined `powershell.exe` without Job Object boundaries.
  3. `await process.wait()` lacks a timeout, risking indefinite UI freeze if PowerShell hangs.
* **Remediation:**
  Use Python COM automation (`win32com.client.Dispatch("SAPI.SpVoice")`) or channel the call through `WindowsProcessGuard` with structured arguments and a strict timeout.

---

### Finding SEC-09: DOS Device Names `CONIN$` and `CONOUT$` Bypass `WindowsPathGuard`

* **Severity:** **LOW** (CVSS: 3.3 - Low)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/path_guard.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/path_guard.py#L11-L69)
* **Vulnerability Description:**
  `DOS_DEVICE_RE` is defined as:
  ```python
  re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$", re.IGNORECASE)
  ```
  This regular expression omits Windows console device handles `CONIN$` and `CONOUT$`.
* **Evidence:**
  Tested in Python:
  ```python
  guard = WindowsPathGuard()
  assert guard.is_safe_path("CONIN$") is True
  assert guard.is_safe_path("CONOUT$") is True
  ```
* **Impact:**
  Attempting to read `CONIN$` causes standard Python file read operations to block indefinitely waiting on console input, potentially hanging worker threads.
* **Remediation:**
  Update `DOS_DEVICE_RE`:
  ```python
  DOS_DEVICE_RE = re.compile(r"^(CON|CONIN\$|CONOUT\$|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(\..*)?$", re.IGNORECASE)
  ```

---

### Finding SEC-10: Checkpoint Co-Location Allows Simultaneous Log & Checkpoint Rollback

* **Severity:** **LOW** (CVSS: 3.1 - Low)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/audit_ledger.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/audit_ledger.py#L86-L93)
* **Vulnerability Description:**
  Both `audit.jsonl` and `checkpoints.db` are placed inside `.shamu/audit/` by default. `checkpoints.db` is an unauthenticated local SQLite database storing `(sequence_id, current_hash)`.
* **Impact:**
  An attacker with local write privileges can roll back both `audit.jsonl` and `checkpoints.db` in tandem to an earlier state. The HMAC chain detects internal tampering, but cannot distinguish an atomic filesystem rollback from a valid earlier state.
* **Remediation:**
  Store the tail checkpoint in Windows Credential Manager / DPAPI or a cryptographically signed registry value rather than a co-located unencrypted SQLite database.

---

### Finding SEC-11: Plaintext Persistence of Sensitive Tool Arguments in Audit Ledger

* **Severity:** **LOW** (CVSS: 3.8 - Low)
* **Confidence:** CERTAIN
* **Affected Component:** [`src/shamu/security/audit_ledger.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/audit_ledger.py#L250-L267)
* **Vulnerability Description:**
  `AuditRecord(sanitized_arguments=arguments)` persists the arguments dictionary directly to `audit.jsonl` without masking passwords, tokens, API keys, or private document contents.
* **Impact:**
  Sensitive parameters used during tool calls are retained in plaintext on disk.
* **Remediation:**
  Implement a scrubbing pass in `append_event` to redact keys matching `SECRET_ENV_KEYS` or known token patterns before writing to `audit.jsonl`.

---

### Finding SEC-12: Tracked Build Metadata and Missing Essential `.gitignore` Rules

* **Severity:** **LOW** (CVSS: 2.5 - Low)
* **Confidence:** CERTAIN
* **Affected Component:** [`.gitignore`](file:///D:/PROJECTS/S.H.A.M.U/.gitignore), `src/shamu.egg-info/`
* **Vulnerability Description:**
  The `src/shamu.egg-info/` directory is currently tracked by Git. Furthermore, `.gitignore` lacks entries for `*.egg-info/`, `*.db`, `*.sqlite`, `*.log`, `.mypy_cache/`, and `.ruff_cache/`.
* **Impact:**
  Repository pollution and the risk of unintentionally committing local memory stores (`data/*.db`) or operational logs.
* **Remediation:**
  Untrack `src/shamu.egg-info/` and expand `.gitignore` according to the patch proposed in `docs/audits/SHAMU_GIT_HYGIENE.md`.

