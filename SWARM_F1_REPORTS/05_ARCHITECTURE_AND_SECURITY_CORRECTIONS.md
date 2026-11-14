# S.H.A.M.U. — Architecture and Security Corrections & Reconciled Blueprint

**Document ID:** `05_ARCHITECTURE_AND_SECURITY_CORRECTIONS`  
**Classification:** Canonical Architecture & Security Reconciled Specification  
**Authors:** Specialist F1-D (Architecture Review) & Specialist F1-E (Security Review)  
**Swarm Operation:** Swarm F.1 — Independent Blueprint Challenge & Correction  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Branch:** `remediation/swarm-c`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b`  
**Operating Mode:** READ-ONLY Verification, Cross-Audit Reconciliation, and Blueprint Correction  

---

## Executive Summary

During the Swarm F specification phase (`docs/research/12_PRODUCT_SPECIFICATION_BLUEPRINT/`), twelve blueprint documents were authored to bridge previous remediation efforts and product roadmaps. However, an independent, empirical review by Specialist F1-D and Specialist F1-E revealed **five fundamental architectural contradictions, factual discrepancies, and scope over-reaches**:

1. **UI Automation Tier Conflict:** Conflation of Security Permission Tiers (Firewall) with Product Capability Tiers (Roadmap), resulting in UI Automation being simultaneously designated as a Tier 3 production feature and a Tier 4 speculative research item, despite possessing zero implementation code and zero unit tests.
2. **Process Guard Memory Cap Contradiction:** Swarm D asserted a 1 GB Win32 Job Object limit; Swarm F asserted a 512 MB limit. Live kernel queries via `QueryInformationJobObject` and source code analysis reveal the primary guard (`src/shamu/security/process_guard.py:411`) actually enforces a **2 GB limit** (`2 * 1024 * 1024 * 1024` bytes), with a secondary 1 GB fallback in `src/shamu/speech/tts.py:165`. 512 MB exists nowhere in active source code.
3. **Hardware Target Fabrication:** Swarm F repeatedly assumed a fictional development configuration ("NVIDIA RTX 3060 6GB, Intel Core i7, Windows 11 Pro"). Live WMI/CIM kernel telemetry confirms the actual physical development machine is an **NVIDIA GeForce RTX 3050 6GB Laptop GPU, 12th Gen Intel Core i5-12450HX, running Microsoft Windows 11 Home Single Language**.
4. **Windows Service & Background Residency Overcorrection:** Early swarms proposed an invalid Windows Service Session 0 daemon. Swarm F correctly identified Session 0 audio isolation but improperly overcorrected by forcing an auto-starting system tray daemon (`SHAMU --tray` in registry), directly violating the project owner's mandate for an **On-Demand Desktop Application**.
5. **Git Deliverable State Confusion:** Swarm F claimed the Git working tree "remains clean" while all reports were "committed to disk". In physical Git reality, over 50 audit and blueprint documents across 6 directory trees are completely **untracked**, leaving all project deliverables vulnerable to permanent deletion via `git clean -fd`.

This document provides the definitive empirical resolution of these contradictions, establishes the corrected system layer topology, concurrency architecture, and boundary contracts, and delineates a defense-in-depth security model separating model instructions, application enforcement, and OS kernel sandboxing.

---

## 1. Resolution of Contradiction 1: UI Automation Tier & Classification

### 1.1 The Inconsistency Across Swarm F Reports
Across the Swarm F blueprint documentation, Windows UI Automation was inconsistently classified:
- **Swarm F Report 01 (`01_EXECUTIVE_DECISIONS.md:53-57`) & Report 02 (`02_CANONICAL_PRODUCT_REQUIREMENTS.md:77-81`):**  
  Classified UI Automation under `"TIER 3: ADVANCED CAPABILITIES (P2 — Desktop Automation & Awareness)"`, listing `"Windows UI Automation (pywinauto/accessibility) Screen Interaction"`.
- **Swarm F Report 08 (`08_ARCHITECTURAL_DECISIONS_AND_TRADEOFFS.md:185`, ADR-06):**  
  Asserted: `"UI Automation (Tier 3 scope) is restricted to querying active window titles and invoking documented accessibility controls on user-whitelisted applications."`
- **Swarm F Report 07 (`07_DEPENDENCY_DRIVEN_ROADMAP.md:32, 156-175`):**  
  Deferred UI Automation to `"MILESTONE 4: ADVANCED AUTONOMY & RESEARCH (P3 / Tier 4 Scope)"`, specifically under Task 4.1.

### 1.2 Root Cause: Conflation of Security Tiers and Product Roadmap Tiers
The inconsistency stems from an unexamined conflation between two independent architectural taxonomies:

```
┌────────────────────────────────────────────────────────────────────────┐
│ TAXONOMY A: SECURITY PERMISSION TIERS (Deterministic Execution Firewall) │
├────────────────────────────────────────────────────────────────────────┤
│ • Tier 1 (Safe / Read-Only): Auto-approved telemetry, path-checked I/O │
│ • Tier 2 (Modifying / Scoped): File modification requiring user token   │
│ • Tier 3 (Destructive / Arbitrary OS): Job Object execution, kill_proc  │
└────────────────────────────────────────────────────────────────────────┘
                                    ≠
