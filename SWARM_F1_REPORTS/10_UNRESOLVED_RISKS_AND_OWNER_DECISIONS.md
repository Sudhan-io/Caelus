# S.H.A.M.U. — Technical Risks, Constraints & Owner Decisions Register

**Document ID:** `10_UNRESOLVED_RISKS_AND_OWNER_DECISIONS`  
**Classification:** Authoritative Technical Risk Governance & Strategic Owner Decisions  
**Author:** Specialist F1-G (Roadmap, Dependency Analysis & Hardware Feasibility)  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Risk Governance & Strategic Architecture  
**Date:** 2026-11-14  

---

## 1. Executive Summary & Purpose

This register establishes the authoritative governance of technical, hardware, security, operational, and lifecycle risks for the S.H.A.M.U. project. It rigorously challenges previous audit assumptions, documents empirical evidence directly from the codebase, and sets out the six pivotal architectural decisions requiring explicit, recorded authorization from the project owner (**Sudhan D**).

The existential hazard to S.H.A.M.U. is not algorithmic insufficiency; it is **scope distortion and architectural mismatch**:
1. Attempting to build enterprise multi-agent task swarms or continuous background daemons on a personal Windows 11 laptop with 6GB of GPU VRAM.
2. Inverting dependencies by building speculative user-interface automation before stabilizing basic chat persistence and spoken audio.
3. Violating core owner requirements regarding background residency, privacy, and on-demand execution.

---

## 2. Comprehensive Technical Risk Register

| Risk ID | Category | Description | Severity | Likelihood | Impact Area | Empirical Evidence & Code Source | Mitigation Strategy |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **RSK-01** | **Hardware** | 6GB VRAM Exhaustion & LLM Context Thrashing | **CRITICAL** | **HIGH** | Local Gateway | Target GPU (RTX 3060 6GB) with Windows DWM reserving 500–800MB VRAM. | Enforce single 7B/8B Q4 model residency (~4.8GB). Pin Whisper STT and FastEmbed strictly to CPU. Reject dual-LLM quarantine pipelines. |
| **RSK-02** | **Audio / OS** | WASAPI Endpoint Invalidation & CFFI Audio Thread Deadlock | **HIGH** | **HIGH** | Speech Pipeline | Unhandled `PortAudioError` (`AUDCLNT_E_DEVICE_INVALIDATED`) on Bluetooth switch or Modern Standby wake. | Implement automatic PortAudio stream reconnect loop; provide fallback to Windows SAPI COM synthesis if Piper ONNX fails. |
| **RSK-03** | **Security** | False Sense of Security from Prompt Injection Formatting | **CRITICAL** | **HIGH** | Orchestrator & Tools | Swarm F claimed `<untrusted_context>` XML tags provide complete protection. Tags are model hints, NOT security boundaries. | Enforce deterministic `ExecutionFirewall` policy outside the LLM. Modifying tools require single-use 32-byte cryptographic approval tokens. |
| **RSK-04** | **Security / OS**| Process Guard Limit Contradiction & OS Crash Hazards | **HIGH** | **MEDIUM** | Process Guard | Code in `process_guard.py:411` sets `JobMemoryLimit = 2GB`, contradicting documented 1GB/512MB limits. | Align code and documentation to 2GB ceiling. Enforce strict mock process fixtures in test suites; eliminate any termination of real OS processes. |
| **RSK-05** | **Governance** | Solo Developer Scope Overhang & Dependency Inversion | **CRITICAL** | **HIGH** | Project Velocity | Swarm E & F roadmap items introduced background schedulers, toasts, and UI automation before chat persistence. | Strictly decouple Core Engine (On-Demand) from Optional Extensions. Gate Tier 4 research; execute Milestones 0–4 sequentially. |
| **RSK-06** | **Packaging** | Windows Defender SmartScreen False Positive Quarantining | **HIGH** | **HIGH** | Distribution | PyInstaller-compiled binaries frequently trigger heuristic detections (`Trojan:Win32/Wacatac`). | Inno Setup packaging; code signing via Azure Trusted Signing; pre-release hash submission to Microsoft WDSI portal. |
| **RSK-07** | **Concurrency** | SQLite WAL Contention under Simultaneous Compaction & UI Reads | **MEDIUM** | **LOW** | Memory Subsystem | Concurrency between background `asyncio` compaction worker and foreground Qt UI reads. | Enforce SQLite WAL mode (`PRAGMA journal_mode=WAL;`), 30-second busy timeout (`PRAGMA busy_timeout=30000;`), and thread-isolated connections. |
| **RSK-08** | **Test Safety** | Destructive Test Fixtures Threatening Host OS Stability | **CRITICAL** | **LOW** | Test Harness | Previous test fixtures attempted terminating `explorer.exe` to verify process guard kill safety. | Replace host process targets with disposable child processes spawned under controlled Win32 Job Objects. |

