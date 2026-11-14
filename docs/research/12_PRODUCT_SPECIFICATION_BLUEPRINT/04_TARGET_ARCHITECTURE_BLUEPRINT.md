# S.H.A.M.U. — Target Architecture Blueprint & System Specifications

**Document ID:** `04_TARGET_ARCHITECTURE_BLUEPRINT`  
**Classification:** Target System Architecture & Technical Specifications  
**Author:** Swarm F Lead Architecture Coordinator (Synthesizing Specialist Agent F3)  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Architectural Specification  

---

## 1. Architectural Philosophy & Guiding Principles

S.H.A.M.U. is architected around four non-negotiable architectural axioms:
1. **The Untrusted Intelligence Core:** The LLM is an untrusted text-generation engine. It possesses no native filesystem access, no network capabilities, and no process execution authority. All capabilities are exposed strictly as explicit tools governed by a deterministic kernel.
2. **In-Process Monolithic Efficiency:** Microservices, Docker containers, and external message brokers (Redis, RabbitMQ) are explicitly rejected. All inter-component communication occurs in-process via Python 3.12 `asyncio`, typed Pydantic v2 data models, and PySide6 Qt signals.
3. **Hardened Windows Kernel Integration:** OS security boundaries must rely on native Windows 11 kernel mechanisms: Win32 Job Objects for process resource containment, NTFS handle canonicalization (`GetFinalPathNameByHandleW`) for path traversal prevention, Windows DPAPI for credential encryption, and Windows Action Center for native toast alerts.
4. **Single-User Desktop Residency:** The primary runtime mode is an **Active User Session System Tray Application** (`SHAMU.exe`), ensuring direct access to WASAPI hardware audio endpoints, active user session UI Automation, and non-blocking desktop modals.

---

## 2. System Layer Topology

The target architecture is structured into four clearly defined horizontal layers:

