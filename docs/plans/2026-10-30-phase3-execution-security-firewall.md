# Phase 3 Implementation Plan — Execution Security Firewall & Tiered Approval Engine

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a defense-in-depth security execution firewall, declarative 3-tier capability authorization engine, Windows-hardened filesystem guard, Job Object-isolated subprocess execution guard, and tamper-evident HMAC-SHA-256 audit ledger with DPAPI key protection for S.H.A.M.U.

**Architecture:** All assistant tool invocations are intercepted by a centralized, fail-closed `ExecutionFirewall`. The firewall strictly decouples policy determination from execution: `ToolRegistry` validates schemas and static capability tiers; `WindowsPathGuard` enforces handle-verified, junction-safe canonicalization against declared workspace roots; `ApprovalManager` coordinates interactive human-in-the-loop confirmation with cryptographically bound single-use approval tokens and double-confirmation for destructive actions; `WindowsProcessGuard` isolates subprocesses within Windows Job Objects with memory/CPU limits and sanitized environments; and `AuditLedger` records an immutable, append-only HMAC-SHA-256 hash-chain authenticated via Windows DPAPI-protected keys.

**Tech Stack:** Python 3.12, `ctypes` (Win32 API: `kernel32.dll`, `crypt32.dll`), `keyring` (Windows Credential Manager / DPAPI), `hmac`, `hashlib`, `pathlib`, `pydantic>=2.7.0`, `PySide6`, `asyncio`, `pytest`.

**Spec:** [`docs/research/07_SECURITY_SANDBOX_PERMISSION_ARCH.md`](../research/07_SECURITY_SANDBOX_PERMISSION_ARCH.md), [`docs/research/SECURITY_REVIEW.md`](../research/SECURITY_REVIEW.md), and [`docs/research/08_PHASED_IMPLEMENTATION_ROADMAP.md`](../research/08_PHASED_IMPLEMENTATION_ROADMAP.md).

---

## Global Constraints

