# S.H.A.M.U. — Deliverable 2: Comprehensive Open-Source Assistant & Agent Landscape Analysis

> **Document:** `docs/research/02_OPEN_SOURCE_LANDSCAPE_ANALYSIS.md`  
> **Project:** S.H.A.M.U. (Personal AI Desktop Assistant)  
> **Status:** Research Complete  
> **Date:** October 30, 2026

---

## 1. Comparative Analysis Matrix

| Project | Primary Focus & Domain | UI Shell & Overhead | Inference Backends | STT / Audio Pipeline | Memory Subsystem | Desktop & OS Integration | Security & Verification | License |
|---|---|---|---|---|---|---|---|---|
| **Disha** (`disha`) | Windows virtual assistant & portable USB runner | Tkinter Python GUI (~120 MB RAM) | Cloud Gemini + rule-based offline fallback | Vosk STT (offline) + SAPI5 TTS | Rolling JSONL log + static facts JSON | App launching, screenshot, basic volume control | Hardcoded confirmation; cryptographic USB PIN | Private |
| **Gravitas** (`gravitas`) | Engineering reliability runtime & agent supervision | Headless CLI / Subagent runtime | Agnostic (Ollama / OpenRouter / Claude) | N/A (Text-based cognitive engine) | Task contracts + session state files | Git & shell commands within declared scope | **6 Invariants, anti-rationalization, verification hierarchy** | MIT |
| **OpenJarvis** (`open-jarvis`) | Local-first personal AI framework (Stanford) | Web UI / Python SDK / CLI | **Ollama, llama.cpp, vLLM, SGLang, Cloud** | **VoiceChannel (Whisper + Piper/Kokoro)** | **Zero-RAM SQLite FTS5 (BM25) + FAISS** | MCP tools, code execution, web search | Trace evaluations, execution safety boundaries | Apache-2.0 |
| **OpenClaw** (`openclaw`) | Autonomous desktop agent gateway | Web Gateway / CLI / Headless | Cloud APIs + local Ollama | Client-delegated audio | Session JSON + Vector RAG | OS command execution, containerized tools | Tool sandboxing, action approval prompts | Open Source |
| **Jan** (`janhq/jan`) | 100% offline local ChatGPT alternative | Electron (~450 MB RAM) | Cortex C++ / llama.cpp / TensorRT-LLM | Cloud / Basic Whisper API | Local SQLite store | None (Text chat & document attachment only) | Local execution sandbox | AGPL-3.0 |
| **AnythingLLM** (`anything-llm`) | Private enterprise & workspace document RAG | Electron / Node (~500 MB RAM) | Ollama, llama.cpp, Cloud APIs | Built-in basic Whisper | LanceDB / SQLite / Chroma | Document chunking, basic agent skills | Multi-tenant workspace permissions | MIT |
| **Khoj** (`khoj-ai/khoj`) | Personal AI "second brain" & desktop copilot | Web / Desktop Wrapper (~300 MB RAM) | Local Ollama + Cloud models | Local Whisper transcription | Local vector database + markdown search | Obsidian, markdown notes, PDF file indexing | Read-only search boundaries | AGPL-3.0 |
| **Open Interpreter** (`open-interpreter`) | Computer-use agent & 01 voice hardware | Terminal / CLI / 01 Hardware | LiteLLM (Cloud + Ollama) | Whisper STT + Cartesia/ElevenLabs | Session JSON | Direct OS Python/Bash/AppleScript execution | Terminal human-in-the-loop approval | AGPL-3.0 |
| **Mem0** (`mem0ai/mem0`) | Intelligent personalized memory layer | Headless Python Library | LLM-based entity extraction | N/A | Hybrid graph + vector + key-value | Application-level memory injection | Data isolation boundaries | Apache-2.0 |
| **S.H.A.M.U. (Target)** | **Local-First Windows Desktop Assistant** | **Native PySide6 Standalone EXE (~80 MB)** | **Ollama (FlashAttn + Q8 KV + PLD) + OpenRouter** | **Whisper Large-v3-Turbo (INT8 P-Core) + Dynamic Lexicon** | **Zero-RAM SQLite FTS5 (BM25) + FastEmbed CPU** | **Windows UI Automation (UIA) + CDP Browser Bridge** | **Deterministic 3-Tier Firewall + Dual-LLM + Gravitas** | **Private / MIT** |

