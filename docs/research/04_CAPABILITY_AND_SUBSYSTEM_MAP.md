# S.H.A.M.U. — Deliverable 4: Capability and Subsystem Map

> **Document:** `docs/research/04_CAPABILITY_AND_SUBSYSTEM_MAP.md`  
> **Project:** S.H.A.M.U. (Personal AI Desktop Assistant)  
> **Status:** Architecture Specification Complete  
> **Date:** October 30, 2026

---

## 1. Capability Taxonomy & Architecture Tiers

To prevent architectural bloat and maintain a modular, testable system, S.H.A.M.U. categorizes all target capabilities into three distinct architectural tiers:

1. **Tier 1: Native Subsystems (Core):** High-speed, low-latency foundational services that run in-process or via tightly coupled C++/Python modules. They are non-negotiable for system operation.
2. **Tier 2: Plugin / Tool Ecosystem (MCP Servers):** Modular, typed capabilities that execute through standardized Model Context Protocol (MCP) interfaces or sandboxed Python plugins. They can be mounted, unmounted, or updated dynamically without touching the core runtime.
3. **Tier 3: Delegated Subagents (Cognitive Roles):** Specialized autonomous agent personas derived from the Gravitas architecture that handle multi-step planning, exploratory research, deep verification, and code generation.

```mermaid
graph TD
    User([User Voice / Text Hotkey]) --> Core[Native Subsystems: Tier 1 Core]
    
    subgraph Tier1 ["Tier 1: Native Subsystems (In-Process / High-Speed)"]
        Core --> Shell[PySide6 UI & System Tray]
        Core --> Audio[Audio Capture, VAD & INT8 Speech Engine]
        Core --> SecGate[3-Tier Deterministic Security Firewall]
        Core --> Router[Model Gateway: Ollama / OpenRouter]
        Core --> MemDB[SQLite FTS5 + BM25 Local Store]
    end

    subgraph Tier2 ["Tier 2: Modular Plugins & MCP Tools"]
        Core --> MCPManager[MCP & Tool Manager]
        MCPManager --> UIA[Windows UI Automation Tool]
        MCPManager --> CDP[Chrome DevTools Protocol Browser Tool]
        MCPManager --> SysCtrl[OS Volume, Screenshot, App Launcher]
        MCPManager --> FileIO[Scoped File Operations Tool]
    end

    subgraph Tier3 ["Tier 3: Gravitas Delegated Subagents"]
        Core --> Gravitas[Gravitas Reliability Runtime]
        Gravitas --> Coord[Coordinator Subagent]
        Gravitas --> Planner[Plan Subagent]
        Gravitas --> Explorer[Explore / Recon Subagent]
        Gravitas --> Verifier[Verify Subagent]
    end
```

---

## 2. Detailed Capability Breakdown by Tier

### Tier 1: Native Core Subsystems

| Capability | Module Path | Implementation Technology | Resource Footprint | Failure Mode & Recovery |
|---|---|---|---|---|
| **Desktop UI Shell** | `src/shamu/ui/` | PySide6 (Qt6), DWM Windows integration | ~80 MB RAM, 60 FPS | Restarts automatically via watchdog if UI crashes. |
| **System Tray & Hotkeys** | `src/shamu/ui/tray.py` | PySide6 `QSystemTrayIcon` + Win32 `RegisterHotKey` | ~5 MB RAM | Global hook re-registers on Windows shell restart. |
| **Push-to-Talk Capture** | `src/shamu/speech/audio_capture.py` | `sounddevice` (16 kHz, 16-bit PCM, ring buffer) | < 15 MB RAM, 0% CPU idle | Audio buffer drops stale packets; never blocks. |
| **Voice Activity Detection**| `src/shamu/speech/vad.py` | Silero VAD v5 (ONNX Runtime CPU) | ~60 MB RAM, < 1% CPU | Dynamic padding (200ms pre, 350ms post) prevents clipping. |
| **Speech-to-Text (STT)** | `src/shamu/speech/stt.py` | `faster-whisper` `large-v3-turbo` (INT8 P-Core) | ~1.2 GB RAM (CPU), 0 MB VRAM | Retries with relaxed beam search; falls back to `base.en`. |
| **Dynamic Context Biasing**| `src/shamu/speech/lexicon.py` | 224-token `initial_prompt` context generator | < 1 MB RAM | Falls back to empty prompt if context build times out. |
| **Text-to-Speech (TTS)** | `src/shamu/speech/tts.py` | Piper TTS (ONNX INT8) + SAPI5 fallback | ~120 MB RAM, sub-50ms RTF | Seamlessly falls back to Windows SAPI5 if Piper fails. |
| **Sentence-Chunk Streaming**| `src/shamu/speech/sentence_splitter.py`| Regex clause boundary detector | < 1 MB RAM | Flushes partial buffer immediately on conversation end. |
| **Model Gateway & Router** | `src/shamu/gateway/router.py` | Asynchronous HTTP client to Ollama / OpenRouter | < 10 MB RAM | Auto-retries on connection drop; falls back to cloud. |
| **Security Firewall** | `src/shamu/security/firewall.py` | Deterministic 3-tier Python rule engine | < 2 MB RAM | Denies action by default on ambiguous input. |
| **Hybrid Local Memory** | `src/shamu/memory/` | SQLite with FTS5 BM25 + FastEmbed BGE CPU | ~65 MB RAM, 0 MB VRAM | In-memory cache writes to WAL; auto-recovers on corrupt. |

---

### Tier 2: Modular Plugins & Tools (Model Context Protocol)

All external tools expose standardized JSON-RPC schemas over stdio or local websockets via MCP:

