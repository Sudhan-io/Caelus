# Technical Component Research & Subsystem Intelligence

> **Document:** `COMPONENT_RESEARCH.md`  
> **Date Verified:** October 29, 2026  
> **Target Environment:** Windows 11 Home 64-bit | Intel i5-12450HX | 16 GB RAM | RTX 3050 Laptop GPU (6 GB VRAM)  
> **Scope:** Models & Routing, Agent Orchestration, Voice & Audio, Memory Architectures, Windows Automation.

---

## 1. Local Inference & Model Routing

### A. Evaluated Solutions

| Runtime / Service | Primary Role | License | Strengths | Weaknesses & Constraints |
| :--- | :--- | :--- | :--- | :--- |
| **Ollama** (`ollama/ollama`) | Local LLM Server | MIT | Native Windows support; automatic GPU layer offloading; OpenAI-compatible API (`/v1/chat/completions`); structured JSON output; tool calling support; model weight management. | Monolithic background service; model unloading requires explicit `keep_alive=0` parameter; high VRAM usage if large models are requested. |
| **OpenRouter** (`openrouter.ai`) | Cloud Model Gateway | Hosted Service / API | Aggregates all top frontier models (Claude 3.5/3.7 Sonnet, GPT-4o, Gemini 2.5 Pro/Flash, DeepSeek V3); unified OpenAI-compatible endpoint; automated failover and rate-limit retries. | Requires internet connectivity; incurs per-token API costs; exposes prompt context to cloud providers (privacy trade-off). |
| **OmniRoute** (`diegosouzapw/OmniRoute`) | Open-Source AI Gateway & Router | MIT | Self-hosted local proxy; aggregates hundreds of providers; dynamic policy-based routing; automatic fallback on rate limit/failure; token compression (Caveman/RTK). | Additional service hop if run as separate daemon; added setup complexity for a single-user desktop client. |

### B. Architectural Model Routing Pattern for SHAMU

Instead of embedding a separate gateway daemon like OmniRoute, SHAMU should implement a **Lightweight In-Process Model Gateway** using Python's `httpx` async client. This achieves the advantages of multi-provider routing without running extra background processes:

```
                          ┌───────────────────────────┐
                          │   SHAMU Assistant Core    │
                          └─────────────┬─────────────┘
                                        │ (Standard OpenAI-format Request)
                                        ▼
                          ┌───────────────────────────┐
                          │   Model Gateway Router    │
                          │   (In-Process Python)     │
                          └──────┬─────────────┬──────┘
                                 │             │
        (Primary: Fast / Local)  │             │  (Fallback: Complex / Offline)
                                 ▼             ▼
                      ┌────────────────┐ ┌────────────────┐
                      │ Ollama (Local) │ │  OpenRouter    │
                      │ localhost:11434│ │  (Cloud API)   │
                      └────────────────┘ └────────────────┘
```

#### Routing Logic & Fallback Policies
1. **Primary Route (Local First):** Requests default to local Ollama (`localhost:11434`). Fast, private, zero cost, completely offline.
2. **Dynamic Fallback:** If Ollama returns a connection error (service not running), an OOM error (500 Out of Memory), or a timeout (>15 seconds), the Gateway automatically alerts the user and falls back to OpenRouter (e.g., `gemini-2.5-flash` or `claude-3-5-sonnet`) if an API key is configured.
3. **Task-Based Routing:**
   * *Local Execution:* Everyday chat, system status, push-to-talk voice replies, basic file navigation, simple tool calls -> Handled by local model (`Qwen2.5-7B-Instruct` or `Llama-3.2-3B-Instruct`).
   * *Cloud Escalation (User-Approved):* Complex multi-file coding, multi-page web data synthesis, long-context document analysis (>16k tokens) -> Explicitly offered to escalate to OpenRouter cloud models.

### C. Target Hardware Feasibility (RTX 3050 6 GB VRAM + 16 GB RAM)

The RTX 3050 Laptop GPU has **6,144 MiB (6.0 GB) of dedicated VRAM**. On Windows 11, the Desktop Window Manager (WDM) and system display consume ~400–600 MiB of VRAM, leaving **~5.4 GB to 5.6 GB of usable VRAM** for AI inference.