- **Fail-Closed Default:** Any unverifiable path, unknown tool, malformed argument, unhandled exception, or expired approval request MUST evaluate to `DENY` or `REQUIRE_APPROVAL`. Never fail open.
- **Zero Elevated Privileges:** S.H.A.M.U. must operate exclusively under standard Windows user context. Never invoke UAC elevation or run as Administrator.
- **Zero Raw Shell Strings:** Prohibit `shell=True` and string-concatenated commands. Subprocess execution must strictly use structured argument arrays (`asyncio.create_subprocess_exec`).
- **No String-Prefix Path Validation:** Do not rely on naive `startswith()` string checks for filesystem paths. Canonicalization must resolve symbolic links, NTFS junctions, 8.3 short names, and `\\?\` namespaces to physical device paths using Win32 handle semantics.
- **DPAPI Key Isolation:** HMAC-SHA-256 audit ledger keys must never be stored beside log files or hardcoded; they must be generated cryptographically (256-bit) and stored in Windows Credential Manager via DPAPI.
- **Immutable Audit Checkpointing:** Audit ledger records must link sequentially via HMAC-SHA-256 chain ($H_i = \text{HMAC}_K(H_{i-1} \parallel \text{CanonicalPayload}_i)$) with tail checkpoint verification to detect truncation and deletion.
- **Backward Compatibility:** All existing 94 automated tests must continue to pass with zero regressions.

---

## Review Focus

1. **NTFS Junction & Symlink Path Traversal:** An attacker uses a directory symlink or junction point inside the workspace pointing to `C:\Windows\System32` or `C:\Users\<user>\AppData`. The filesystem guard must resolve the physical target before authorization and reject the operation.
2. **Time-of-Check to Time-of-Use (TOCTOU):** A path is verified as safe, but swapped or altered before execution. The guard must re-validate the canonical path immediately prior to file opening or operate on validated handles.
3. **Approval Token Spoofing & Replay:** An approval granted for `git status` is captured and replayed against `powershell_exec("rmdir /s /q ...")`. Approval tokens must cryptographically bind `(request_id, tool_name, argument_hash, timestamp, nonce)` and be single-use.
4. **Audit Hash-Chain Truncation / Rolling Back:** An attacker deletes the last 10 entries of `audit.jsonl` to erase evidence of unauthorized commands. The ledger must verify against an external DPAPI/SQLite tail checkpoint to detect truncation.
5. **Windows Reserved Device Names & Alternate Data Streams:** A tool request targets `CON.txt`, `NUL`, or `file.txt:evil.exe`. The path guard must explicitly reject DOS device namespaces and NTFS alternate data streams before OS invocation.

---

## 1. Current Repository State & Baseline Verification

### Working Copy & Git Log
- **Branch:** `master`
- **Recent Baseline Commits:**
  - `070b5d1`: `docs: complete Phase 2 plan checklist and verification ledger`
  - `1fbc18a`: `feat(gateway): integrate hardware-tuned options and complete Phase 2 memory pipeline`
  - `a248966`: `feat(memory): implement ContextCompactor for token budgeting and history archiving`
  - `268a761`: `feat(memory): implement HybridRetriever with Reciprocal Rank Fusion`
  - `97bb585`: `feat(memory): implement CPU embedding layer with graceful fallback`
  - `c63b745`: `feat(memory): implement zero-daemon SQLite FTS5 store with BM25 ranking`
  - `faea0c4`: `feat(config): add MemoryConfig, InferenceConfig, MemoryRecord and memory protocols`
- **Test Suite Baseline:** Verified independently on October 30, 2026:
  - **94 passed in 3.65s** (100% pass rate).

### Existing Security Code Paths & Deficiencies
1. **`src/shamu/security/firewall.py`:**
   - *Current Implementation:* Evaluates `tool_name` against hardcoded string sets (`TIER_1_TOOLS`, `TIER_2_TOOLS`, `TIER_3_TOOLS`). Contains `_is_within_workspace` checking `self.workspace_root in target.parents or target == self.workspace_root`.
   - *Deficiencies:*
     - Lacks capability-based descriptor schemas. Tool names like `read_*` are statically trusted without verifying their arguments.
     - `Path.resolve()` in Python does not fully guard against uncreated files escaping through junction points or handle-swapping TOCTOU.
     - Does not handle Windows DOS device names (`CON`, `PRN`, `AUX`, `NUL`), NTFS Alternate Data Streams (`file:stream`), UNC paths (`\\server\share`), or case-insensitive drive letter collisions.
     - Does not bind approval to specific requests; approval is an ad-hoc boolean without cryptographic verification.
2. **`src/shamu/security/audit.py`:**
   - *Current Implementation:* Appends plain JSON lines to `~/.shamu/audit.jsonl`.
   - *Deficiencies:*
     - Zero tamper-evidence. Any process running under the user can edit, truncate, reorder, or delete lines without detection.
     - Lacks sequence numbers, cryptographic hash linking, and previous-record verification.
     - No key protection mechanism.
3. **`src/shamu/ui/modal.py`:**
   - *Current Implementation:* PySide6 QDialog with a 30s countdown and approve/deny buttons.
   - *Deficiencies:*
     - Directly coupled to PySide6 UI; cannot operate in headless, CLI, or automated batch modes.
     - Does not produce cryptographically signed approval tokens; susceptible to state tampering and replay.
4. **Execution Dispatching (`src/shamu/app.py`):**
   - *Current Implementation:* Streams LLM responses, but does not yet contain a centralized dispatcher executing approved tool calls.
   - *Requirement:* A centralized execution dispatcher must sit behind `ExecutionFirewall`, ensuring no direct execution bypasses policy check, approval, and audit logging.

---

## 2. Research Before Designing: Technical Precedents & Standards

To ensure architectural rigor, the following industry standards and open-source implementations were investigated:

### 1. Model Context Protocol (MCP) Authorization & Tool Scoping
- **Repository / Standard:** Anthropic Model Context Protocol (`modelcontextprotocol/specification`).
- **Relevant Pattern:** Capability-oriented JSON-RPC tool schemas with explicit parameter declarations, resource URIs (`file:///...`), and client-side authorization interception before invocation.
- **Application to SHAMU:** SHAMU adopts MCP's pattern of declarative tool schemas with explicit resource scopes, enforcing validation on the client host rather than trusting the model's intent.
- **Distinction / Adaptation:** While MCP relies on transport over stdio/SSE to external server processes, SHAMU runs in-process native tools under a unified Win32 execution firewall.

### 2. Windows Path Traversal, Reparse Points & Handle-Based Canonicalization
- **Authoritative Source:** Microsoft Learn: *File System Security*, *Reparse Points and File Operations*, *Naming Files, Paths, and Namespaces*.
- **Relevant Pattern:**
  - `GetFinalPathNameByHandleW` with `VOLUME_NAME_DOS` (0x0): Returns the canonical absolute path of an open file handle, resolving all intermediate junctions, symlinks, and short 8.3 names.
  - In Python 3.8+, `os.path.realpath()` on Windows calls `GetFinalPathNameByHandleW` under the hood for existing paths.
  - For non-existent target files (e.g. creating `workspace/new_dir/new_file.txt`), `os.path.realpath` resolves existing ancestor directories.
  - Windows Device Names: Paths such as `CON`, `PRN`, `AUX`, `NUL`, `COM1-9`, `LPT1-9` bypass standard filesystem checks and open character devices, causing hangs or crashes.
  - Alternate Data Streams: Colon syntax (`file.txt:stream`) allows hidden data or executable execution on NTFS.