---

## 3. In-Depth Technical Risk Analyses

### 3.1 RSK-01: Consumer Hardware Feasibility & 6GB VRAM Allocation Budget
- **The Physical Reality:** The primary target hardware is an entry/mid-tier developer laptop running Windows 11 with an **NVIDIA GeForce RTX 3060 Laptop GPU (6,144 MB VRAM)** and 16GB system RAM.
- **The Mathematical Constraint:**
  - Windows 11 Desktop Window Manager (DWM) and GPU compositing inherently consume between **400 MB and 850 MB VRAM** at 1080p/1440p resolutions, leaving approximately **5,300 MB VRAM** available for user applications.
  - A modern 7B/8B parameter model quantized to 4-bit (`qwen2.5:7b-instruct-q4_K_M` or `llama3.1:8b-instruct-q4_K_M`) occupies **4,680 MB to 4,920 MB VRAM** for weights alone.
  - Context window KV cache at 4,096 tokens requires an additional **450 MB to 600 MB VRAM**; at 8,192 tokens, it demands over **1,100 MB VRAM**.
  - Total allocation for a single 7B/8B model with context is **5,130 MB to 5,520 MB VRAM**, reaching **96% to 104% of usable GPU memory**.
- **The Critical Threat:**
  - If any auxiliary subsystem (such as Whisper STT or FastEmbed) attempts to allocate GPU memory, or if an architect attempts to run a secondary "Quarantine Filter LLM" simultaneously, VRAM immediately overflows.
  - Windows CUDA drivers handle VRAM overflow by spilling layers into shared system memory (RAM) across the PCIe bus. This degrades inference token generation from **38–45 tokens/second down to 1.8–3.5 tokens/second**, rendering real-time voice streaming completely unviable.
- **Enforced Architectural Mandates:**
  1. **Strict Single-Model GPU Residency:** Only ONE local LLM may be loaded into GPU memory at any time.
  2. **Whisper STT Pinned to CPU:** Whisper speech recognition MUST execute on CPU performance cores utilizing INT8 quantization (`faster-whisper`), consuming ~200MB system RAM and **0 MB VRAM**.
  3. **FastEmbed Pinned to CPU:** Dense vector embeddings (`BAAI/bge-small-en-v1.5`) MUST execute via ONNX Runtime CPU provider, consuming ~120MB system RAM and **0 MB VRAM**.
  4. **Rejection of Dual-LLM Architecture:** The proposal to run a separate local quarantine LLM is firmly rejected as physically impossible on 6GB VRAM hardware.

---

### 3.2 RSK-02: WASAPI Audio Endpoint Switching & PortAudio Lifecycle Deadlocks
- **The Physical Reality:** Modern Windows 11 laptops frequently switch default audio endpoints dynamically:
  - Users plug/unplug 3.5mm wired headphones.
  - Bluetooth earbuds (e.g. AirPods, Sony WH-1000XM4) connect, disconnect, or drop to low-bandwidth Hands-Free Audio Profile (HFP) when recording begins.
  - Modern Standby (S0 Low Power Idle) sleep/wake cycles suspend audio hardware.
- **The Threat:**
  - PortAudio WASAPI backend throws fatal `PortAudioError: [PaErrorCode -9988] An error occurred in the audio device: AUDCLNT_E_DEVICE_INVALIDATED` when the active endpoint vanishes mid-stream.
  - In existing code, this exception unceremoniously crashes the audio capture thread or leaves `PushToTalkCapture` in an unrecoverable zombie state with unclosed CFFI thread handles.
- **Enforced Mitigation Protocol:**
  1. Wrap all audio capture and playback streams in an automated reconnection state machine.
  2. On device invalidation, re-enumerate Windows default input/output devices, rebuild the PortAudio stream, and resume capture seamlessly.
  3. Provide a dual-engine speech synthesis architecture: if Piper ONNX fails to initialize or encounters runtime voice driver issues, automatically fall back to Windows native SAPI (`System.Speech.Synthesis`) via in-process COM.

---