---

## 2. Deep Dives into Core Reference Projects

```mermaid
graph TD
    subgraph Disha ["Disha (D:\PROJECTS\disha)"]
        D_Vision["Founding Vision: 2026-10-13"]
        D_Pros["+ Offline/Online Graceful Degradation<br/>+ USB Portable Verification<br/>+ System Automation (Volume, Apps)"]
        D_Cons["- Tkinter UI Thread Freezing<br/>- Regex Intent Matching Fragility<br/>- Vosk Accuracy Limits"]
    end

    subgraph Gravitas ["Gravitas (D:\PROJECTS\disha\.agents\skills\gravitas)"]
        G_Core["Cognitive Reliability Runtime"]
        G_Rules["+ The 6 Invariants<br/>+ Anti-Rationalization Engine<br/>+ Subagent Delegation Hierarchy"]
        G_Action["Gated Execution: Completion requires observable evidence"]
    end

    subgraph OpenJarvis ["OpenJarvis (open-jarvis/OpenJarvis)"]
        OJ_Core["Stanford 5-Primitive Framework"]
        OJ_Tech["+ SQLite FTS5 BM25 Memory<br/>+ Decoupled VoiceChannel<br/>+ FLOP/Watt/Latency Evaluation"]
    end

    subgraph OpenClaw ["OpenClaw (openclaw/openclaw)"]
        OC_Core["Agent Gateway Pattern"]
        OC_Tech["+ Tool Execution Sandboxing<br/>+ Multi-Client Message Router<br/>+ Context Compaction"]
    end

    Disha --> SHAMU[S.H.A.M.U. Synthesis]
    Gravitas --> SHAMU
    OpenJarvis --> SHAMU
    OpenClaw --> SHAMU
```

---