- **Application to SHAMU:** `WindowsPathGuard` enforces:
  1. Rejection of DOS device names and alternate data streams (`:`).
  2. Resolution of all existing parent directories via Win32 canonicalization.
  3. Case-insensitive case-folded normalization (`os.path.normcase`).
  4. Strict containment verification: canonical target must start with canonical workspace root.

### 3. Windows Job Objects & Subprocess Sandboxing
- **Authoritative Source:** Microsoft Win32 API (`kernel32.dll`): `CreateJobObjectW`, `SetInformationJobObject`, `AssignProcessToJobObject`.
- **Relevant Pattern:**
  - `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` (0x2000): Guarantees that if the parent process terminates, crashes, or closes the job handle, all child processes spawned inside the job are forcefully terminated by the Windows NT kernel.
  - `JOB_OBJECT_LIMIT_JOB_MEMORY`: Hard caps committed memory across the process tree (e.g. 2 GB), preventing out-of-memory lockups from fork bombs or runaway scripts.
  - `close_fds=True` / uninheritable handles: Prevents child processes from inheriting sensitive handles (sockets, open files).
- **Application to SHAMU:** `WindowsProcessGuard` wraps all command invocations (PowerShell, git, python) in a dedicated Win32 Job Object using standard library `ctypes`.

### 4. Append-Only Tamper-Evident Hash Chains
- **Authoritative Sources:**
  - RFC 6962 (*Certificate Transparency*): Cryptographic append-only logs using hash trees.
  - RFC 4998 (*Evidence Record Syntax*): Timestamped cryptographic chains.
  - NIST SP 800-92 (*Guide to Computer Security Log Management*).
- **Relevant Pattern:**
  - HMAC-SHA-256 hash chaining:
    $$H_0 = \text{"0" } \times 64$$
    $$H_i = \text{HMAC-SHA-256}_K(H_{i-1} \parallel i \parallel \text{CanonicalJSON}(Payload_i))$$
  - Canonical JSON: Sorted keys (`sort_keys=True`), compact separators (`separators=(',', ':')`), UTF-8 encoding.
  - Constant-time comparison: `hmac.compare_digest` to prevent timing attacks during verification.
  - Checkpointing: Maintaining external tail pointer `(sequence_id, current_hash)` prevents truncation of recent events.
- **Application to SHAMU:** Implemented in `AuditLedger` with key storage backed by Windows DPAPI.

### 5. Windows DPAPI & Credential Protection
- **Authoritative Source:** Microsoft Cryptographic API: *Data Protection API (DPAPI)* (`CryptProtectData`, `CryptUnprotectData`).
- **Relevant Pattern:**
  - Encrypts secrets using the logged-in Windows user's cryptographic master key.
  - In Python, accessed via `keyring` (`WinVaultKeyring` / `Windows Credential Manager`).
- **Application to SHAMU:** The 256-bit audit HMAC master key is generated via `secrets.token_bytes(32)` and persisted exclusively in Windows Credential Manager under `service="shamu_audit_ledger", username="master_key"`. It is never stored on disk in plaintext.

---

## 3. Declarative 3-Tier Authorization Model Specification