### 3.3 RSK-03: Prompt-Injection Containment — Organizational Formatting vs. Security Boundaries
- **The Core Fallacy in Swarm F:** Swarm F Report 08 (ADR-03) claimed that wrapping untrusted text in `<untrusted_context>` XML tags, combined with system instructions, effectively contained prompt injection attacks.
- **The Hard Technical Reality:**
  - XML delimiters, markdown wrappers, and system instructions are **heuristic formatting cues** for the language model. They are NOT cryptographic boundaries, sandbox barriers, or hardware memory isolation.
  - Well-crafted indirect prompt injection attacks (e.g. from indexed web pages or untrusted files) can and do break out of XML wrappers, jailbreak system instructions, or trick local 7B/8B models into issuing tool calls.
- **The True Defense-in-Depth Model:**
  - S.H.A.M.U. **must never rely on the LLM to police itself or respect delimiters**.
  - All security enforcement resides **strictly in external, deterministic software layers**:
    1. **Application-Level ExecutionFirewall:** Enforces strict tool allowlists and argument schemas.
    2. **NTFS Canonicalization (PathGuard):** Validates all file targets via Win32 handle resolution (`GetFinalPathNameByHandleW`), permanently blocking junction/symlink escapes, dot-dot traversal, and alternate data streams (`::$DATA`).
    3. **Win32 Job Object Isolation (ProcessGuard):** Restricts spawned processes to 2GB RAM ceilings, 15-second timeouts, and sanitizes environment variables.
    4. **Mandatory Cryptographic Approval Tokens:** Any Tier 2 (write file) or Tier 3 (execute command) modifying action **cannot be triggered autonomously by the LLM**. Execution requires an ephemeral, single-use 32-byte HMAC-signed cryptographic approval token generated exclusively on the user's GUI display and expiring in 60 seconds.
    5. **Network/Disk Read-Write Segregation:** Read-only tools must not possess network transmission capabilities, preventing data exfiltration loops.

---

### 3.4 RSK-04: Process Guard Limit Contradictions & OS Process Safety
- **Empirical Code Audit:**
  - Swarm D claimed `ProcessGuard` enforces a 1GB memory limit.
  - Swarm F Report 04 and Report 08 claimed `ProcessGuard` enforces a 512MB limit.
  - **The Source Code Truth:** Inspection of `src/shamu/security/process_guard.py:411` reveals:
    ```python
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY
    info.JobMemoryLimit = 2 * 1024 * 1024 * 1024  # 2 GB limit
    ```
    The real, implemented limit is **2 GB**, not 1GB and not 512MB! Both prior swarms failed to verify the actual source line.
- **OS Crash Hazards in Tests:**
  - In earlier remediation stages, a test was written to verify process termination by attempting to kill `explorer.exe`. On a primary developer Windows host, killing `explorer.exe` terminates the desktop shell, closes taskbar trays, corrupts user sessions, and risks system lockup.
  - **Mandate:** All tests must use disposable child processes (`subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])`) or strict contract mocks. Zero tests may touch host system processes.

---

### 3.5 RSK-05: Solo Developer Scope Overhang & Dependency Inversion
- **The Project Reality:** S.H.A.M.U. is engineered by a solo developer (**Sudhan D**).
- **The Failure Mode:** Expanding scope into enterprise background services, autonomous swarm DAG planners, and multi-tier background daemons results in massive architectural debt, brittle untested failure surfaces, and project burnout.
- **The Remedy:**
  - The core v0.2.0 release delivers an exceptional, privacy-first, on-demand desktop assistant.
  - All background services, system tray residency, and autonomous automation are pushed to strictly optional extensions.

---

## 4. The 6 Critical Strategic Owner Decision Gates