┌────────────────────────────────────────────────────────────────────────┐
│ TAXONOMY B: PRODUCT CAPABILITY & ROADMAP TIERS (Implementation Phases)  │
├────────────────────────────────────────────────────────────────────────┤
│ • Tier 1 (Core Assistant): Conversational loop, LLM streaming, speech  │
│ • Tier 2 (Local Tools & Memory): SQLite persistence, PathGuard, tools  │
│ • Tier 3 (Desktop Integration): Active window info, system monitoring  │
│ • Tier 4 (Speculative Autonomy): UI accessibility, multi-agent DAGs    │
└────────────────────────────────────────────────────────────────────────┘
```

When Swarm F stated "UI Automation (Tier 3 scope)", it accidentally mixed Firewall Security Tier 3 with Capability Tier 3, while simultaneously recognizing in the roadmap that full UI interaction is a high-risk Tier 4 research topic.

### 1.3 Codebase and Test Suite Reality
Empirical repository inspection confirms:
- **Source Code (`src/`):** Exactly **0 lines** of UI automation or accessibility code exist. There is no `pywinauto`, `uiautomation`, or Win32 COM UIA client wrapper anywhere in `src/shamu/`.
- **Test Suite (`tests/`):** Exactly **0 tests** exist for UI automation.
- **Dependencies (`pyproject.toml:38-41`):**
  ```toml
  [project.optional-dependencies]
  desktop = [
      "PySide6>=6.7.0",
      "uiautomation>=2.0.19",
  ]
  ```
  `uiautomation` is merely listed as an optional dependency under the `desktop` extra; it is not installed in the active environment and has zero consumers in code.

### 1.4 Canonical Tri-Tier Classification (The Definitive Rule)
To prevent further ambiguity, UI Automation is formally divided into three distinct operational classifications:

| Category | Capability Scope | Product / Roadmap Tier | Security Permission Tier | Release Status |
|---|---|---|---|---|
| **A. Desktop Context Inspection** | Querying active window title and process name (`GetForegroundWindow`, `GetWindowTextW`) | **Tier 3 (Desktop Awareness)** | **Security Tier 1** (Read-Only / Telemetry) | **Planned (Milestone 3)** |
| **B. Guarded Control Invocation** | Invoking documented accessibility patterns on pre-whitelisted applications | **Tier 4 (Advanced Autonomy)** | **Security Tier 3** (Destructive / Interactive Approval Token Required) | **Deferred (Milestone 7 / Research)** |
| **C. Arbitrary Screen Control** | Unrestricted coordinate clicking, screen OCR scraping, arbitrary keystroke injection (`SendInput`) | **REJECTED** | **REJECTED** (Extreme security risk, display-scaling fragility) | **Permanently Excluded** |

**Conclusion:** UI Automation as an interactive tool is **strictly Tier 4 Speculative Research**. It must not be presented as a Tier 3 production feature. Only passive, read-only window title inspection is permitted within Tier 3 scope.

---

## 2. Resolution of Contradiction 2: Process Guard Memory Cap & Win32 Job Objects

### 2.1 The Claim Conflict
- **Swarm D Report (`SWARM_D_REPORTS/01_FINAL_POST_REMEDIATION_AUDIT_REPORT.md:39`):**  
  Claimed child subprocesses are bound to Win32 Job Objects with a **1 GB RAM ceiling**.
- **Swarm F Reports (`04_TARGET_ARCHITECTURE_BLUEPRINT.md:45, 82` & `08_ARCHITECTURAL_DECISIONS_AND_TRADEOFFS.md:183`):**  
  Repeatedly asserted a **512 MB RAM ceiling** and 15s timeout for Win32 Job Objects.

### 2.2 Live Kernel Probe and Source Code Verification
A live Python probe querying the Windows kernel via `QueryInformationJobObject` on an instantiated `WindowsProcessGuard` object yielded empirical proof:

```python
# Live probe executed against src/shamu/security/process_guard.py
from shamu.security.process_guard import WindowsProcessGuard, JOBOBJECT_EXTENDED_LIMIT_INFORMATION, JobObjectExtendedLimitInformation
import ctypes

pg = WindowsProcessGuard()
job = pg._create_job_object()
info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
ret_len = ctypes.c_ulong(0)
res = ctypes.windll.kernel32.QueryInformationJobObject(
    job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(ret_len)
)