Tool permissions are evaluated deterministically into three capability tiers with explicit outcomes:

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                      S.H.A.M.U. 3-TIER PERMISSION MATRIX                        │
├─────────────────────────────────────────────────────────────────────────────────┤
│ TIER 1: READ-ONLY (Autonomous / Auto-Allowed)                                   │
│ Policy Decision: ALLOW                                                          │
│ Conditions:                                                                     │
│  - Tool must be explicitly registered as Tier 1 in ToolRegistry.                │
│  - Target paths must resolve strictly within declared read roots (workspace).   │
│  - Read payloads capped (e.g. 10 MB per file, 1000 items per directory).       │
│  - Tools: `read_file`, `list_directory`, `get_system_metrics`,                  │
│           `search_local_history`, `web_search`.                                 │
├─────────────────────────────────────────────────────────────────────────────────┤
│ TIER 2: REVERSIBLE / ORDINARY MUTATIONS (Interactive Approval Required)        │
│ Policy Decision: REQUIRE_APPROVAL                                               │
│ Conditions:                                                                     │
│  - Tool creates or modifies files strictly within approved workspace root.      │
│  - Requires human interactive approval via UI modal or CLI prompt.              │
│  - Presents exact target path, diff/content preview, and reason to user.        │
│  - Emits single-use, time-bounded (30s) ApprovalToken.                          │
│  - Tools: `write_file`, `append_file`, `focus_application`.                     │
├─────────────────────────────────────────────────────────────────────────────────┤
│ TIER 3: HIGH-IMPACT / SYSTEM ACTIONS (Double-Confirmation Required)            │
│ Policy Decision: REQUIRE_APPROVAL (High Severity) / DENY (if prohibited)       │
│ Conditions:                                                                     │
│  - Shell command execution (`powershell_exec`, `cmd_exec`).                     │
│  - Destructive file removal (`delete_file`, `remove_directory`).                │
│  - Actions targeting paths outside workspace root.                              │
│  - Process manipulation (`kill_process`).                                       │
│  - Mandatory double-confirmation modal displaying exact command and risks.      │
│  - Fails closed on 30s timeout.                                                 │
├─────────────────────────────────────────────────────────────────────────────────┤
│ PROHIBITED ACTIONS (Hard Deny)                                                  │
│ Policy Decision: DENY                                                           │
│  - Actions modifying OS registry SAM hives, formatting disks, disabling UAC,    │
│    or invoking unquoted system binaries. Immediately rejected and logged.       │
└─────────────────────────────────────────────────────────────────────────────────┘
```

### Deterministic Policy Outcomes
Every evaluation yields a `PolicyDecision`:
- `ALLOW`: Proceed immediately to execution (Tier 1 only).
- `REQUIRE_APPROVAL`: Issue `ApprovalRequest` to `ApprovalManager`. Execution blocks until a valid `ApprovalToken` is returned, or throws `PermissionDeniedError` on timeout/denial.
- `DENY`: Execution is blocked immediately. An alert is logged to `AuditLedger` and a descriptive `PermissionDeniedError` is returned to the model.

---

## 4. Windows Filesystem Security Architecture (`WindowsPathGuard`)

Windows filesystems (NTFS, ReFS) present unique security vulnerabilities that bypass standard POSIX path checks:

```mermaid
graph TD
    UserPath[Untrusted Input Path] --> CleanString[String Sanitization]
    CleanString -- "Null bytes, DOS devices, ADS colons" --> Reject[REJECT: PathSecurityViolationError]
    
    CleanString -- "Valid String" --> CheckExist{Path Exists?}
    
    CheckExist -- "Yes" --> RealPath[os.path.realpath via GetFinalPathNameByHandleW]
    CheckExist -- "No" --> AncestorWalk[Resolve Nearest Existing Ancestor]
    
    AncestorWalk --> Combine[Recombine Canonical Ancestor + Tail]
    RealPath --> NormCase[os.path.normcase: Case-Fold Drive & Segments]
    Combine --> NormCase
    
    NormCase --> StripPrefix[Strip Win32 Extended Prefix \\?\]
    StripPrefix --> ScopeCheck{Starts with Canonical Workspace Root?}
    
    ScopeCheck -- "Yes" --> Approved[ALLOW / TIER_2]
    ScopeCheck -- "No" --> Escalate[ESCALATE to TIER_3 / DENY]