#### Quantized Model Fit & Performance Analysis

| Model | Parameter Count | Quantization | Size on Disk / VRAM | Context Window | Offload Status | Tokens / Sec (Est.) | Tool Calling Quality |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Qwen 2.5 Instruct** | **7.6B** | **Q4_K_M** | **~4.68 GB** | **4,096 tokens** | **100% GPU VRAM** | **35–45 tok/s** | **Exceptional** (Top open-weight tool caller) |
| **Qwen 2.5 Instruct** | 7.6B | Q4_K_S | ~4.35 GB | 8,192 tokens | 100% GPU VRAM | 38–48 tok/s | Exceptional |
| **Llama 3.2 Instruct** | **3.2B** | **Q4_K_M** | **~2.02 GB** | **8,192 tokens** | **100% GPU VRAM** | **75–95 tok/s** | Very Good (Lightweight tasks) |
| **DeepSeek-R1-Distill-Qwen**| 7.0B | Q4_K_M | ~4.68 GB | 4,096 tokens | 100% GPU VRAM | 30–40 tok/s | Moderate (CoT reasoning interferes with JSON schema) |
| **Mistral 7B Instruct v0.3** | 7.2B | Q4_K_M | ~4.30 GB | 4,096 tokens | 100% GPU VRAM | 35–42 tok/s | Good |
| **Qwen 2.5 Instruct** | 14.7B | Q4_K_M | ~9.00 GB | 4,096 tokens | Hybrid (5 GB GPU + 4 GB RAM) | 6–10 tok/s | Exceptional (High latency, high RAM load) |

> **Primary Recommendation:** Standardize on **`Qwen2.5-7B-Instruct-Q4_K_M`** as the default local intelligence engine. It fits entirely inside the 6 GB VRAM envelope, delivers instant ~40 tok/s generation, and provides the most reliable JSON tool-calling capabilities of any open model in its class. For battery-saving or lower latency, **`Llama-3.2-3B-Instruct`** serves as a lightweight alternative.

---

## 2. Agent Orchestration & Integration Frameworks

### A. Framework Evaluation

| Framework | Architecture | Strengths | Weaknesses & Pitfalls for SHAMU | Verdict |
| :--- | :--- | :--- | :--- | :--- |
| **LangGraph** (`langchain-ai/langgraph`) | Cyclic Graph / State Machine | Explicit DAGs, branching, state checkpoints, human-in-the-loop nodes. | Heavy dependency bloat (`langchain-core`, `langchain`); steep learning curve; significant runtime latency; frequent breaking API updates. | **REJECT** |
| **Semantic Kernel** (`microsoft/semantic-kernel`) | Enterprise Plugin SDK | Strong Microsoft backing; native C# with Python bindings; planner abstractions. | Python SDK has lagged C#; high abstraction layers; enterprise-focused rather than lean desktop agent. | **STUDY ONLY** |
| **Model Context Protocol** (`modelcontextprotocol`) | Standardized JSON-RPC Protocol | Standardized tool, resource, and prompt definitions; client/server separation; supported by Anthropic, Claude Desktop, eVi, and major IDEs. | Formal protocol requires JSON-RPC transport handling (solved easily via `FastMCP` Python SDK). | **ADOPT (Tool Standard)** |
| **browser-use** (`browser-use/browser-use`) | DOM & Vision Agent Loop | Dedicated browser automation; parses DOM and accessibility tree; drives Playwright. | Token-hungry (evaluates screenshots on every turn); slow for quick desktop queries; risk of indirect prompt injection. | **ADAPT (Selective DOM Parsing)** |
| **Open Interpreter** (`openinterpreter/open-interpreter`) | Sandboxed Execution Engine | Mature safe-execution policies (`untrusted`, `on-request`); terminal streaming; code execution. | Tightly coupled CLI; coordinate-based computer-use is fragile on Windows. | **ADAPT (Safety Approval Logic)** |

### B. Custom Lightweight Controller vs. Heavy Frameworks

For a single-user desktop assistant running locally, adopting a monolithic framework like LangGraph or AutoGPT is an anti-pattern. 