### A. Disha (`disha`)
* **Source of Truth:** [`D:\PROJECTS\disha\docs\CONVERSATION_KNOWLEDGE.md`](file:///D:/PROJECTS/disha/docs/CONVERSATION_KNOWLEDGE.md) and [`MASTER_BLUEPRINT.md`](file:///D:/PROJECTS/disha/docs/MASTER_BLUEPRINT.md) (Founding session: October 13, 2026).
* **Core Philosophy:** A personal virtual assistant that helps from a Windows 11 laptop, working seamlessly online and offline, via voice and text, on laptop or portable USB drive, while remaining quiet in the background until needed.
* **Valuable Patterns to Adopt:**
  - **Strict Offline Fallback:** A dedicated offline path for every feature so the assistant never crashes when disconnected.
  - **Quiet Idle State:** The assistant never assumes continuous background listening; it wakes only upon explicit hotkey or user activation.
  - **Local App Control:** Direct ability to launch, switch, and close local Windows applications.
* **Anti-Patterns & Architectural Debt to Avoid:**
  - **Tkinter Single-Thread Freezing:** Long-running I/O or model calls repeatedly froze the Tkinter event loop. *S.H.A.M.U. Solution:* PySide6 with native `QThread` worker pools and asynchronous Qt signal/slot messaging.
  - **Brittle Regex Parsing:** Using hardcoded regex to extract user intent fails when commands vary in phrasing. *S.H.A.M.U. Solution:* Typed function/tool calling via structured LLM schemas, with deterministic regex reserved solely as an emergency offline fallback.
  - **Acoustic Limitations of Vosk:** The ~70MB Vosk model frequently misrecognizes technical terms, accents, and casual speech. *S.H.A.M.U. Solution:* Quantized Faster-Whisper with dynamic vocabulary biasing.

---

### B. Gravitas (`gravitas`)
* **Source of Truth:** [`D:\PROJECTS\disha\.agents\skills\gravitas\SKILL.md`](file:///D:/PROJECTS/disha/.agents/skills/gravitas/SKILL.md) and subagent specifications.
* **Core Philosophy:** "Report what actually happened, not what you intended. Measured, not claimed."
* **The 6 Invariants Integrated into S.H.A.M.U.:**
  1. **Ground before mutating:** S.H.A.M.U. must inspect target system states, open windows, or file schemas before executing mutations.
  2. **Stay in declared scope:** System tool execution is strictly confined to user-approved directories and applications.
  3. **Completion needs evidence:** A task is only marked complete when an independent post-mutation validator confirms success with observable output.
  4. **Never exact-retry a failure:** If an automated tool call fails, identical retries are blocked; diagnosis and strategy adaptation are mandatory.
  5. **Satisfy the contract:** Execution must fulfill explicit acceptance criteria defined before the action began.
  6. **Say what you can't verify:** If a system action cannot be independently validated, S.H.A.M.U. must explicitly downgrade confidence rather than fabricating certainty.
* **Subagent Roles Adapted:**
  - **Coordinator:** Manages user conversation and task contracts.
  - **Plan:** Deconstructs complex user requests into ordered, verifiable action graphs.
  - **Explore / Worker:** Gathers facts and executes read-only tools without side effects.
  - **Verify:** Evaluates tool outputs against the original acceptance criteria.

---

### C. OpenJarvis (`open-jarvis/OpenJarvis`)
* **Source of Truth:** Stanford Scaling Intelligence Lab repository (Apache-2.0).
* **The Five Primitives:**
  1. *Intelligence:* Model catalog and routing policies across local and cloud engines.
  2. *Engine:* Hardware-aware inference bridging execution to Ollama, llama.cpp, vLLM, or cloud APIs.
  3. *Agents:* Multi-step reasoning loops (`orchestrator`, `native_react`) across on-demand and scheduled modes.
  4. *Tools & Memory:* Standardized interfaces for tools, MCP servers, and local persistent state.
  5. *Learning:* Continuous trajectory trace capture for performance evaluation and prompt optimization.
* **Key Patterns Adopted by S.H.A.M.U.:**
  - **SQLite FTS5 + BM25 Memory:** Zero external dependencies; stores documents and conversation turns in SQLite with full-text BM25 ranking, eliminating the need for heavy vector database services.
  - **Decoupled VoiceChannel:** Asynchronous event-driven audio loop that feeds transcribed segments into the agent and streams synthesized speech chunks back to the user.
  - **Resource-Aware Evaluation:** Measuring assistant performance by wall-clock latency, energy consumption, and token efficiency.

---

### D. OpenClaw (`openclaw/openclaw`)
* **Core Philosophy:** Autonomous personal AI agent gateway designed for flexible desktop and messaging integration.
* **Key Patterns Adopted by S.H.A.M.U.:**
  - **Gateway / Execution Isolation:** Complete decoupling between the external communication layer and the internal execution runtime, ensuring external network payloads cannot corrupt local system state.
  - **Context Compaction:** Rolling context window management that compresses previous conversational turns into compact summaries, keeping the prompt well within local VRAM context limits.

---

## 3. Reusable Architecture Patterns vs. Anti-Patterns

### Patterns to Standardize in S.H.A.M.U.
1. **Model Context Protocol (MCP) Tool Standard:** Standardize all external tools and skills on MCP schemas. This guarantees compatibility with the broader open-source agent tooling ecosystem without writing bespoke adapters.
2. **Deterministic 3-Tier Security Gates:** Never allow the LLM to execute tools directly. All tool calls must pass through a programmatic validation gate (Tier 1: Read-Only, Tier 2: Safe Workspace, Tier 3: Critical System Action requiring interactive confirmation).
3. **Sentence-Chunked Streaming Audio:** Synthesize and stream speech on the very first completed sentence clause, reducing Time-To-First-Audio to under 400 ms.
4. **Hybrid Sparse-Dense Retrieval:** Blend SQLite FTS5 lexical BM25 matching with CPU-quantized dense vector embeddings using Reciprocal Rank Fusion (RRF).

### Critical Anti-Patterns Rejected for S.H.A.M.U.
1. **The "Single Monolithic Agent" Trap:** Using a single LLM to simultaneously read untrusted web pages and execute high-privilege system tools. *Result:* Catastrophic vulnerability to prompt injection.
2. **The "Coordinate Click" Fallacy:** Predicting raw screen coordinates $(x, y)$ from screenshots. *Result:* Fragile automation that breaks under display scaling, resolution shifts, or window movement.
3. **The "Heavy Daemon Vector DB" Bloat:** Running standalone Chroma/Qdrant/Milvus containers on a 16 GB laptop. *Result:* 500 MB–1 GB of RAM wasted on idle services.
4. **The "Self-Evaluation Hallucination" Trap:** Asking the model that just performed an action *"Did you succeed?"* *Result:* Agents frequently hallucinate success despite actual tool failures. S.H.A.M.U. requires independent, programmatic verification.