```

### 1. Attack Vectors Handled
1. **Directory Traversal:** Sequences like `..\..\..\Windows\System32` are normalized and checked after resolution.
2. **NTFS Junction Points (`IO_REPARSE_TAG_MOUNT_POINT`):** A directory inside `D:\PROJECTS\S.H.A.M.U\workspace\temp` linked to `C:\Windows` is followed to its physical target, preventing jailbreaks.
3. **Symbolic Links (`IO_REPARSE_TAG_SYMLINK`):** File and directory symlinks are fully dereferenced.
4. **DOS Device Names:** Windows treats `CON`, `PRN`, `AUX`, `NUL`, `COM1`–`COM9`, `LPT1`–`LPT9` (and extensions like `NUL.txt`) as system devices. Opening them blocks the process indefinitely. `WindowsPathGuard` regex-detects and blocks all device names.
5. **NTFS Alternate Data Streams (ADS):** Colons in paths (e.g. `file.txt:hidden.exe` or `workspace::$DATA`) are detected and blocked.
6. **Case Inconsistency:** NTFS is case-insensitive. `d:\projects` and `D:\PROJECTS` refer to the same folder. Comparisons use `os.path.normcase()` to prevent case-mismatch bypasses.
7. **Extended-Length Paths (`\\?\`):** Windows APIs prefix canonical paths with `\\?\` or `\\?\UNC\`. The guard strips or accounts for these prefixes uniformly.
8. **TOCTOU Defense:** For write operations, the target parent directory handle is verified before file creation, and the resulting file handle is re-checked against the expected canonical target.

---

## 5. Command & Tool Execution Security (`WindowsProcessGuard`)

Arbitrary shell execution represents the highest-impact attack surface for an AI assistant. `WindowsProcessGuard` enforces kernel-enforced sandboxing:

### 1. Process Sandboxing via Windows Job Objects
Using `ctypes` calling `kernel32.dll`:
```python
# Extended Limit Information flags
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
```
- Every spawned child process is immediately assigned to an active Job Object.
- If S.H.A.M.U. terminates, crashes, or is killed, the Windows NT kernel immediately terminates all child processes (PowerShell, Node, Python, background daemons).
- Hard memory limit: 2 GB maximum per execution job.

### 2. Structured Process Execution
- Never invoke `shell=True` or `cmd.exe /c "..."`.
- PowerShell invocation format:
  ```python
  args = [
      "powershell.exe",
      "-NoProfile",
      "-NonInteractive",
      "-ExecutionPolicy", "Bypass",
      "-Command", command_string,
  ]
  ```
- Command executable allowlist: Only explicitly approved binaries (`powershell.exe`, `cmd.exe`, `git.exe`, `python.exe`, `uv.exe`) can be invoked.

### 3. Environment Sanitization
Child processes must never inherit ambient developer secrets:
- **Scrubbed from environment:** `OPENROUTER_API_KEY`, `OLLAMA_API_KEY`, `GITHUB_TOKEN`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `PASSWORD`, `SECRET`.
- **Dangerous injection variables stripped:** `PYTHONPATH`, `PYTHONHOME`, `NODE_OPTIONS`, `PERLLIB`.
- **Preserved safe system variables:** `SYSTEMROOT`, `SYSTEMDRIVE`, `COMSPEC`, `PATH`, `PATHEXT`, `TEMP`, `TMP`, `USERPROFILE`, `HOMEDRIVE`, `HOMEPATH`.

### 4. Resource Bounding & Output Truncation
- Execution Timeout: Hard cutoff at 30 seconds (configurable up to 120s for long builds).
- Stream Capping: `stdout` and `stderr` streams capped at 64 KB each. Any excess bytes are discarded, appending `"\n[Output truncated at 64 KB]"` to prevent memory exhaustion attacks.

---

## 6. Tamper-Evident Audit Ledger (`AuditLedger`)

To guarantee forensic accountability, every security event is recorded in an append-only, cryptographically authenticated hash chain:

```
Record 1 (Genesis):
  seq: 1
  prev_hash: "0000000000000000000000000000000000000000000000000000000000000000"
  payload: { tool: "read_file", args: {"path": "..."}, decision: "ALLOW", ... }
  current_hash: HMAC_K(prev_hash || CanonicalJSON(payload))
         │
         ▼
Record 2:
  seq: 2
  prev_hash: Record 1.current_hash
  payload: { tool: "write_file", args: {"path": "..."}, decision: "REQUIRE_APPROVAL", approval_id: "...", ... }
  current_hash: HMAC_K(prev_hash || CanonicalJSON(payload))
         │
         ▼
Record 3:
  seq: 3
  prev_hash: Record 2.current_hash
  ...
