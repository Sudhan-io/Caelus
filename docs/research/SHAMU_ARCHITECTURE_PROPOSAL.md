# SHAMU Architecture Proposal & System Design

> **Document:** `SHAMU_ARCHITECTURE_PROPOSAL.md`  
> **Date:** October 29, 2026  
> **Target:** Modular, Local-First Personal AI Desktop Assistant for Windows 11  
> **Hardware:** Intel Core i5-12450HX | 16 GB RAM | RTX 3050 Laptop GPU (6 GB VRAM) | SSD Storage

---

## 1. Architectural Philosophy & Design Principles

SHAMU is built upon six foundational architectural principles derived from the open-source intelligence research:

1. **Local-First & Hardware-Aware:** Primary operations (reasoning, speech transcription, text-to-speech, and memory search) execute entirely on local hardware. Cloud APIs (OpenRouter) are strictly optional fallbacks for heavy reasoning tasks.
2. **Lean & Zero-Daemon:** SHAMU is an on-demand desktop application, not an unkillable background swarm. When idle, memory consumption is near zero and CPU/GPU usage is 0.0%.
3. **Decoupled Python Core:** The application logic is completely separated from the presentation layer (UI) and the model runtime. The core can be operated headlessly via CLI or through a modern desktop GUI.
4. **Subsystem Isolation via Protocols:** Every major subsystem (LLM Provider, STT, TTS, Memory, Tool Executor) is defined as a Python `Protocol` (Abstract Base Class). Swapping a backend (e.g. replacing Piper with Edge-TTS, or Ollama with llama.cpp) requires modifying zero lines of core controller logic.
5. **Security by Default:** The assistant operates under the principle of least privilege. Destructive system actions (file deletion, arbitrary PowerShell commands) require explicit, non-bypassable human confirmation.
6. **Accessibility-First Automation:** OS automation interacts with native Windows 11 controls through the Windows UI Automation (UIA) accessibility tree rather than fragile coordinate-based screen clicking.

---

## 2. Layered Architecture Overview

The proposed architecture is organized into eight cleanly separated layers:

```mermaid
graph TD
    subgraph UI_Layer ["Layer 1: Desktop Interface (PySide6 / System Tray)"]
        UI_Main["Desktop Window (Chat & Activity)"]
        UI_Tray["System Tray & Status Icon"]
        UI_PTT["Push-to-Talk Hotkey / Audio Button"]
        UI_Confirm["Interactive Approval Modal"]
    end

    subgraph Controller_Layer ["Layer 2: Assistant Controller & State Machine"]
        Core_Loop["Async Event Loop & Turn Dispatcher"]
        Core_Cancel["Cancellation & Interruption Handler"]
        Core_State["Session State & Turn History"]
    end

    subgraph Voice_Layer ["Layer 3: Speech & Audio Subsystem (CPU Offloaded)"]
        Audio_In["Microphone Capture (SoundDevice)"]
        VAD["Silero VAD (ONNX on CPU)"]
        STT["Faster-Whisper INT8 (CTranslate2 on CPU)"]
        TTS["Piper Neural TTS (ONNX on CPU)"]
        Audio_Out["Audio Stream Player (SoundDevice)"]
    end

    subgraph Model_Layer ["Layer 4: Model Gateway & Provider Abstraction"]
        Router["Model Router & Failover Policy"]
        Local_Ollama["Local Ollama Client (Qwen 2.5 7B Q4_K_M)"]
        Cloud_OR["Cloud OpenRouter Client (Claude/Gemini)"]
    end

    subgraph Security_Layer ["Layer 5: Tool Registry & Security Firewall"]
        Tool_Reg["Tool Registry (Pydantic Schemas)"]
        Security_Gate["3-Tier Permission Validator"]
        Audit_Log["Immutable Audit Logger"]
    end

    subgraph Tool_Layer ["Layer 6: Automation & Execution Subsystems"]
        Win_Auto["Windows UI Automation (uiautomation / Win32)"]
        Browser_Auto["Browser Controller (Playwright Isolated CDP)"]
        System_Tools["System & File Operations (Safe Path Sandbox)"]
        MCP_Client["External MCP Client (Stdio Transport)"]
    end

    subgraph Memory_Layer ["Layer 7: Persistent Memory & Knowledge"]
        SQLite_DB["SQLite FTS5 History Store (~/.shamu/history.db)"]
        User_MD["User Profile & Instructions (~/.shamu/profile.md)"]
    end

    subgraph Config_Layer ["Layer 8: Configuration & Secrets"]
        Win_Cred["Windows Credential Manager (DPAPI / Keyring)"]
        Config_JSON["Local User Settings (~/.shamu/config.json)"]
    end

    %% Connections
    UI_PTT --> Audio_In
    Audio_In --> VAD
    VAD --> STT
    STT --> Core_Loop
    UI_Main --> Core_Loop

    Core_Loop --> Memory_Layer
    Core_Loop --> Router
    Router --> Local_Ollama
    Router --> Cloud_OR

    Core_Loop --> Security_Gate
    Security_Gate --> UI_Confirm
    UI_Confirm --> Security_Gate
    Security_Gate --> Tool_Reg
    Tool_Reg --> Tool_Layer

    Core_Loop --> TTS
    TTS --> Audio_Out
    Audio_Out --> UI_Main

    Security_Gate --> Audit_Log
    Router --> Config_Layer
```