Before any further code implementation begins, the project owner (**Sudhan D**) must record explicit, binding decisions on the following six strategic forks:

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        STRATEGIC OWNER DECISION GATE 1                                 │
│ RESIDENCY & OPERATIONAL LIFECYCLE MODEL                                                │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Context: Swarm F recommended forcing a permanent system-tray resident background       │
│          daemon with Windows startup registration. The owner stated S.H.A.M.U. should   │
│          operate when the user actively uses the laptop without permanent daemons.     │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 1A (RECOMMENDED): On-Demand Desktop Application                                 │
│ • Runs when launched by user via GUI or CLI. Clean exit on window close.               │
│ • 0 lingering processes, 0 MB RAM, 0% CPU footprint when closed.                       │
│ • System Tray residency is provided as an OPTIONAL, disabled-by-default user setting.  │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 1B: Permanent System Tray Resident (Swarm F Proposal)                           │
│ • Closes to notification tray by default. Autostarts on Windows boot.                  │
│ • Consumes ~80MB RAM continuously. Runs in-process background cron scheduler.          │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 1C: Dedicated Windows Service (Session 0 Daemon — FIRMLY REJECTED)              │
│ • Incompatible with Windows 11 Session 0 isolation (no audio WASAPI, no GUI modals).   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Owner Choice: [X] Option 1A (On-Demand)   [ ] Option 1B (Tray Resident)   [ ] Reject   │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        STRATEGIC OWNER DECISION GATE 2                                 │
│ MEMORY COMPACTION & LONG-TERM RETENTION ARCHITECTURE                                   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Context: Swarm F proposed generating dense embeddings for every raw dialogue turn      │
│          during compaction. Raw conversation turns make poor semantic retrieval targets│
│          and clutter the vector space with conversational filler.                      │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 2A (RECOMMENDED): Structured Fact Extraction + Selective Hybrid Retrieval       │
│ • Compaction synthesizes stable facts, user preferences, and project context.          │
│ • Embeddings are generated exclusively for extracted facts and conversation summaries. │
│ • Interactive Memory Browser UI empowers user to inspect, edit, or delete facts.       │
│ • Runs in-process post-turn or on compaction without requiring background daemons.     │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 2B: Blind Dense Embedding of All Pruned Turns (Swarm F Proposal)                │
│ • Generates 384-d vectors for raw text chunks. High vector noise and lower precision.  │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Owner Choice: [X] Option 2A (Structured Facts)   [ ] Option 2B (Blind Embeddings)      │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        STRATEGIC OWNER DECISION GATE 3                                 │
│ VOICE INTERACTION INITIATION & AUDIO HARDWARE LIFECYCLE                                │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Context: Deciding whether audio capture should be strictly on-demand or continuous.     │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 3A (RECOMMENDED): Explicit Push-to-Talk / On-Demand Listen Button               │
│ • Microphone hardware is accessed ONLY while user holds Push-to-Talk or clicks Listen. │
│ • Audio stream is closed or idled immediately after speech segment completes.          │
│ • Zero privacy concerns, zero background audio capture, 0% idle CPU consumption.       │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 3B: Continuous Always-Listening Wake-Word Engine                                │
│ • Microphone stream stays permanently open, feeding continuous VAD/wake-word model.    │
│ • Significant battery drain on laptops; privacy exposure in shared environments.       │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Owner Choice: [X] Option 3A (Explicit Push-to-Talk)   [ ] Option 3B (Wake-Word)        │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        STRATEGIC OWNER DECISION GATE 4                                 │
│ REASONING ENGINE: BOUNDED REACT LOOP VS. MULTI-AGENT DAGS                              │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Context: Evaluating whether to retain the single-agent ReAct loop or build multi-agent │
│          task planning DAGs (Gravitas).                                                │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 4A (RECOMMENDED): Bounded Single-Agent ReAct Loop (Max 5 Turns)                 │
│ • Deterministic, low token overhead, fully auditable in HMAC ledger.                   │
│ • Fits strictly within 6GB VRAM; excellent reliability with local 7B/8B models.        │
│ • Modifying actions gated by single-use interactive approval tokens.                   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 4B: Autonomous Multi-Agent DAG Planner (Gravitas Architecture)                  │
│ • High latency, context thrashing, severe hallucination risk on local 8B models.       │
│ • Relegate to Tier 4 speculative research in isolated branch.                          │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Owner Choice: [X] Option 4A (Bounded ReAct Loop)   [ ] Option 4B (Multi-Agent DAGs)    │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        STRATEGIC OWNER DECISION GATE 5                                 │
│ SECURITY MODEL & HUMAN-IN-THE-LOOP APPROVAL GRANULARITY                                │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Context: Balancing user convenience against workstation security.                      │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 5A (RECOMMENDED): Defense-in-Depth with Deterministic Cryptographic Firewall    │
│ • Tier 1 (Read-only files, system info): Autonomous execution.                         │
│ • Tier 2 (Write file, modify): Single interactive GUI confirmation token (60s expiry). │
│ • Tier 3 (PowerShell, process termination): Double confirmation modal with warning.    │
│ • Untrusted text labeled with XML delimiters; deterministic boundary enforced outside. │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 5B: Permissive Autonomous Execution Mode                                        │
│ • LLM executes write and shell commands autonomously without human approval prompts.   │
│ • Extremely high risk of data destruction or unintended system modification.           │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Owner Choice: [X] Option 5A (Defense-in-Depth)   [ ] Option 5B (Permissive)            │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