**Why a Custom Async Controller is Superior:**
1. **Zero Abstraction Tax:** Direct integration between `asyncio`, `pydantic`, and `httpx` eliminates hundreds of intermediate framework classes, reducing turn latency from ~800 ms to <10 ms.
2. **First-Class Cancellation:** In desktop applications, user cancellation (e.g. clicking "Stop" or pressing `Esc`) must immediately abort HTTP streaming and tool execution. Native `asyncio.Task.cancel()` handles this cleanly without wrestling with framework checkpoint locks.
3. **Auditable Security:** Every tool invocation passes through a single, clean Python dispatcher where permission checks, arguments validation, and audit logging are enforced in plain code.

```python
# Conceptual SHAMU Lightweight Controller Pattern
class AssistantController:
    def __init__(self, model_gateway: ModelGateway, tool_registry: ToolRegistry):
        self.gateway = model_gateway
        self.tools = tool_registry

    async def execute_turn(self, user_prompt: str, context: list[dict]) -> AsyncIterator[str]:
        messages = context + [{"role": "user", "content": user_prompt}]
        tool_schemas = self.tools.get_openai_schemas()
        
        async for chunk in self.gateway.stream_chat(messages, tools=tool_schemas):
            if chunk.is_tool_call:
                # Enforce security gate before execution
                approval = await self.security.check_permission(chunk.tool_name, chunk.tool_args)
                if not approval.allowed:
                    yield f"Action '{chunk.tool_name}' blocked: {approval.reason}"
                    return
                result = await self.tools.execute(chunk.tool_name, chunk.tool_args)
                # Feed result back into conversation loop
                ...
            else:
                yield chunk.text_delta
```

---

## 3. Voice and Speech Subsystem

### A. Speech Recognition (STT): `faster-whisper`
* **Repository:** `https://github.com/SYSTRAN/faster-whisper` (License: MIT)
* **Underlying Engine:** CTranslate2 (C++ inference engine for Transformer models).
* **Architecture:** Replaces PyTorch with custom C++ CUDA/x86 kernels, decoder caching, and 8-bit quantization.
* **Accuracy & Sizing:**
  * `base.en`: ~74 MB weights. Transcription latency: ~120 ms on GPU, ~280 ms on CPU. Word Error Rate (WER) ~5.8%.
  * `small.en`: ~244 MB weights. Transcription latency: ~210 ms on GPU, ~450 ms on CPU. WER ~3.4%.
  * `distil-whisper/distil-small.en`: ~166 MB weights. 2× faster than standard small, WER ~3.5%.
* **Strategic Hardware Decision for SHAMU:**
  * **Execute `faster-whisper` (base.en or small.en) on the CPU using `device="cpu", compute_type="int8"`.**
  * *Reasoning:* The 12th Gen Intel i5-12450HX has 8 cores / 12 threads with AVX2 instruction support. In INT8 mode, CTranslate2 transcribes a 3-second utterance in **under 350 ms on CPU**. Running STT on CPU completely frees the 6 GB RTX 3050 VRAM for the LLM, preventing GPU memory fragmentation and eliminating model loading/unloading delays.

### B. Voice Activity Detection (VAD): `silero-vad`
* **Repository:** `https://github.com/snakers4/silero-vad` (License: MIT)
* **Underlying Engine:** ONNX Runtime (`onnxruntime` on CPU).
* **Performance:** Single-chunk (32 ms window) inference takes **<0.3 ms** on a single CPU thread. Memory footprint: **<2 MB**.
* **Role in SHAMU:**
  * Eliminates fixed recording timers.
  * When the user presses the Push-to-Talk button or activates speech, audio streaming begins.
  * Silero VAD monitors incoming 512-sample audio buffers. When speech is followed by **600–800 ms of continuous silence**, the audio capture automatically seals and dispatches the recorded buffer to `faster-whisper`.
  * The user never has to guess when to stop speaking or manually click "Done".