```
┌────────────────────────────────────────────────────────────────────────┐
│ LAYER 1: PRESENTATION & USER INTERFACES                                │
│ ├─ PySide6 Desktop GUI (window.py, app.py, approval_modal.py)         │
│ ├─ System Tray Resident (tray.py) & Hotkey Manager (Ctrl+Shift+Space)   │
│ └─ Terminal REPL & Headless CLI (cli.py)                               │
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 2: INTERACTION ORCHESTRATION & SPEECH PIPELINE                  │
│ ├─ Bounded ReAct Agent Orchestrator (orchestrator.py - max 5 turns)    │
│ ├─ Unified Voice Pipeline (pipeline.py, audio_capture.py)              │
│ └─ Speech Hardware Engines: Silero VAD (ONNX) -> Faster-Whisper -> TTS  │
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 3: INTELLIGENCE GATEWAY, TOOLS & SECURITY FIREWALL               │
│ ├─ Hybrid Model Gateway (gateway.py: Ollama Local <-> OpenRouter Cloud)│
│ ├─ Deterministic Execution Firewall (firewall.py: Tiers 1, 2, 3)       │
│ ├─ Dynamic Tool Registry & Pydantic Schemas (registry.py)              │
│ └─ Memory Subsystem: SQLite Store, FastEmbed Vector Engine, Hybrid RRF │
├────────────────────────────────────────────────────────────────────────┤
│ LAYER 4: HARDWARE CONTAINMENT, OS INTEGRATION & STORAGE               │
│ ├─ Win32 Job Objects (process_guard.py - 512MB RAM, 15s timeout)       │
│ ├─ Windows Path Guard (path_guard.py - NTFS canonical handles)         │
│ ├─ HMAC-SHA256 Tamper-Evident Ledger (audit.py)                       │
│ └─ Windows DPAPI Vault (credentials.py) & SQLite WAL Databases         │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 3. High-Level Architecture Diagram

```mermaid
flowchart TD
    subgraph UI ["Layer 1: Presentation & User Session"]
        GUI["PySide6 Desktop Window<br/>(Dark Theme / Markdown)"]
        Tray["Windows System Tray<br/>(Active Session Resident)"]
        CLI["Terminal REPL<br/>(Rich Console / Slash Cmds)"]
        PTT["Push-To-Talk Listener<br/>(Ctrl+Shift+Space)"]
    end

    subgraph Speech ["Layer 2: Speech & Orchestration"]
        VAD["Silero VAD (ONNX)<br/>Chunk Short-Circuiting"]
        STT["Faster-Whisper STT<br/>CPU P-Core Affinity"]
        TTS["Piper TTS / SAPI<br/>Streaming Clause Audio"]
        Orchestrator["AgentOrchestrator<br/>Bounded ReAct (Max 5 Turns)"]
    end

    subgraph Core ["Layer 3: Gateway, Security & Memory"]
        Gateway["Model Gateway<br/>Local/Cloud Failover Router"]
        Firewall["Execution Firewall<br/>Tier 1/2/3 Policy Interceptor"]
        Approval["Approval Manager<br/>32-Byte Cryptographic Token"]
        Tools["Tool Registry<br/>Filesystem, Process, Web, Info"]
        MemRetriever["Hybrid Retriever<br/>BM25 (FTS5) + FastEmbed Vector"]
        Compactor["Context Compactor<br/>Archival & Dense Embedding"]
    end

    subgraph OS ["Layer 4: Kernel Containment & Storage"]
        JobObj["Win32 Job Objects<br/>512MB RAM Ceiling / 15s Timeout"]
        PathGuard["Windows Path Guard<br/>NTFS Canonical Handle Resolution"]
        Audit["Audit Ledger (SQLite WAL)<br/>HMAC-SHA256 Chained Hash"]
        DPAPI["Windows DPAPI Vault<br/>Crypt32 User Encryption"]
        LocalDB[("Local SQLite DB<br/>WAL Mode / Multi-Session")]
        OllamaLocal["Ollama Local LLM<br/>(http://localhost:11434)"]
        OpenRouterCloud["OpenRouter Cloud LLM<br/>(HTTPS / SSE Failover)"]
    end

    %% Wiring Flows
    GUI --> Orchestrator
    CLI --> Orchestrator
    PTT --> VAD --> STT --> Orchestrator
    Orchestrator --> Gateway
    Gateway --> OllamaLocal
    Gateway -. Failover .-> OpenRouterCloud
    Orchestrator --> Firewall
    Firewall --> Tools
    Firewall -. Tier 2/3 Action .-> Approval
    Approval --> GUI
    Tools --> JobObj
    Tools --> PathGuard
    Firewall --> Audit
    Orchestrator --> MemRetriever
    MemRetriever --> LocalDB
    Orchestrator --> Compactor
    Compactor --> LocalDB
    Orchestrator --> TTS
    TTS --> GUI
    Tray --> Orchestrator