```json
{
  "name": "windows_uia_click",
  "description": "Click an element in a desktop application using native UI Automation identifiers.",
  "parameters": {
    "type": "object",
    "properties": {
      "app_name": {"type": "string", "description": "Executable name, e.g. 'notepad.exe'"},
      "automation_id": {"type": "string", "description": "UIA AutomationId of the target element"},
      "control_type": {"type": "string", "description": "e.g. 'Button', 'MenuItem'"}
    },
    "required": ["app_name", "automation_id"]
  }
}
```

| Tool Name | Type | Scope & Capabilities | Security Tier |
|---|---|---|---|
| `windows_uia_inspect` | Native Plugin | Reads open window titles, controls, and accessibility trees without clicking. | **Tier 1 (Read-Only)** |
| `windows_uia_click` | Native Plugin | Invokes buttons, menu items, and tabs via direct COM UIA without coordinates. | **Tier 2 (Safe Action)** |
| `windows_uia_set_value`| Native Plugin | Sets text inside an input field in an active desktop application. | **Tier 2 (Safe Action)** |
| `browser_cdp_navigate`| MCP Server | Navigates the user's active Chrome/Edge tab to a URL over port 9222. | **Tier 2 (Safe Action)** |
| `browser_cdp_extract` | MCP Server | Extracts text and DOM elements from the active browser tab. | **Tier 1 (Read-Only)** |
| `fs_read_file` | Native Plugin | Reads contents of files within approved workspace directories. | **Tier 1 (Read-Only)** |
| `fs_write_file` | Native Plugin | Writes or updates files inside approved workspace directories. | **Tier 2 (Safe Action)** |
| `fs_delete_file` | Native Plugin | Deletes a file or directory inside the workspace. | **Tier 3 (Dangerous - Modal)** |
| `sys_execute_command` | Native Plugin | Executes a shell command in a sandboxed subprocess. | **Tier 3 (Dangerous - Modal)** |
| `sys_media_control` | Native Plugin | Adjusts Windows master volume, mutes/unmutes, controls media playback. | **Tier 1 (Safe Action)** |
| `sys_take_screenshot` | Native Plugin | Captures full desktop or active window screenshot. | **Tier 1 (Read-Only)** |

---

### Tier 3: Delegated Subagents (Cognitive Roles)

For complex multi-step instructions (e.g., *"Audit all unread emails in my active browser, summarize the bug reports, and create a repro script"*), the main controller delegates tasks to specialized subagents governed by Gravitas:

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Controller as S.H.A.M.U. Controller
    participant Coordinator as Gravitas Coordinator
    participant Plan as Planner Subagent
    participant Explore as Explorer Subagent
    participant Verify as Verifier Subagent

    User->>Controller: Complex multi-step task
    Controller->>Coordinator: Initialize Task Contract
    Coordinator->>Plan: Formulate Action Graph & Validators
    Plan-->>Coordinator: Emits Task Contract with Acceptance Criteria
    
    loop Step Execution
        Coordinator->>Explore: Execute Recon & Action Steps (Tier 1/2)
        Explore-->>Coordinator: Raw tool execution logs
        Coordinator->>Verify: Test Output against Invariant 3 (Evidence)
        Verify-->>Coordinator: Validator result: PASSED / FAILED
    end

    Coordinator-->>Controller: Task Completed with Evidence Dossier
    Controller-->>User: Summarized Voice/Text Output
```

1. **Coordinator Subagent:**
   - **Role:** Owns the task lifecycle. Receives the user's request, ensures invariants are respected, and delegates sub-tasks to Plan, Explore, and Verify.
   - **Boundary:** Never executes mutating tools directly; acts as an orchestrator.
2. **Plan Subagent:**
   - **Role:** Analyzes the objective, identifies dependencies, and emits an immutable `Task Contract` containing explicit acceptance criteria and required post-mutation validators.
3. **Explore / Worker Subagent:**
   - **Role:** Performs reconnaissance (reading files, querying UIA element trees, fetching browser DOM) and executes approved tool mutations within the declared scope.
4. **Verify Subagent:**
   - **Role:** Independent adversarial auditor. Evaluates the outputs of tool execution against the original contract. It rejects self-reported claims of success and mandates concrete proof (e.g., exit code 0, file exists on disk, UIA element text changed).

---

## 3. Subsystem Lifecycle & State Transitions

Every interaction turn in S.H.A.M.U. progresses through a deterministic state machine:

```mermaid
stateDiagram-v2
    [*] --> IdleState : Application Launch
    IdleState --> ListeningState : Hotkey / PTT Pressed
    ListeningState --> TranscribingState : Silence Detected (VAD)
    TranscribingState --> RoutingState : Whisper Emits Text + Context Biasing
    RoutingState --> DirectResponseState : Simple Query (No Tools)
    RoutingState --> PlanningState : Complex / Action Command
    PlanningState --> SecurityGateState : Tool Request Generated
    SecurityGateState --> ExecutionState : Tier 1/2 Approved or Tier 3 User Confirmed
    SecurityGateState --> AbortedState : Tier 3 Denied by User
    ExecutionState --> VerificationState : Gravitas Post-Mutation Check
    VerificationState --> StreamingResponseState : Evidence Validated
    DirectResponseState --> StreamingResponseState : Sentence-Chunked TTS
    StreamingResponseState --> IdleState : Audio Playback Complete
```

* **Zero Idle Burn:** In `IdleState`, all neural models and audio capture threads are suspended or blocked on OS event waits. CPU usage is strictly **0.0%**.
* **Guaranteed Interruption:** If the user presses the hotkey or listen button while S.H.A.M.U. is speaking in `StreamingResponseState`, audio playback terminates instantly, the TTS worker flushes its queue, and the state shifts immediately to `ListeningState`.