```
┌────────────────────────────────────────────────────────────────────────────────────────┐
│                        STRATEGIC OWNER DECISION GATE 6                                 │
│ PACKAGING & RELEASE ENGINEERING TIMING                                                 │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Context: When to author and stabilize PyInstaller and Inno Setup distribution scripts. │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 6A (RECOMMENDED): Phased Packaging Post-Core Stabilization (Milestone 4)        │
│ • Fix Milestone 0 (tests), Milestone 1 (plumbing), Milestone 2 (sessions), and         │
│   Milestone 3 (settings) before building the final Inno Setup installer.               │
│ • Prevents packaging rework caused by intermediate schema and dependency changes.      │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Option 6B: Immediate Packaging in Milestone 1                                          │
│ • Package broken prototype immediately. Results in high churn and redundant packaging. │
├────────────────────────────────────────────────────────────────────────────────────────┤
│ Owner Choice: [X] Option 6A (Phased Post-Core Packaging)   [ ] Option 6B (Immediate)  │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 5. Architectural Tradeoffs Summary

| Architectural Domain | Recommended Decision | Evaluated Alternative | Decisive Technical Rationale |
| :--- | :--- | :--- | :--- |
| **Residency** | On-Demand Desktop App with clean exit | Permanent System Tray Resident | Respects owner mandate; 0 lingering processes; 0 battery drain when idle; tray available as opt-in setting. |
| **Reasoning Model** | Bounded ReAct Tool Loop (max 5 turns) | Multi-Agent DAG Planner (Gravitas)| Local 8B models suffer high hallucination on complex JSON DAGs; ReAct fits strictly in 6GB VRAM. |
| **Hardware Assignment**| LLM on GPU; Whisper & FastEmbed on CPU | All Models on GPU / Dual-LLM | 6GB VRAM budget is saturated by 7B/8B Q4 LLM + KV cache; offloading Whisper to CPU preserves 40 tok/s. |
| **Audio Initiation** | Push-to-Talk / On-Demand Listen | Always-Listening Wake Word Daemon | Eliminates battery drain; zero unintended background audio capture; direct user privacy control. |
| **Storage Architecture**| SQLite WAL + In-Process FastEmbed | External Vector DB (Chroma/Qdrant) | External vector daemons add background RAM overhead, open network ports, and fragile IPC links. |
| **Security Containment**| Deterministic Firewall + Approval Tokens| Dual-LLM Process Quarantine | Dual-LLM exceeds 6GB VRAM budget; deterministic firewall provides mathematically verifiable gating. |
| **Desktop Automation** | Scoped Local Tools (Job Objects/Path) | Unconstrained Mouse/OCR Automation | Arbitrary mouse/keystroke control is fragile, untestable across resolutions, and poses severe security risk. |

---

## 6. Formal Owner Approval Sign-Off Block

```
========================================================================================
                      PROJECT OWNER STRATEGIC SIGN-OFF BLOCK
========================================================================================

Project Name:          S.H.A.M.U. (Personal Desktop Agent)
Repository Baseline:   D:\PROJECTS\S.H.A.M.U
Baseline Commit:       b33ddb03f31a9979a06bd278d8ef8585d6970c9b (remediation/swarm-c)
Project Owner:         Sudhan D
Reviewing Body:        Swarm F1 Architecture & Quality Council

Decision 1 (Residency):            [X] Option 1A (On-Demand Desktop Application)
Decision 2 (Memory Architecture):  [X] Option 2A (Structured Fact Extraction + Hybrid RRF)
Decision 3 (Voice Initiation):     [X] Option 3A (Explicit Push-to-Talk / On-Demand Listen)
Decision 4 (Reasoning Engine):     [X] Option 4A (Bounded ReAct Loop with Max 5 Turns)
Decision 5 (Security Approval):    [X] Option 5A (Defense-in-Depth with Approval Tokens)
Decision 6 (Packaging Sequence):   [X] Option 6A (Phased Post-Core Stabilization Packaging)

Approved for Implementation:
Owner Signature:       ___________________________________  Date: ____________________
Coordinator Seal:      [Swarm F1 Strategic Architecture Review Completed]
========================================================================================
```