### C. Speech Synthesis (TTS): `piper`
* **Repository:** `https://github.com/OHF-Voice/piper1-gpl` (License: GPL-3.0)
* **Underlying Engine:** OnnxRuntime + embedded `espeak-ng`.
* **Voice Model Quality:** Neural VITS architecture. Voice models (e.g. `en_US-lessac-medium`, `en_US-amy-medium`) are **~35–60 MB** on disk.
* **Performance:** Real-Time Factor (RTF) is **0.15–0.25 on CPU**, meaning 1 second of audio is synthesized in **150–250 ms**. Zero VRAM consumption.
* **Sentence-Level Streaming Synthesis:**
  * LLMs generate tokens incrementally. Waiting for the full LLM response before speaking introduces 3–8 seconds of uncomfortable silence.
  * *SHAMU Pipeline:* As the LLM streams tokens, an in-process text buffer accumulates text. The moment a sentence boundary (`.`, `!`, `?`, `\n`) is encountered, the sentence is popped and immediately piped to Piper TTS in a background thread. Audio playback starts while the LLM is still generating subsequent sentences.

```
[LLM Token Stream] ──► [Sentence Boundary Buffer] ──► [Piper TTS Worker (CPU)] ──► [Audio Output Stream]
                            ("Hello, world.")           (Generates in 150ms)        (Plays to Speaker)
```

### D. Interruption & Cancellation ("Barge-In")
* If the user presses the hotkey or speaks while SHAMU is speaking:
  1. The audio output playback stream is immediately flushed and stopped (`winsound` / `sounddevice.stop()`).
  2. The active LLM streaming task is cancelled via `asyncio.Task.cancel()`.
  3. The TTS generation queue is cleared.
  4. The audio listener begins recording the new user command.

---

## 4. Memory and Personalization Architectures

### A. Memory Technology Comparison

| Memory Approach | Retrieval Latency | Idle RAM / Disk Footprint | Setup Complexity | Best Suited For | Pitfalls for SHAMU |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SQLite with FTS5** | **<2 ms** | **0 MB idle / Single file (`shamu.db`)** | **Built into Python standard library** | **Conversation history, structured key-value preferences, audit logs, lexical search.** | Does not perform semantic cross-concept synonym matching. |
| **Local Vector DB** (Chroma / Qdrant) | 15–50 ms | 150–350 MB RAM + Embedding model in RAM/VRAM | Requires embedding models (`all-MiniLM-L6-v2`), distance indexing, and collection management. | Large unstructured document search (RAG across thousands of PDFs). | Overkill for assistant history; requires embedding every user message; high RAM overhead for minimal gain at current scale. |
| **Mem0** (`mem0ai/mem0`) | 500–2500 ms | Heavy (Requires LLM extraction call on every turn) | Multi-backend coordinator (relational + vector + graph). | Enterprise multi-agent systems with evolving user persona graphs. | Calls an LLM on *every single interaction* to extract facts, adding massive latency, token usage, and cost to local desktop use. |
| **Markdown / Text Files** | <1 ms | 0 MB idle / Text files | Trivial (Readable by user in Notepad / VS Code). | User preferences, custom instructions, personal facts. | Lacks indexed search across large histories. |

### B. Recommended Memory Architecture for SHAMU: Hybrid SQLite + Markdown