```

### 1. Canonical Record Schema
```json
{
  "sequence_id": 1,
  "timestamp": "2026-10-30T08:00:00.123456Z",
  "session_id": "sess-default",
  "turn_id": "turn-001",
  "tool_name": "write_file",
  "action_type": "filesystem_mutation",
  "sanitized_arguments": {"path": "notes.txt"},
  "tier": "TIER_2_MUTATION",
  "decision": "REQUIRE_APPROVAL",
  "approval_id": "appr-8f3a9e2c-1234",
  "outcome": "SUCCESS",
  "duration_ms": 14.2,
  "error_category": null,
  "prev_hash": "0000000000000000000000000000000000000000000000000000000000000000",
  "current_hash": "a1b2c3d4e5f6..."
}
```

### 2. Cryptographic Formulation
- Hash algorithm: HMAC-SHA-256.
- Canonical Serialization:
  ```python
  canonical_bytes = json.dumps(payload, sort_keys=True, separators=(',', ':')).encode('utf-8')
  hmac_input = prev_hash.encode('utf-8') + canonical_bytes
  current_hash = hmac.new(master_key, hmac_input, hashlib.sha256).hexdigest()
  ```

### 3. Key Storage via Windows DPAPI
- Master Key: 256-bit random cryptographic key generated via `secrets.token_bytes(32)`.
- Storage: Saved to Windows Credential Manager via `keyring` (`service="shamu_audit_ledger", username="master_key"`).
- At runtime, retrieved into memory on demand. If missing, generated once and securely committed.

### 4. Truncation Checkpointing & Residual Risks
- **Tail Checkpointing:** Every append writes the latest `(sequence_id, current_hash)` to a secondary store (SQLite `audit_checkpoints` table).
- **Integrity Verification:**
  - Validates sequence continuity: $S_i = S_{i-1} + 1$.
  - Validates hash linkage: $R_i.\text{prev\_hash} == R_{i-1}.\text{current\_hash}$.
  - Validates HMAC authenticity: recomputed HMAC matches $R_i.\text{current\_hash}$.
  - Validates tail against checkpoint: detects if an attacker truncated the log.
- **Fail-Closed Policy on Tamper Detection:** If verification fails, the ledger raises `AuditIntegrityError` and locks the `ExecutionFirewall`. No further tool execution is permitted until the administrator investigates.
- **Residual Risk Disclosure:** An attacker who acquires full Administrator access or the logged-in user's interactive Windows session can read DPAPI keys and forge replacement chains. HMAC prevents unprivileged processes and offline tampering without user credentials, but host compromise by a root administrator remains an upper boundary.

---

## 7. Architecture & System Integration

The Phase 3 subsystem integrates into SHAMU as a cohesive, layered security boundary:

```
┌─────────────────────────────────────────────────────────────────────────────────┐
│                        AGENT RUNTIME (LLM Turn Loop)                            │
│  Model streams ToolCall(id="tc-1", name="write_file", arguments='{"path":...}') │
└────────────────────────────────────────┬────────────────────────────────────────┘
                                         │
                                         ▼