---

## 3. Subsystem Breakdown and Responsibilities

### Layer 1: Desktop Interface (PySide6)
* **Technology:** PySide6 (Qt for Python).
* **Components:**
  * Floating, compact companion window with Markdown chat rendering.
  * System tray icon providing quick status, mute toggle, and model indicator.
  * Global hotkey listener (e.g. `Win + Space` or `Ctrl + Shift + Space`) for Push-to-Talk activation without focusing the window.
  * Confirmation dialog modal displaying exact command parameters before high-risk actions execute.
* **Separation:** Communicates with the Controller Layer strictly through Qt Signals and async queues. The UI contains zero LLM or automation logic.

### Layer 2: Assistant Controller & State Machine
* **Technology:** Python `asyncio`.
* **Responsibilities:**
  * Manages the conversational turn lifecycle: `Idle -> Listening -> Transcribing -> Reasoning -> Tool Execution -> Synthesizing -> Speaking -> Idle`.
  * Handles immediate task cancellation and voice barge-in.
  * Formats prompt messages, injects system memory, and orchestrates tool calling loops.

### Layer 3: Speech & Audio Subsystem (CPU Offloaded)
* **Components:**
  * `sounddevice` / `pyaudio` for non-blocking 16 kHz mono microphone capture.
  * `silero-vad` running on CPU via `onnxruntime`: detects start of speech and 600 ms of trailing silence.
  * `faster-whisper` (`base.en` or `small.en`) running on CPU via CTranslate2 in INT8 mode: yields transcription in <350 ms.
  * `piper` TTS running on CPU: streams synthesized neural audio chunk-by-chunk.
* **VRAM Isolation:** **Zero VRAM allocation.** All audio models run on the Intel Core i5-12450HX CPU, preserving the entire 6 GB VRAM for the local LLM.

### Layer 4: Model Gateway & Provider Abstraction
* **Components:**
  * Unified async client implementing OpenAI-compatible Chat Completions format.
  * **Local Endpoint:** `http://localhost:11434/v1` (Ollama serving `qwen2.5:7b-instruct-q4_K_M`).
  * **Cloud Fallback Endpoint:** `https://openrouter.ai/api/v1` (OpenRouter API).
  * Implements exponential backoff retries, timeouts (15s for local, 30s for cloud), and graceful error reporting.

### Layer 5: Tool Registry & Security Firewall
* **Components:**
  * Pydantic-based tool definition decorator (`@shamu_tool`).
  * Automatic JSON Schema generation matching OpenAI tool-calling specifications.
  * **3-Tier Permission Validator:**
    * *Tier 1 (Safe):* Read file, search history, get system status, web search -> **Auto-executed**.
    * *Tier 2 (Low Risk):* Write to workspace folder, focus application, open browser URL -> **Audited and executed**.
    * *Tier 3 (High Risk):* Arbitrary PowerShell execution, delete file, close processes, modify system settings -> **Interactive Confirmation Required**.
  * Append-only JSON-lines audit log: `~/.shamu/audit.jsonl`.

### Layer 6: Automation & Execution Subsystems
* **Components:**
  * `uiautomation` (Python C++ DLL wrapper) for inspecting and invoking Windows UI elements.
  * `pywin32` for window management (focus, minimize, maximize, virtual keys).
  * `playwright` (async Chromium) for structured web extraction and browser workflows in an isolated session.
  * Safe filesystem sandbox: paths default to user workspaces; operations outside approved directories trigger Tier 3 confirmation.
  * Optional MCP client connector: enables importing tools from external FastMCP servers via `stdio`.

### Layer 7: Persistent Memory & Knowledge
* **Components:**
  * Single embedded SQLite database: `~/.shamu/history.db`.
  * Uses SQLite **FTS5** (Full-Text Search 5) for sub-millisecond lexical search over past sessions.
  * User instruction and preference file: `~/.shamu/profile.md` (transparent, editable by the user in any text editor).

### Layer 8: Configuration & Secrets
* **Components:**
  * Secrets (OpenRouter API keys, custom tokens) stored securely in **Windows Credential Manager** via the Python `keyring` library (backed by Windows DPAPI encryption). No plaintext keys in config files.
  * Settings file: `~/.shamu/config.json` (model selection, voice selection, hotkey bindings, permission overrides).

---

## 4. Interaction & Data Flow Sequences