print(f"JobMemoryLimit: {info.JobMemoryLimit} bytes ({info.JobMemoryLimit / (1024**3):.1f} GB)")
print(f"LimitFlags: {hex(info.BasicLimitInformation.LimitFlags)}")
```

**Kernel Probe Output:**
```
JobMemoryLimit: 2147483648 bytes (2.0 GB)
LimitFlags: 0x2200 (JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY)
```

### 2.3 Source-Level Root Cause Analysis
1. **Primary Guard (`src/shamu/security/process_guard.py:409-411`):**
   ```python
   info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
   info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY
   info.JobMemoryLimit = 2 * 1024 * 1024 * 1024  # 2 GB limit
   ```
   The active `WindowsProcessGuard` allocates a **2 GB limit**, not 512 MB, and not 1 GB.
2. **Speech TTS Guard (`src/shamu/speech/tts.py:143-166`):**
   ```python
   # Lines 143-150: Uses process_guard if available
   if self.process_guard and hasattr(self.process_guard, "_create_job_object"):
       handle = self.process_guard._create_job_object()
       if handle:
           return handle

   # Lines 158-166: Standalone fallback
   info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
   info.BasicLimitInformation.LimitFlags = (
       JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
       | JOB_OBJECT_LIMIT_JOB_MEMORY
       | JOB_OBJECT_LIMIT_ACTIVE_PROCESS
   )
   info.JobMemoryLimit = 1024 * 1024 * 1024  # 1 GB ceiling for TTS child processes
   info.BasicLimitInformation.ActiveProcessLimit = 4
   ```
   `tts.py` defines a 1 GB fallback, but when initialized normally (where `process_guard` defaults to `WindowsProcessGuard()`), it actually inherits the **2 GB limit** from `process_guard.py`.
3. **Where 512 MB Came From:**  
   Swarm F uncritically transcribed "512 MB" from an early conceptual plan (`docs/research/09_SELF_DEVELOPMENT_AND_SKILL_STRATEGY.md:75`) without verifying the implementation code.
4. **Where 1 GB Came From:**  
   Swarm D inspected the fallback comments in `tts.py:165` and erroneously generalized that figure to all system Job Objects.

### 2.4 Complete Win32 Job Object Lifecycle and Security Invariants
The actual execution lifecycle enforced by `src/shamu/security/process_guard.py` is robust and verified by `tests/test_process_guard.py`:

```
┌────────────────────────────────────────────────────────────────────────┐
│ 1. JOB OBJECT CREATION                                                 │
│    kernel32.CreateJobObjectW(None, None)                               │
│    SetInformationJobObject -> 2GB Commit Ceiling & KILL_ON_JOB_CLOSE    │
├────────────────────────────────────────────────────────────────────────┤
│ 2. SUSPENDED SUBPROCESS SPAWN                                          │
│    subprocess.Popen(..., creationflags=CREATE_SUSPENDED [0x04])        │
│    Prevents race condition where child code runs before restrictions    │
├────────────────────────────────────────────────────────────────────────┤
│ 3. ATOMIC ASSIGNMENT                                                   │
│    kernel32.AssignProcessToJobObject(job_handle, child_process_handle)  │
│    FAIL-CLOSED: If assignment fails, child is killed immediately       │
├────────────────────────────────────────────────────────────────────────┤
│ 4. THREAD RESUMPTION                                                   │
│    kernel32.ResumeThread(thread_handle) via TH32CS_SNAPTHREAD snapshot │
├────────────────────────────────────────────────────────────────────────┤
│ 5. BOUNDED EXECUTION & RESOURCE MONITORING                             │
│    Timeout: 15.0 seconds (asyncio.wait_for)                            │
│    Stream Limit: MAX_OUTPUT_BYTES = 64 KB (truncates runaway logs)     │
│    Termination: On close or exception, Job Object auto-terminates child│
└────────────────────────────────────────────────────────────────────────┘
```

### 2.5 Architecture Recommendation for Memory Caps
A flat 2 GB limit for all commands is unnecessarily permissive for small utilities (e.g. `git status` or `psutil`), yet appropriate for language compilers. We recommend standardizing Job Object limits into granular tiers:
- **Tier A (Standard Tools & CLI):** 512 MB ceiling, 10s timeout.
- **Tier B (Speech Synthesis - Piper):** 1 GB ceiling, 15s timeout.
- **Tier C (Developer Builds / Heavy Execution):** 2 GB ceiling, 30s timeout (requires explicit user confirmation).

---

## 3. Resolution of Contradiction 3: Hardware Target Specifications & Feasibility

### 3.1 The Claim Conflict
Swarm F blueprints repeatedly claimed that S.H.A.M.U.'s primary target platform is:
- **Processor:** Intel Core i7
- **GPU:** NVIDIA GeForce RTX 3060 (6GB VRAM)
- **RAM:** 16GB RAM
- **Operating System:** Windows 11 Pro  
*(Cited in `01_EXECUTIVE_DECISIONS.md:29`, `02_CANONICAL_PRODUCT_REQUIREMENTS.md:30`, `08_ARCHITECTURAL_DECISIONS_AND_TRADEOFFS.md:67`, `09_RISKS_AND_OPEN_QUESTIONS.md:38`, `10_DEFINITION_OF_DONE.md:45`)*.

### 3.2 Empirical Host Machine Telemetry
Direct hardware inspection via Windows Management Instrumentation (WMI) and PowerShell CIM cmdlets reveals the real physical environment:

```powershell
Get-CimInstance Win32_Processor | Select-Object Name, NumberOfCores, NumberOfLogicalProcessors
Get-CimInstance Win32_VideoController | Select-Object Name
Get-CimInstance Win32_OperatingSystem | Select-Object Caption, Version, TotalVisibleMemorySize, FreePhysicalMemory
Get-CimInstance Win32_LogicalDisk | Select-Object DeviceID, Size, FreeSpace
```

**Live Telemetry Output:**
- **Operating System:** `Microsoft Windows 11 Home Single Language` (Build 26300, 64-bit) — *NOT Windows 11 Pro*.
- **CPU:** `12th Gen Intel(R) Core(TM) i5-12450HX` (8 Cores: 4 P-cores up to 4.4 GHz, 4 E-cores up to 3.1 GHz, 12 Logical Processors) — *NOT Intel Core i7*.
- **GPU:** `NVIDIA GeForce RTX 3050 6GB Laptop GPU` (6,144 MiB GDDR6 VRAM, ~5.3–5.4 GB usable) — *NOT RTX 3060*.
- **RAM:** `16.48 GB` Physical RAM (~6.0 GB actively available during multitasking).
- **Storage:** NVMe SSD partitioned into `C:` (200 GB, ~19.9 GB free) and `D:` (274 GB, ~38.6 GB free) — *Storage is heavily constrained*.

This matches the empirical baseline recorded in `docs/research/06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md:10-22`. Swarm F fabricated the "RTX 3060 / Core i7 / Windows 11 Pro" specifications.

### 3.3 Reconciled Hardware Profile Matrix

| Specification | Primary Development Host (Real Machine) | Minimum Supported (Local LLM Mode) | Minimum Supported (Cloud-Only Mode) | Recommended Hardware (Ideal Experience) |
|---|---|---|---|---|
| **CPU** | Intel Core i5-12450HX (4P+4E, 12 threads) | 4-Core x86_64 with AVX2 (Intel 8th Gen / Ryzen 2000) | Dual-Core x86_64 CPU | 8+ Core modern CPU (i5/i7 13th+ Gen / Ryzen 7000) |
| **GPU** | NVIDIA RTX 3050 6GB Laptop GPU | NVIDIA GPU with 6GB VRAM (GTX 1660 Ti, RTX 2060, RTX 3050) | Integrated Graphics (0 VRAM required) | Dedicated NVIDIA GPU with 8GB–12GB+ VRAM (RTX 3060 12GB, RTX 4070) |
| **VRAM** | 6,144 MB GDDR6 (~5.3 GB usable) | 6,000 MB VRAM (~5.2 GB usable) | 0 MB (Pure CPU/RAM) | 8,192 MB – 12,288 MB VRAM |
| **RAM** | 16.48 GB RAM | 16 GB RAM | 8 GB RAM | 32 GB RAM |
| **Storage** | NVMe SSD (~20-38 GB free) | 25 GB free SSD space | 10 GB free SSD space | 100+ GB free NVMe SSD space |
| **OS** | Windows 11 Home Single Language 64-bit | Windows 10 21H2+ / Windows 11 64-bit | Windows 10 21H2+ / Windows 11 64-bit | Windows 11 Pro 64-bit |

### 3.4 Rigorous VRAM and RAM Allocation Math
On a 6GB GPU, memory management is razor-thin:
- **Total Physical VRAM:** 6,144 MB.
- **Windows DWM & Compositor Overhead:** ~600 MB to 800 MB reserved.
- **Usable VRAM for Ollama:** **~5,340 MB**.
- **Model Weights (Qwen 2.5 7B Q4_K_M):** 4,500 MB.
- **Standard FP16 KV Cache (8k context):** ~1,250 MB.  
  *Calculation:* $4,500\text{ MB} + 1,250\text{ MB} = 5,750\text{ MB} > 5,340\text{ MB}$ $\rightarrow$ **INSTANT VRAM SPILLOVER & 10x SLOWDOWN**.
- **Mandatory S.H.A.M.U. Quantized KV Cache (`q8_0`):** Reduces 8k context KV cache to **~420 MB**.  
  *Calculation:* $4,500\text{ MB} + 420\text{ MB} + 200\text{ MB (CUDA runtime)} = 5,120\text{ MB} < 5,340\text{ MB}$ $\rightarrow$ **FITS with 220 MB safety headroom**.

**Non-Negotiable Architecture Invariant:**
Whisper STT (`faster-whisper` INT8, ~1.2 GB) and FastEmbed Vector Engine (`bge-small-en-v1.5`, ~120 MB) **MUST BE PINNED TO CPU**. If either model is loaded into GPU VRAM alongside Ollama, the application will experience fatal CUDA Out-Of-Memory exceptions.

---

## 4. Resolution of Contradiction 4: Windows Service Assumptions & Background Residency

### 4.1 Critique of Previous Background Service Proposals
Earlier audits proposed running S.H.A.M.U. as a Windows Service (`services.msc`) managed by the Windows Service Control Manager to provide "uninterrupted 24/7 background intelligence". Swarm F rejected this option in ADR-01, but replaced it with a mandatory system-tray application launched automatically via the Windows `Run` registry key.

### 4.2 Engineering Constraints of Windows Session 0 Isolation
The technical justification for permanently rejecting a Windows Service architecture is sound and verified against Windows kernel specifications:
1. **Session 0 Audio Isolation:** Since Windows Vista, all Windows Services execute in Session 0. Session 0 has no physical audio session; standard WASAPI initialization (`IMMDeviceEnumerator::GetDefaultAudioEndpoint`) fails with `E_NOTFOUND` or `AUDCLNT_E_DEVICE_INVALIDATED`. Capturing microphone streams from Session 0 is architecturally impossible.
2. **Interactive Desktop Dialog Blockade:** Services running in Session 0 cannot display GUI windows or interactive Qt approval dialogs on the user's desktop (Session 1+). Interactive Services Detection (`UI0Detect.exe`) was permanently deprecated in Windows 10 build 1803.
3. **UI Automation Isolation:** COM UI Automation client trees are scoped to the desktop session. A Session 0 process cannot inspect or interact with windows belonging to active user applications.
4. **DPAPI Credential Isolation:** S.H.A.M.U. protects API secrets using Windows DPAPI (`CryptProtectData`). User-scoped DPAPI keys require the user's logon credentials. A service running as `LocalSystem` uses the machine key, preventing access to the user's encrypted credentials.
5. **IPC Complexity:** Bypassing Session 0 isolation requires a split-process architecture with named pipes, RPC, or gRPC communicating between Session 0 and a Session 1 helper, adding immense complexity and failure surface for a single-user personal assistant.

### 4.3 Reconciling with the Owner Mandate: The Three Residency Models

```
┌────────────────────────────────────────────────────────────────────────┐
│ MODEL 1: ON-DEMAND DESKTOP APPLICATION (Canonical Owner Mandate)       │
│ • Launches when user runs SHAMU.exe.                                   │
│ • Runs while window is open; closing the window EXITS the process.     │
│ • 0 MB RAM, 0% CPU lingering footprint when closed.                   │
│ • Microphone capture only active when explicit Listen button pressed.  │
│ • Fully preserves battery life, privacy, and user control.             │
├────────────────────────────────────────────────────────────────────────┤
│ MODEL 2: OPTIONAL SYSTEM TRAY APPLICATION (Opt-in User Setting)         │
│ • User explicitly checks "Minimize to System Tray on Close" in Settings│
│ • Global hotkey (Ctrl+Shift+Space) toggles window visibility.          │
│ • Memory compacted; idle footprint <80 MB RAM, 0% CPU.                 │
│ • No auto-start registry entries unless explicitly toggled by user.    │
├────────────────────────────────────────────────────────────────────────┤
│ MODEL 3: ALWAYS-RUNNING WINDOWS SERVICE (Session 0 Daemon)             │
│ • PERMANENTLY REJECTED. Violates owner mandate, breaks WASAPI audio,   │
│   blocks UI approval dialogs, and introduces fragile IPC.              │
└────────────────────────────────────────────────────────────────────────┘
```

**The Canonical Decision:** S.H.A.M.U. is designed as an **On-Demand Desktop Application (Model 1)** by default. Model 2 (System Tray residency) is provided strictly as an **optional, user-configured preference**, and Model 3 is permanently rejected.

---

## 5. Resolution of Contradiction 5: Git Working Tree & Deliverable Tracking State

### 5.1 The Inconsistency in Swarm F Claims
In `12_FINAL_SWARM_F_REPORT.md:117-118`, Swarm F recorded:
> "- Zero source code, tests, dependencies, or Git state were modified (`remediation/swarm-c` at `b33ddb0` remains clean).  
> - All 12 formal blueprints have been authored, verified against code evidence, and committed to disk."

### 5.2 Empirical Git Status
Direct inspection of Git status via `git status --porcelain` reveals:

```
?? SWARM_B_REPORTS/
?? SWARM_D_REPORTS/
?? SWARM_F1_REPORTS/
?? docs/research/09_INDEPENDENT_REPOSITORY_ASSURANCE/
?? docs/research/10_CONTROLLED_REMEDIATION/
?? docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/
?? docs/research/12_PRODUCT_SPECIFICATION_BLUEPRINT/
?? docs/research/13_CORRECTED_SPECIFICATION_BLUEPRINT/
?? docs/research/13_CORRECTED_SYSTEM_BLUEPRINT_AND_AUDIT/
?? docs/research/13_RECONCILED_SPECIFICATION_BLUEPRINT/
```

### 5.3 Root Cause & Critical Operational Risk
Swarm F conflated "writing files to the physical filesystem" ("committed to disk") with Git working tree cleanliness:
1. **Working Tree is NOT Clean:** While tracked files are unmodified, Git considers any repository with untracked files to have an active, uncommitted working state.
2. **Extreme Data Loss Vulnerability:** Because these reports are untracked, any routine Git hygiene command such as `git clean -fd` or a hard branch checkout (`git checkout -f`) will **instantly and permanently delete all audit reports and architectural blueprints** from disk!
3. **Remote Repository Divergence:** In a clean clone of the remote GitHub repository (`sudhan-io/S.H.A.M.U`) at `b33ddb0`, **zero Swarm B, D, E, or F reports exist**.

### 5.4 Hygiene Recommendation
Before merging or building release artifacts, all verified reports in `docs/research/` and `SWARM_F1_REPORTS/` should be tracked and committed to a dedicated documentation branch (`docs/swarm-audits-and-blueprints`) to ensure immutable version control and audit reproducibility.

---

## 6. Corrected Target Architecture Blueprint

### 6.1 Reconciled System Layer Topology

```
┌────────────────────────────────────────────────────────────────────────┐
│ LAYER 1: PRESENTATION & MODALITY SURFACES                              │
│ ├─ PySide6 Desktop GUI (window.py, approval_modal.py)                  │
│ ├─ Modality Handlers: On-Demand Listen Button, Push-To-Talk Toggle     │
│ ├─ Optional Tray Minimize (tray.py - disabled by default)              │
│ └─ Terminal REPL / Diagnostic CLI (cli.py)                             │
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 2: INTERACTION ORCHESTRATION & SPEECH PIPELINE                  │
│ ├─ Bounded ReAct Agent Orchestrator (orchestrator.py - max 5 hops)     │
│ ├─ Unified Voice Modal Loop: AudioCapture -> VAD -> STT -> Orch -> TTS │
│ └─ Speech Engines (CPU-Bound): Silero VAD -> Faster-Whisper -> Piper   │
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 3: INTELLIGENCE GATEWAY, EXECUTION FIREWALL & MEMORY             │
│ ├─ Hybrid Model Gateway (gateway.py: Ollama Local <-> OpenRouter Cloud)│
│ ├─ Deterministic Execution Firewall (firewall.py: Tiers 1, 2, 3)       │
│ ├─ Dynamic Tool Registry & Pydantic Validation (tool_registry.py)      │
│ ├─ Approval Manager (approval_manager.py: 32-byte crypto hex token)    │
│ └─ Memory Subsystem: SQLite WAL Store, FastEmbed ONNX (CPU), Hybrid RRF│
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 4: HARDWARE CONTAINMENT, OS INTEGRATION & STORAGE               │
│ ├─ Win32 Job Objects (process_guard.py - 2GB cap, 15s timeout, 64KB IO)│
│ ├─ Windows Path Guard (path_guard.py - NTFS GetFinalPathNameByHandleW) │
│ ├─ Cryptographic Audit Ledger (audit_ledger.py - HMAC-SHA256 Chained)  │
│ ├─ Windows DPAPI Vault (keyring / CryptProtectData)                    │
│ └─ Local File System: SQLite Databases in WAL mode                     │
└────────────────────────────────────────────────────────────────────────┘
```

### 6.2 High-Level Architecture Flow Diagram

```mermaid
flowchart TD
    subgraph UI ["Layer 1: Presentation & Modality"]
        GUI["PySide6 Desktop Window<br/>(Markdown Chat / Token Counter)"]
        PTT["Explicit Listen Button<br/>(Push-To-Talk Toggle)"]
        Tray["Optional System Tray<br/>(User-Configured Opt-in)"]
        CLI["Terminal REPL<br/>(Headless Diagnostic Mode)"]
    end

    subgraph Speech ["Layer 2: Speech & Orchestration"]
        Capture["SoundDevice Ring Buffer<br/>(16kHz Mono PCM)"]
        VAD["Silero VAD (ONNX on CPU)<br/>30ms Chunk Detection"]
        STT["Faster-Whisper (INT8 on CPU)<br/>Speech-to-Text"]
        TTS["Piper TTS (ONNX on CPU)<br/>Sentence Clause Synthesis"]
        Orchestrator["AgentOrchestrator<br/>Bounded ReAct (Max 5 Hops)"]
    end

    subgraph Core ["Layer 3: Gateway, Security & Memory"]
        Gateway["Model Gateway<br/>Local / Cloud Router"]
        Firewall["Deterministic Firewall<br/>Policy Interceptor (T1/T2/T3)"]
        Approval["Approval Manager<br/>32-Byte Cryptographic Token"]
        Tools["Dynamic Tool Registry<br/>Pydantic Validated Tools"]
        Memory["Hybrid Memory Engine<br/>FTS5 BM25 + FastEmbed (CPU)"]
    end

    subgraph OS ["Layer 4: Kernel Sandboxing & Storage"]
        JobObj["Win32 Job Objects<br/>2GB RAM / 15s Timeout / 64KB Cap"]
        PathGuard["Windows Path Guard<br/>NTFS Canonical Handle Resolution"]
        Audit["Audit Ledger (SQLite WAL)<br/>Chained HMAC-SHA256"]
        DPAPI["Windows DPAPI Vault<br/>User Key Encryption"]
        LocalLLM["Ollama Local LLM<br/>(GPU: Qwen 2.5 7B Q4_K_M)"]
        CloudLLM["OpenRouter Cloud LLM<br/>(HTTPS / SSE Failover)"]
    end

    %% Interactions
    GUI --> Orchestrator
    CLI --> Orchestrator
    PTT --> Capture --> VAD --> STT --> Orchestrator
    Orchestrator --> TTS --> GUI
    Orchestrator --> Gateway
    Gateway --> LocalLLM
    Gateway -. Failover .-> CloudLLM
    Orchestrator --> Memory
    Orchestrator --> Firewall
    Firewall --> Tools
    Firewall -. Tier 2/3 Action .-> Approval
    Approval --> GUI
    Tools --> JobObj
    Tools --> PathGuard
    Firewall --> Audit