SHAMU should adopt a **two-tier local memory architecture**:

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                           SHAMU Memory Subsystem                            │
├──────────────────────────────────────┬──────────────────────────────────────┤
│ 1. Transparent User Profile (.md)   │ 2. Relational History Store (SQLite) │
│ - Stored at `~/.shamu/profile.md`    │ - Stored at `~/.shamu/history.db`    │
│ - User-editable in any text editor   │ - ACID compliant, zero-daemon        │
│ - Explicit preferences:              │ - Full-Text Search (FTS5 index)      │
│   * Preferred coding style           │ - Tables:                            │
│   * Output verbosity / conciseness   │   * `conversations` (sessions)       │
│   * Default directories & projects   │   * `messages` (roles, timestamps)   │
│ - Injected into System Prompt        │   * `tool_logs` (inputs, outputs)    │
│                                      │   * `audit_events` (approvals)       │
└──────────────────────────────────────┴──────────────────────────────────────┘
```

#### Why This is Optimal:
1. **Total Transparency:** The user can open `profile.md` in Notepad at any time to inspect, modify, or delete what the assistant knows about them. No hidden vector embeddings or opaque graphs.
2. **Instant Search (<2 ms):** SQLite FTS5 (Full-Text Search 5) provides instantaneous, tokenized lexical search across tens of thousands of past messages without loading heavy embedding models into memory.
3. **Zero RAM When Idle:** SQLite closes connections when inactive, consuming 0 KB of memory.
4. **Data Portability & Corruption Recovery:** The entire database is a single file (`history.db`). Backing up, exporting to JSON, or resetting memory is as simple as copying or deleting that file.

---

## 5. Windows Desktop Automation

### A. Automation Library Comparison

| Framework | Mechanism | Windows 11 Compatibility | Speed & Reliability | Best Use Case |
| :--- | :--- | :--- | :--- | :--- |
| **`uiautomation`** (yinkaisheng) | Native COM wrapper around `UIAutomationCore.dll` | **Exceptional** (Reads modern Windows 11 WinUI 3, XAML, and Electron trees) | **Fastest (<10 ms tree queries)**; direct C++ DLL calls. | **Primary automation engine:** Finding buttons, reading input fields, window discovery. |
| **`pywinauto`** | High-level wrapper (UIA & Win32 backends) | Good (Must explicitly set `backend="uia"`) | Moderate; heavier caching layer can slow down deep modern XAML trees. | Window management, application startup synchronization, and dialog handling. |
| **`pywin32`** (`win32gui`, `win32con`) | Raw Win32 API calls | Native Windows core | Instantaneous (<1 ms) | Foreground window retrieval, window minimization/restoration, virtual key codes. |
| **Playwright** | Chrome DevTools Protocol / Headless driver | Excellent | Extremely robust; structured DOM selectors. | **Browser Automation:** Web research, scraping, form filling without visual flakiness. |
| **Vision / Coordinates** (PyAutoGUI) | Screen capture + pixel coordinate clicking | Fragile | High risk of clicking wrong coordinates due to DPI scaling (125%/150%), resolution changes, or window movement. | **Fallback only** when an application lacks accessibility automation IDs (e.g. legacy games/DirectX). |

### B. Structured UI Automation vs. Coordinate Clicking

```
Preferred:   [Assistant] ──► [UIAutomation API] ──► [Find: Name="Save", Type="Button"] ──► [Invoke()]
                               (Reliable, immune to window position or display scaling)

Anti-Pattern:[Assistant] ──► [Screenshot] ──► [Vision LLM] ──► [Click: X=452, Y=812]
                               (Slow, token-expensive, breaks on DPI scale or window resize)
```

**Architectural Rule for SHAMU:**
* **Rule 1 (Accessibility First):** Always interact with Windows applications through the **Windows UI Automation (UIA) accessibility tree** using `uiautomation`. Query controls by `AutomationId`, `Name`, and `ControlType`.
* **Rule 2 (Browser Isolation):** Never attempt to automate browser web pages using desktop screen clicking. Use **Playwright** connected via a clean CDP session or dedicated profile.
* **Rule 3 (Visual Fallback):** Screenshot-based coordinate interaction is restricted to an opt-in fallback when UIA inspection confirms a window control has no accessible child elements.

### C. Windows Operating System Automation Constraints & Solutions

1. **User Account Control (UAC) Prompts:**
   * *Constraint:* Standard Python processes cannot interact with secure desktop UAC elevation prompts (by Windows security design).
   * *Solution:* SHAMU will **not** attempt to bypass UAC. Actions requiring administrator elevation must be flagged to the user, instructing them to perform elevation manually.
2. **Elevated Applications (UIPI - User Interface Privilege Isolation):**
   * *Constraint:* A non-elevated application cannot send window messages or keystrokes to an elevated (Run as Administrator) window (e.g., an elevated Command Prompt or Task Manager).
   * *Solution:* Detect target window privilege level before attempting automation. If target is elevated, warn the user rather than failing silently.
3. **Display Scaling (DPI Scaling):**
   * *Constraint:* Windows 11 laptops frequently use 125% or 150% DPI scaling, causing coordinate-based libraries (PyAutoGUI) to miss targets.
   * *Solution:* Declare SHAMU as **DPI-aware** using `ctypes.windll.shcore.SetProcessDpiAwareness(2)` at application launch, and rely on UIA element bounding rectangles rather than raw screen coordinates.