```

---

## 4. Subsystem Boundaries & Interface Contracts

### 4.1 UI $\leftrightarrow$ Agent Worker Boundary
- **Contract:** Asynchronous Qt signal/slot interface decoupled via `QThread`.
  - `WorkerThread.process_chat(prompt: str, session_id: str)`
  - Signal `chunk_received(str)`: Emits individual markdown streaming chunks to UI.
  - Signal `spoken_clause_ready(str)`: Emits complete grammatical clauses to TTS audio playback.
  - Signal `turn_completed(TurnResult)`: Delivers final metadata, token usage, and tool invocations.
  - Signal `approval_requested(ApprovalRequest)`: Triggers the non-blocking PySide6 approval dialog.

### 4.2 Agent Orchestrator $\leftrightarrow$ Model Gateway Boundary
- **Contract:** Bounded ReAct cycle emitting asynchronous `TurnEvent` objects.
  ```python
  class ModelGatewayContract(Protocol):
      async def stream_chat(
          self,
          messages: list[Message],
          tools: list[ToolDefinition] | None = None,
          temperature: float = 0.7,
      ) -> AsyncIterator[GatewayChunk]: ...
  ```
- **Failover Invariant:** When Ollama raises `ProviderConnectionError` or `ProviderTimeoutError`, the gateway invokes `reset_turn()` to discard partial local chunks and seamlessly shifts to `OpenRouterProvider`, preserving full conversational context.

### 4.3 Agent Orchestrator $\leftrightarrow$ Execution Firewall Boundary
- **Contract:** Strict deterministic pre-execution authorization.
  ```python
  class ExecutionFirewallContract(Protocol):
      async def authorize_and_execute(
          self,
          tool_name: str,
          arguments: dict[str, Any],
          approval_token: str | None = None,
      ) -> ToolExecutionResult: ...
  ```
- **Security Tiers:**
  - **Tier 1 (Read-Only / Telemetry):** `system_info`, `list_directory`, `read_file` (within whitelist). Authorized automatically; logged to audit ledger.
  - **Tier 2 (Modifying):** `write_file`, `move_file`, `delete_file`. Requires valid 32-byte cryptographic user approval token.
  - **Tier 3 (Destructive / Execution):** `execute_command`, `kill_process`. Requires interactive modal approval and runs strictly inside a Win32 Job Object.

### 4.4 Memory Retrieval & Storage Boundary
- **Contract:** Hybrid Reciprocal Rank Fusion ($k=60$) combining SQLite FTS5 BM25 and FastEmbed ONNX vectors.
  ```python
  class HybridRetrieverContract(Protocol):
      async def retrieve(
          self,
          query: str,
          limit: int = 5,
          score_threshold: float = 0.45,
      ) -> list[RetrievedMemory]: ...
  ```
- **Untrusted Context Guard:** All retrieved memory text must be sanitized and returned inside `<untrusted_context integrity="untrusted" source="...">` XML blocks before injection into the LLM prompt.

---

## 5. Runtime Concurrency & Threading Model

To ensure a rock-solid desktop experience with zero GUI freezing and deterministic audio streaming, the runtime architecture isolates tasks into specialized execution contexts:

```
┌────────────────────────────────────────────────────────────────────────┐
│ THREAD 1: MAIN UI THREAD (PySide6 Event Loop)                          │
│ • Handles user input, Qt widget rendering, animations, window drag.    │
│ • Displays Approval Modals and Settings Drawers.                       │
│ • NEVER executes disk I/O, network requests, or model inference.       │
├────────────────────────────────────────────────────────────────────────┤
│ THREAD 2: QTHREAD AGENT WORKER (Asyncio Event Loop)                    │
│ • Runs Python 3.12 asyncio event loop.                                 │
│ • Executes AgentOrchestrator, ModelGateway SSE streaming, ReAct hops.  │
│ • Evaluates ExecutionFirewall checks and tool invocations.             │
│ • Communicates with Main UI Thread exclusively via Qt Signals/Slots.   │
├────────────────────────────────────────────────────────────────────────┤
│ THREAD 3: HARDWARE AUDIO CAPTURE THREAD (PortAudio / SoundDevice)      │
│ • Continuous low-latency ring-buffer recording at 16kHz mono PCM.      │
│ • Feeds 512-sample chunks to Silero VAD.                               │
│ • Dispatches audio array to Faster-Whisper upon speech termination.    │
├────────────────────────────────────────────────────────────────────────┤
│ THREAD 4: STREAMING TTS SYNTHESIS & PLAYBACK THREAD                    │
│ • Consumes synthesized sentence clauses from SentenceSplitter.         │
│ • Manages PortAudio output stream playback asynchronously.             │
│ • Can be instantly muted/interrupted via user hotkey (barge-in).       │
└────────────────────────────────────────────────────────────────────────┘
```

---

## 6. End-to-End Execution Sequence Diagram

The following sequence diagram details the reconciled end-to-end flow for a complex tool-assisted user request with interactive approval:

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant GUI as PySide6 Desktop UI
    participant Worker as AgentWorker (QThread)
    participant Orch as AgentOrchestrator
    participant Mem as HybridRetriever
    participant GW as ModelGateway
    participant Ollama as Ollama Local LLM
    participant FW as ExecutionFirewall
    participant Job as Win32 Job Object
    participant Audit as HMAC Audit Ledger

    User->>GUI: Types or speaks: "Clean temporary build files in my project"
    GUI->>Worker: emit start_chat(prompt)
    Worker->>Mem: retrieve(prompt)
    Mem-->>Worker: <untrusted_context> memory records
    Worker->>Orch: run_turn(prompt, context)
    
    Orch->>GW: stream_chat(messages, tools)
    GW->>Ollama: POST /api/chat (SSE Stream)
    Ollama-->>GW: Emits tool_call: list_directory(path="d:/PROJECTS/...")
    GW-->>Orch: ToolCallEvent(list_directory)
    
    Orch->>FW: authorize_and_execute(list_directory)
    FW->>FW: WindowsPathGuard check (Allowed Root)
    FW->>Audit: Append record (HMAC-SHA256)
    FW-->>Orch: ToolResult(file_list)
    
    Orch->>GW: stream_chat(messages + tool_result)
    Ollama-->>GW: Emits tool_call: delete_file(path="d:/PROJECTS/.../cache.tmp")
    GW-->>Orch: ToolCallEvent(delete_file)
    
    Orch->>FW: authorize_and_execute(delete_file)
    FW->>FW: Classify Tier 2 (Modifying Action)
    FW-->>Worker: emit approval_requested(token="32_byte_hex", action="delete_file")
    Worker-->>GUI: Show Approval Modal (60s countdown)
    User->>GUI: Clicks [Approve]
    GUI-->>Worker: emit approval_granted(token)
    Worker-->>FW: resume_execution(token)
    
    FW->>Job: Execute deletion under NTFS handle sandbox
    Job-->>FW: Success
    FW->>Audit: Append record (Chained HMAC)
    FW-->>Orch: ToolResult(status="deleted")
    
    Orch->>GW: stream_chat(messages + tool_result)
    Ollama-->>GW: Synthesizes final response text
    GW-->>Worker: Chunk stream
    Worker-->>GUI: emit chunk_received (Markdown render)
    Worker-->>GUI: emit spoken_clause_ready -> TTS Audio Playback
    Worker-->>GUI: emit turn_completed()
    GUI-->>User: Visual & spoken confirmation
```