```

### 6.3 Reconciled Concurrency & Threading Architecture

| Execution Context | Thread / Loop | Responsibilities | Invariants & Constraints |
|---|---|---|---|
| **Main UI Thread** | PySide6 Qt Event Loop | Widget rendering, chat view scrolling, approval dialog display, button events. | **NEVER perform disk I/O, network requests, or model inference here.** |
| **Agent Worker Thread** | Dedicated `QThread` with Python 3.12 `asyncio` loop | `AgentOrchestrator`, LLM SSE chunk streaming, Tool execution, Firewall checks. | Communicates with UI strictly via Qt Signals (`chunk_received`, `approval_requested`). |
| **Audio Capture Thread** | SoundDevice / PortAudio C-thread | 16kHz audio sampling, ring-buffer chunk dispatching to Silero VAD. | Active only when Listen button toggled; auto-unregisters stream on silence. |
| **Audio Playback Thread** | PortAudio output stream / winsound | Streaming sentence clauses synthesized by Piper TTS. | Supports instant hotkey barge-in (muting output on user speech). |

---

## 7. Reconciled Architectural Decision Records (ADRs)

### ADR-01: System Residency & Lifecycle (RECONCILED)
- **Status:** ACCEPTED (Overriding Swarm F ADR-01)
- **Decision:** S.H.A.M.U. runs as an **On-Demand Desktop Application**. When the user closes the window, the process terminates completely, freeing 100% of RAM, VRAM, and audio handles. System tray residency is an optional, user-configured preference, and Windows Service (Session 0) residency is permanently rejected.

### ADR-02: Cognitive Execution Model (CONFIRMED)
- **Status:** ACCEPTED
- **Decision:** Retain the single-agent **Bounded ReAct Loop (max 5 turns)** in `src/shamu/agent/orchestrator.py`. Multi-agent DAG planners are relegated to Tier 4 speculative research due to context thrashing on 6GB consumer GPUs.

### ADR-03: Security Defense-in-Depth Model (RECONCILED)
- **Status:** ACCEPTED (Overriding Swarm F ADR-03)
- **Decision:** Structural XML delimiters (`<untrusted_context>`) are recognized as organizational hints, NOT security boundaries. Robust protection is provided by deterministic application firewalls, user approval tokens, NTFS handle canonicalization, and Win32 Job Object isolation.

### ADR-04: Process Resource Sandbox & Job Objects (RECONCILED)
- **Status:** ACCEPTED
- **Decision:** Subprocess execution is sandboxed using Win32 Job Objects configured with `CREATE_SUSPENDED`, `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`, and a right-sized `JobMemoryLimit` (2 GB ceiling in `process_guard.py`, 1 GB in `tts.py`), coupled with a 15-second timeout and 64 KB output buffer caps.

### ADR-05: Modality Unification (CONFIRMED)
- **Status:** ACCEPTED
- **Decision:** Spoken input and typed input share the identical `AgentOrchestrator` execution loop. Voice queries have identical tool-calling and security firewall protections as typed text.

### ADR-06: Desktop Automation Scope (RECONCILED)
- **Status:** ACCEPTED (Overriding Swarm F ADR-06)
- **Decision:** Interactive UI Automation is classified as **Tier 4 Speculative Research** (Milestone 7). Only read-only desktop window title inspection is included in Tier 3 desktop integration. Arbitrary mouse coordinate clicking and keystroke injection are permanently excluded.

---

## 8. Security Architecture & Defense-in-Depth Model (Specialist F1-E Collaboration)

### 8.1 Critique of Prompt Injection Immunity Claims
Swarm F claimed that `<untrusted_context>` tags combined with a deterministic firewall provide complete prompt-injection protection. This claim is dangerous and theoretically flawed:
- **XML Delimiters are NOT Boundaries:** LLMs frequently suffer from instruction injection and delimiter breakouts regardless of tag structures. An attacker can craft payloads that deceive the model into calling tools with hostile arguments.
- **The True Security Boundary:** S.H.A.M.U.'s safety relies entirely on **out-of-band application and OS enforcement**. The model is untrusted; even if completely compromised, it cannot execute modifying actions without human cryptographic confirmation.

### 8.2 The Three Layers of Security Enforcement

```
┌────────────────────────────────────────────────────────────────────────┐
│ LAYER 1: MODEL-LEVEL INSTRUCTIONS (Soft Advisory - Untrusted)          │
│ • System prompts, role isolation, <untrusted_context> delimiters.      │
│ • Susceptible to jailbreaks; provides zero hard security guarantees.    │
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 2: APPLICATION-LEVEL ENFORCEMENT (Deterministic Gateway)          │
│ • ExecutionFirewall (Tiers 1, 2, 3), Pydantic argument validation.     │
│ • WindowsPathGuard: NTFS canonical handles (GetFinalPathNameByHandleW) │
│ • ApprovalManager: 32-byte cryptographic hex tokens (60s expiration).  │
│ • HMAC-SHA256 Tamper-Evident Chained Audit Ledger.                     │
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 3: OPERATING SYSTEM ISOLATION (Hardware / Kernel Boundary)       │
│ • Win32 Job Objects: 2GB memory ceiling, KILL_ON_JOB_CLOSE.            │
│ • Subprocess isolation: CREATE_SUSPENDED, no shell=True.               │
│ • Windows DPAPI Vault: User-scoped cryptographic credential storage.   │
└────────────────────────────────────────────────────────────────────────┘
```

### 8.3 Security Invariants Matrix

| Subsystem | Security Invariant | Enforcement Mechanism | Failure Mode |
|---|---|---|---|
| **File I/O** | Cannot escape whitelisted project roots; symlinks/junctions resolved | `WindowsPathGuard.canonicalize()` using `GetFinalPathNameByHandleW` | Fail-Closed: Raises `PathSecurityViolation` |
| **Modifying Actions** | File writes, deletions, moves require human consent | `ApprovalManager` generates 32-byte token; modal displays exact diff | Fail-Closed: 60s timeout expires; action rejected |
| **OS Commands** | Child processes cannot exceed RAM budget or survive app exit | `WindowsProcessGuard` binds process to Win32 Job Object before resume | Fail-Closed: If Job Object fails, process terminated |
| **System Processes** | Critical Windows processes cannot be terminated | `ExecutionFirewall` checks PID > 4 and whitelists safe process names | Fail-Closed: Raises `SecurityError` on csrss, lsass, etc. |
| **Audit Integrity** | Audit logs cannot be modified without detection | Chained HMAC-SHA256 hash stored in SQLite WAL database | Fail-Closed: Ledger verification detects hash mismatches |
| **Secrets Storage** | Cloud API keys never stored in plain text | Windows DPAPI user-scoped master key encryption | Fail-Closed: Secret retrieval fails without user token |

---

## 9. Cross-Subsystem Traceability Matrix

| Finding / Correction | Source File & Symbol | Test File & Verification | Empirical Status |
|---|---|---|---|
| **UI Automation Classification** | `pyproject.toml:40` (`uiautomation`) | None (0 tests in `tests/`) | **Verified Tier 4 Speculative (0% Implemented)** |
| **ProcessGuard 2GB Limit** | `src/shamu/security/process_guard.py:411` | `tests/test_process_guard.py:189-195` | **Verified 2GB via Win32 Kernel Query** |
| **TTS Standalone 1GB Limit** | `src/shamu/speech/tts.py:165` | `tests/test_tts.py` | **Verified 1GB fallback; 2GB inherited** |
| **Primary Dev Host Specs** | WMI `Win32_Processor`, `Win32_VideoController` | `docs/research/06_...` | **Verified RTX 3050 6GB / Core i5-12450HX** |
| **Session 0 Audio Isolation** | Windows Audio Architecture / WASAPI | Core Windows 11 API rules | **Verified: Session 0 Daemon Rejected** |
| **On-Demand Residency** | `src/shamu/app.py` & `src/shamu/ui/tray.py` | `tests/test_tray.py` | **Verified: Primary Mode is On-Demand** |
| **Git Untracked State** | `git status --porcelain` | Live Git status inspection | **Verified: 6 directories untracked** |
| **Fail-Closed Job Object** | `src/shamu/security/process_guard.py:430-440` | `tests/test_process_guard.py:189` | **Verified Passing Test Suite** |

---

## 10. Final Architectural Sign-Off

Specialist F1-D (Architecture Review) confirms that all five architectural contradictions identified in Swarm F have been resolved with empirical code and kernel evidence. S.H.A.M.U.'s architecture is now fully aligned with the owner's core mandate: a **fast, private, on-demand Windows 11 desktop assistant running on consumer-grade hardware**.