### A. Push-to-Talk Voice Interaction Flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant PTT as UI / Hotkey Listener
    participant Audio as Audio Capture (16kHz)
    participant VAD as Silero VAD (CPU)
    participant STT as Faster-Whisper (CPU)
    participant Core as Assistant Controller
    participant LLM as Ollama (RTX 3050 GPU)
    participant TTS as Piper TTS (CPU)
    participant Speaker as Audio Output Stream

    User->>PTT: Press Hotkey (e.g. Win+Space)
    PTT->>Audio: Start Microphone Stream
    loop Audio Stream Monitoring
        Audio->>VAD: Feed 32ms audio buffer
        VAD-->>VAD: Check voice activity
    end
    User->>Audio: Speaks utterance...
    VAD->>VAD: Detect 600ms silence after speech
    VAD->>Audio: Stop Capture & Return Buffer
    Audio->>STT: Transcribe Audio Buffer (INT8)
    STT-->>Core: Transcribed text (e.g., "What's on my screen?")
    Core->>Core: Inject Profile & Context History
    Core->>LLM: Stream Chat Request (Tools + Prompt)
    
    loop Token Streaming & Sentence Buffering
        LLM-->>Core: Stream text tokens...
        Core-->>Core: Accumulate into sentence buffer
        opt Sentence Boundary Found (".", "!", "?")
            Core->>TTS: Synthesize Sentence ("It looks like VS Code.")
            TTS->>Speaker: Stream Audio Bytes
            Speaker-->>User: Plays spoken voice response
        end
    end
```

### B. Tool Execution & Human Approval Flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Core as Assistant Controller
    participant LLM as Ollama Local Model
    participant Sec as Security Firewall
    participant Modal as UI Approval Modal
    participant Tool as Tool Executor (WinAuto/Shell)
    participant Log as Audit Log

    Core->>LLM: Stream prompt with tool schemas
    LLM-->>Core: Tool Call: powershell_exec("Remove-Item ./build -Recurse")
    Core->>Sec: Validate Tool Call (tool_name, arguments)
    Sec->>Sec: Evaluate Risk Tier -> Tier 3 (High Risk)
    Sec->>Modal: Prompt User Approval (Display exact script)
    Modal-->>User: "Allow SHAMU to delete directory './build'?"
    
    alt User Clicks Approve
        User->>Modal: Click "Approve"
        Modal-->>Sec: Approval Granted
        Sec->>Log: Record Approval Event
        Sec->>Tool: Execute powershell_exec()
        Tool-->>Core: Return stdout: "Build directory removed."
        Core->>LLM: Feed tool result back to model
        LLM-->>Core: Generate final confirmation message
    else User Clicks Deny or Timeout (30s)
        User->>Modal: Click "Deny"
        Modal-->>Sec: Approval Denied
        Sec->>Log: Record Rejection Event
        Sec-->>Core: Return error: "User rejected command execution."
        Core->>LLM: Inform model action was blocked
        LLM-->>Core: Apologize and offer safe alternative
    end
```

---

## 5. Modular Subsystem Interfaces (Python Protocols)

To guarantee that any component can be swapped without modifying the core, SHAMU defines clear interface contracts:

```python
from typing import Protocol, AsyncIterator, runtime_checkable

@runtime_checkable
class ModelProvider(Protocol):
    """Abstract interface for LLM backends (Ollama, OpenRouter, llama.cpp)."""
    async def stream_chat(
        self, 
        messages: list[dict], 
        tools: list[dict] | None = None,
        temperature: float = 0.7
    ) -> AsyncIterator[ChatChunk]:
        ...

@runtime_checkable
class SpeechToTextEngine(Protocol):
    """Abstract interface for STT (faster-whisper, Vosk)."""
    async def transcribe(self, audio_bytes: bytes, sample_rate: int = 16000) -> str:
        ...

@runtime_checkable
class TextToSpeechEngine(Protocol):
    """Abstract interface for TTS (Piper, Edge-TTS, SAPI5)."""
    async def synthesize_stream(self, text: str) -> AsyncIterator[bytes]:
        ...

@runtime_checkable
class MemoryStore(Protocol):
    """Abstract interface for persistent memory (SQLite, Markdown)."""
    async def save_message(self, session_id: str, role: str, content: str) -> None:
        ...
    async def search_history(self, query: str, limit: int = 5) -> list[HistoryRecord]:
        ...
```

---

## 6. Architectural Boundary Justifications

1. **Why not a browser-based frontend (Electron / Next.js)?**
   * Running Chromium + Node.js (Electron) consumes 300–600 MB of RAM at idle.
   * PySide6 (Qt) compiles against native Windows C++ libraries, consuming **<80 MB of RAM**, starts in under 200 ms, and hooks seamlessly into native Windows system tray and OS window messages.
2. **Why not run STT/TTS on the GPU?**
   * The RTX 3050 Laptop GPU has 6 GB of VRAM. A 7B model at 4-bit quantization consumes ~4.7 GB. If Whisper (~500 MB) or a neural TTS model is loaded into VRAM simultaneously, context window expansion will trigger an Out-of-Memory (OOM) crash.
   * The Intel i5-12450HX CPU has 12 threads and handles CTranslate2 INT8 speech transcription and ONNX Piper TTS with CPU utilization under 15% during active speech.
3. **Why SQLite over a dedicated Vector Database?**
   * Vector databases (Chroma, Qdrant) require running background daemons, installing heavy C++ dependencies, and generating embeddings on every single message turn.
   * SQLite with FTS5 gives sub-2ms keyword and phrase search over 50,000 messages with **zero background processes** and a single file storage model.