---

## 7. System Residency Model (The Tray Architecture)

### 7.1 Selection of Option 2: Active User Session System Tray Application
Swarm F formally selects **Option 2 (Active User Session System Tray Application)** as the canonical deployment architecture for `SHAMU.exe`, and explicitly **rejects Option 3 (Windows Service Session 0 Daemon)**.

### 7.2 Why Option 3 (Windows Service) is Fatally Flawed
- **Session 0 Audio Isolation:** In Windows Vista through Windows 11, services execute in isolated Session 0. Session 0 has no interactive audio session; calls to WASAPI or PortAudio fail with `AUDCLNT_E_DEVICE_INVALIDATED` or complete silence.
- **UI Automation Inaccessibility:** Windows UI Automation (COM/UIA) cannot inspect or interact with windows running in active user sessions (Session 1+) from Session 0 without crossing critical security boundaries.
- **Approval Modal Blockade:** Windows Service processes cannot display interactive Win32 or Qt desktop dialogs.
- **Severe Battery Drain:** Background services running unthrottled continuous polling loops drain laptop batteries.

### 7.3 Specification for Option 2 (System Tray Resident)
- **Startup:** Configured via `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` (`SHAMU --tray`).
- **Idle Footprint:** Under 80MB RAM; 0.0% CPU when not processing active turns.
- **Event-Driven:** Awakens strictly on global hotkey (`Ctrl+Shift+Space`), incoming tray clicks, or in-process `asyncio` scheduled timer ticks.
- **Native Notifications:** Dispatches proactive alerts via the native Windows 11 Action Center using the `winrt` / `windows.ui.notifications` API.