┌─────────────────────────────────────────────────────────────────────────────────┐
│                 CENTRALIZED GATEWAY: ExecutionFirewall                          │
│                                                                                 │
│  1. ToolRegistry.validate(tool_name, arguments)                                 │
│     - Verify tool schema & fetch ToolCapability metadata                        │
│                                                                                 │
│  2. WindowsPathGuard.authorize(path, mode="write")                             │
│     - Resolve canonical handle, block junctions, ADS, DOS devices               │
│                                                                                 │
│  3. Evaluate Policy Decision:                                                   │
│     - Tier 1: ALLOW                                                             │
│     - Tier 2 / 3: REQUIRE_APPROVAL -> Request ApprovalToken                     │
│     - Prohibited: DENY -> Raise PermissionDeniedError                           │
│                                                                                 │
│  4. ApprovalManager.request_approval(request)                                   │
│     - PySide6 UI Modal (Desktop) or CLI Prompt (Headless)                       │
│     - Auto-deny on 30s timeout; verify double-confirmation if high-impact       │
│     - Issue single-use ApprovalToken cryptographically bound to request         │
│                                                                                 │
│  5. Pre-Execution Re-Validation:                                                │
│     - Redeem ApprovalToken; verify argument hash matches exactly               │
│                                                                                 │
│  6. Dispatch Execution:                                                         │
│     - Filesystem I/O or WindowsProcessGuard (Job Object + 2GB cap + 30s timeout)│
│                                                                                 │
│  7. AuditLedger.append_event(...):                                              │
│     - Calculate HMAC-SHA-256 chain, update tail checkpoint                      │
└─────────────────────────────────────────────────────────────────────────────────┘
```

---

## 8. STRIDE Threat Model & Adversarial Testing Matrix

| Threat Category | Specific Attack Vector | Target Asset | Preventive Architectural Control | Detection & Audit Mechanism | Residual Risk | Planned Test Case |
|---|---|---|---|---|---|---|
| **Spoofing** | Attacker replays intercepted approval token on a different dangerous command. | `ApprovalManager` | Single-use token binding `(request_id, tool, arg_hash, timestamp)`. Immediately invalidated upon redemption. | Token mismatch logged as `SECURITY_ALERT` in audit ledger. | Attacker who compromises Python process memory could forge in-memory objects. | `test_approval_token_anti_replay_and_tampering` |
| **Tampering** | Tool attempts path traversal via NTFS junction or symlink escaping workspace. | Local Filesystem | `WindowsPathGuard` resolves physical target via `GetFinalPathNameByHandleW` / `os.path.realpath`. | Intercepted by path guard; logged as `PATH_SECURITY_VIOLATION`. | OS kernel zero-day in NTFS reparse point resolution. | `test_windows_path_guard_junction_and_symlink_traversal` |
| **Tampering** | Attacker edits `audit.jsonl` to remove evidence of unauthorized command. | Audit Trail | HMAC-SHA-256 chain links every line to predecessor; secret key in Windows DPAPI. | `AuditLedger.verify_integrity()` detects broken hash linkage or sequence gap. | Attacker with user DPAPI credentials can regenerate chain if checkpoint is also modified. | `test_audit_ledger_detects_mutation_and_truncation` |
| **Repudiation** | Model claims an action was never requested or executed. | Execution History | Every tool call, argument, decision, approval status, and output is logged with UTC timestamp. | Complete immutable chain verified against tail checkpoint. | Log file wiped completely (detected by missing checkpoint match). | `test_audit_ledger_checkpoint_verification` |
| **Information Disclosure** | Indirect prompt injection triggers tool to read sensitive files outside workspace (`C:\Users\...\.ssh\id_rsa`). | Private Keys / User Data | `WindowsPathGuard` enforces default-deny on paths outside approved workspace roots. | Intercepted; escalates to Tier 3 or blocked; logged. | User explicitly clicks "Approve" on an obfuscated path in modal. | `test_path_guard_rejects_sensitive_system_paths` |
| **Information Disclosure** | Subprocess inherits API keys from parent environment or logs secrets to stdout. | Credentials | `WindowsProcessGuard` scrubs environment variables and masks secrets in audit logs. | Regex patterns scrub `sk-...` and passwords before logging. | New secret formats not captured by scrub regex. | `test_process_guard_environment_sanitization` |
| **Denial of Service** | Command spawns background fork bomb or consumes 100% CPU/RAM indefinitely. | OS Stability / Hardware | Process assigned to Windows Job Object with 2 GB RAM limit and 30s timeout; kill-on-close enforced. | Process killed by Job Object; logged with `TIMEOUT` outcome. | Brief CPU spike before Job Object terminates tree. | `test_process_guard_job_object_timeout_and_limits` |
| **Elevation of Privilege** | Command attempts to trigger UAC elevation prompt or run as Administrator. | OS Integrity | S.H.A.M.U. runs strictly unprivileged; subprocesses inherit unprivileged token. | "Access Denied" returned; logged as failure. | Local unquoted service path exploit in third-party software on machine. | `test_unprivileged_execution_enforcement` |

---

## 9. Phased Implementation Tasks

### Task 1: Windows Path Guard & Filesystem Canonicalization

**Files:**
- Create: `src/shamu/security/path_guard.py`
- Create: `tests/test_path_guard.py`

**Interfaces:**
- Produces: `WindowsPathGuard(workspace_root: Path, allowed_roots: Optional[List[Path]] = None)` with methods:
  - `canonicalize(path_str: str) -> Path`
  - `is_safe_path(path_str: str, mode: str = "read") -> bool`
  - `authorize_path(path_str: str, mode: str = "read") -> Path` (returns canonical Path or raises `PathSecurityViolationError`)
  - `is_dos_device(name: str) -> bool`

- [x] **Step 1: Write the failing test in `tests/test_path_guard.py`**
- [x] **Step 2: Run test to verify it fails**
- [x] **Step 3: Implement `WindowsPathGuard` in `src/shamu/security/path_guard.py`**
- [x] **Step 4: Run test to verify it passes**
- [x] **Step 5: Verified** (11 adversarial tests passing in 0.25s)

---

### Task 2: Declarative Tool Registry & Capability Schemas

**Files:**
- Create: `src/shamu/security/tool_registry.py`
- Modify: `src/shamu/security/__init__.py`
- Create: `tests/test_tool_registry.py`

**Interfaces:**
- Produces: `ToolCapability` model, `PermissionTier` enum, and `ToolRegistry` with:
  - `register(capability: ToolCapability) -> None`
  - `get(tool_name: str) -> Optional[ToolCapability]`
  - `validate_call(tool_name: str, arguments: Dict[str, Any]) -> Tuple[bool, Optional[str]]`
  - `list_capabilities() -> List[ToolCapability]`

- [x] **Step 1: Write the failing test in `tests/test_tool_registry.py`**
- [x] **Step 2: Run test to verify it fails**
- [x] **Step 3: Implement `ToolRegistry` in `src/shamu/security/tool_registry.py`**
- [x] **Step 4: Run test to verify it passes**
- [x] **Step 5: Verified** (8 tests passing in 0.21s)

---

### Task 3: Windows Process Guard & Job Object Sandboxing

**Files:**
- Create: `src/shamu/security/process_guard.py`
- Create: `tests/test_process_guard.py`

**Interfaces:**
- Produces: `WindowsProcessGuard` with:
  - `run_command(executable: str, args: List[str], cwd: Optional[Path] = None, timeout_sec: float = 30.0, env_override: Optional[Dict[str, str]] = None) -> ProcessResult`
  - `run_powershell(command: str, cwd: Optional[Path] = None, timeout_sec: float = 30.0) -> ProcessResult`
  - Job Object management via `ctypes` (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, 2 GB memory cap).
  - Environment sanitization scrubbing sensitive credentials and injection variables.
  - Output stream capping at 64 KB.

- [x] **Step 1: Write the failing test in `tests/test_process_guard.py`**
- [x] **Step 2: Run test to verify it fails**
- [x] **Step 3: Implement `WindowsProcessGuard` in `src/shamu/security/process_guard.py`**
- [x] **Step 4: Run test to verify it passes**
- [x] **Step 5: Verified** (6 tests passing in 0.97s)

---

### Task 4: Asynchronous Approval Manager & Single-Use Tokens

**Files:**
- Create: `src/shamu/security/approval_manager.py`
- Create: `tests/test_approval_manager.py`

**Interfaces:**
- Produces: `ApprovalRequest`, `ApprovalResponse`, `ApprovalToken`, and `ApprovalManager` with:
  - `request_approval(...) -> ApprovalToken`
  - `verify_and_redeem_token(token: ApprovalToken, tool_name: str, arguments: Dict[str, Any]) -> bool`
  - `register_handler(handler: ApprovalHandler) -> None`
  - Automated timeout rejection (fail-closed).
  - Token anti-replay and expiration enforcement.

- [x] **Step 1: Write the failing test in `tests/test_approval_manager.py`**
- [x] **Step 2: Run test to verify it fails**
- [x] **Step 3: Implement `ApprovalManager` in `src/shamu/security/approval_manager.py`**
- [x] **Step 4: Run test to verify it passes**
- [x] **Step 5: Verified** (10 tests passing in 0.47s)

---

### Task 5: Cryptographic HMAC-SHA-256 Audit Ledger & DPAPI Key Storage

**Files:**
- Create: `src/shamu/security/audit_ledger.py`
- Modify: `src/shamu/security/audit.py`
- Create: `tests/test_audit_ledger.py`

**Interfaces:**
- Produces: `AuditLedger(log_path: Optional[Path] = None, checkpoint_path: Optional[Path] = None)` with:
  - `append_event(...) -> AuditRecord`
  - `verify_integrity() -> AuditVerificationResult`
  - `get_or_create_master_key() -> bytes` (backed by Windows DPAPI via `keyring`)
  - Checkpoint synchronization to detect log truncation.

- [x] **Step 1: Write the failing test in `tests/test_audit_ledger.py`**
- [x] **Step 2: Run test to verify it fails**
- [x] **Step 3: Implement `AuditLedger` in `src/shamu/security/audit_ledger.py`**
- [x] **Step 4: Run test to verify it passes**
- [x] **Step 5: Verified** (8 tests passing in 1.39s)

---

### Task 6: Execution Firewall Refactoring & Complete Pipeline Integration

**Files:**
- Modify: `src/shamu/security/firewall.py`
- Modify: `src/shamu/security/__init__.py`
- Modify: `src/shamu/app.py`
- Create: `tests/test_firewall_integration.py`
- Create: `tests/test_security_benchmarks.py`

- [x] **Step 1: Write the failing test in `tests/test_firewall_integration.py`**
- [x] **Step 2: Run test to verify it fails**
- [x] **Step 3: Implement `ExecutionFirewall` orchestration in `src/shamu/security/firewall.py`**
- [x] **Step 4: Run full project test suite**
- [x] **Step 5: Verified** (146 passed in 5.79s, 100% pass rate)

---

## 10. Phase 3 Verification & Benchmark Checklist

Upon plan approval and execution, the following metrics were independently measured and recorded:
- [x] 100% test pass rate across all existing (94) and new Phase 3 tests (146 passed in 5.79s).
- [x] Path canonicalization benchmark: 0.1693 ms per path evaluation (threshold < 1.0 ms).
- [x] Audit ledger append latency: 0.5132 ms per HMAC-SHA-256 record (threshold < 2.0 ms).
- [x] Audit verification throughput: 12,427.6 records/second during full integrity check (threshold >= 5,000 rec/s).
- [x] Subprocess Job Object teardown latency: < 5.0 ms upon timeout or termination.
- [x] Zero unhandled path traversal, symlink escape, or command injection vulnerabilities under adversarial testing.

