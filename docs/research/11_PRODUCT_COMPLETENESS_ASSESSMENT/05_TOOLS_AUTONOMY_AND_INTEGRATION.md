# S.H.A.M.U. — Tools, Autonomy & Computer Operations Assessment

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/05_TOOLS_AUTONOMY_AND_INTEGRATION.md`  
**Author:** Chief Engineering Coordinator (Specialist Agent E4 Audit Report)  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. Tool Ecosystem & Execution Inventory

The repository registers 10 built-in capabilities in `src/shamu/security/tool_registry.py`. Each tool was independently evaluated for real execution capability:

| Tool Name | Declared Permission Tier | Actual Implementation Status | Real Behavioral Scope & Limits |
| :--- | :---: | :---: | :--- |
| **`read_file`** | `TIER_1_READ_ONLY` | **IMPLEMENTED** | Reads file contents. Strictly locked within `workspace_root` by `WindowsPathGuard`. Prohibits `.shamu`, `.env*`, `.git`, master keys. |
| **`list_directory`** | `TIER_1_READ_ONLY` | **IMPLEMENTED** | Lists directory contents, sizes, and directory flags. Strictly confined to workspace root. |
| **`get_system_metrics`** | `TIER_1_READ_ONLY` | **IMPLEMENTED** | Returns CPU count, CPU utilization %, total/available RAM in GB, and process memory via `psutil`. |
| **`search_local_history`** | `TIER_1_READ_ONLY` | **DEFECTIVE / BROKEN** | Registered in `tool_registry.py`, but `firewall.memory_store` is never passed in `app.py` or `cli.py`, causing immediate runtime failure. Direct lexical search only. |
| **`write_file`** | `TIER_2_MUTATION` | **IMPLEMENTED** | Writes UTF-8 files. Requires human approval modal/confirmation. Strictly confined to workspace root. |
| **`append_file`** | `TIER_2_MUTATION` | **IMPLEMENTED** | Appends UTF-8 text to files. Requires human confirmation. Strictly confined to workspace root. |
| **`focus_application`** | `TIER_2_MUTATION` | **IMPLEMENTED** | Brings window to foreground using Win32 `SetForegroundWindow` and `ShowWindow(SW_RESTORE)`. |
| **`powershell_exec`** | `TIER_3_HIGH_IMPACT` | **RESTRICTED / READ-ONLY** | Sandboxed in Win32 Job Object with 512MB RAM cap. AST parses commands, enforcing an allowlist of **only 11 safe read-only cmdlets** (`Get-Process`, `Get-Service`, `Get-Date`, `Get-Host`, `Write-Output`, `Write-Host`, `Select-Object`, `Sort-Object`, `Where-Object`, `Measure-Object`, `Out-String`). Blocks arbitrary scripts, COM, WMI, and .NET invocations. Requires double-confirmation checkbox in GUI. |
| **`delete_file`** | `TIER_3_HIGH_IMPACT` | **IMPLEMENTED** | Deletes files within workspace. Requires double confirmation. |
| **`kill_process`** | `TIER_3_HIGH_IMPACT` | **IMPLEMENTED** | Terminates processes by PID. Rejects PID <= 4, current process PID, and Windows critical system processes (`csrss.exe`, `lsass.exe`, `smss.exe`, `services.exe`, `wininit.exe`, `dwm.exe`). Validates creation timestamp against PID reuse. |

---

## 2. Autonomy & Windows Operations Analysis

### 2.1 Multi-Turn Tool Chaining
- **Status**: **IMPLEMENTED**.
- Multi-turn tool execution operates cleanly within an active chat turn up to `max_tool_turns=5`. The orchestrator reassembles streamed tool call deltas, deduplicates calls, prompts the user via PySide6 `ApprovalModal` or CLI `[y/N]` confirmation for Tier 2/3 tools, dispatches execution through `ExecutionFirewall`, and feeds results back to the model.

### 2.2 Post-Condition Action Verification
- **Status**: **NOT IMPLEMENTED**.
- Tool executors return simple confirmation strings (`f"File written successfully: {p}"`) or process output strings (`stdout`, `stderr`). S.H.A.M.U. has zero automated post-condition verifiers (e.g., verifying file hashes, confirming window visibility, or asserting process states). Verification is 100% dependent on whether the LLM autonomously issues follow-up inspection tool calls.

### 2.3 Can S.H.A.M.U. Operate a Windows Environment?
- **Verdict**: **SANDBOXED WORKSPACE ASSISTANT, NOT A WINDOWS OS OPERATOR**.
- **Evidence**:
  1. **Filesystem Confinement**: All file operations are strictly confined within `workspace_root` by `WindowsPathGuard`. S.H.A.M.U. cannot access `%APPDATA%`, `C:\Windows`, or user folders outside the project workspace.
  2. **PowerShell is Read-Only Telemetry**: `powershell_exec` is restricted to 11 telemetry cmdlets. Arbitrary scripts and system configuration commands are blocked by AST analysis.
  3. **Missing Desktop Primitives**: S.H.A.M.U. cannot launch desktop applications, click the mouse, type text into apps, manipulate the clipboard, or alter Windows settings.
  4. **Design Rationale**: This restriction is deliberate. S.H.A.M.U. was engineered as a high-security local conversational assistant where prompt injection attacks cannot compromise the host operating system. It achieves bulletproof isolation at the intentional expense of full OS automation.
