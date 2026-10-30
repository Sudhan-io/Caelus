# S.H.A.M.U. — Deliverable 5: Target Architecture Specification

> **Document:** `docs/research/05_TARGET_ARCHITECTURE_SPECIFICATION.md`  
> **Project:** S.H.A.M.U. (Personal AI Desktop Assistant)  
> **Status:** System Architecture Specification Complete  
> **Date:** October 30, 2026

---

## 1. Modular 8-Layer Architecture

S.H.A.M.U. is organized into eight strictly decoupled architectural layers. Higher layers depend on lower layers via typed interfaces, while lower layers never import or hold references to higher layers.

```mermaid
graph TD
    subgraph Layer1 ["Layer 1: Presentation & Shell (PySide6 Native EXE)"]
        UI_Win[Floating Chat Window]
        UI_Tray[System Tray Daemon]
        UI_Modal[Security Confirmation Modal]
        UI_HotKey[Win32 Global Hotkey Hook]
    end

    subgraph Layer2 ["Layer 2: Speech & Acoustic Grounding"]
        SP_Capture[Audio Capture: 16 kHz Mono PCM]
        SP_VAD[Silero VAD v5: 200ms Pre / 350ms Post Buffer]
        SP_STT[faster-whisper Large-v3-Turbo INT8 CPU]
        SP_Lexicon[Dynamic Lexicon & Context Prompt Biasing]
        SP_TTS[Piper TTS ONNX + SentenceSplitter Streaming]
    end

    subgraph Layer3 ["Layer 3: Security & Zero-Trust Firewall"]
        SEC_Firewall[Deterministic 3-Tier Permission Matrix]
        SEC_DualLLM[Dual-LLM Quarantine: Privileged vs Unprivileged]
        SEC_Sandbox[Subprocess Path & Command Sandboxing]
    end

    subgraph Layer4 ["Layer 4: Cognitive Core & Reliability (Gravitas)"]
        COG_Coordinator[Task Coordinator & Session State]
        COG_Invariants[The 6 Gravitas Invariants Engine]
        COG_Subagents[Plan, Explore, Verify Specialized Roles]
    end

    subgraph Layer5 ["Layer 5: Model Gateway & Inference Routing"]
        GW_Router[Model Gateway: Local Ollama vs Cloud OpenRouter]
        GW_PLD[Prompt Lookup Decoding & Flash Attention Config]
        GW_Stream[SSE Token Streaming & Context Compaction]
    end

    subgraph Layer6 ["Layer 6: Tool Execution & Protocol Bridge"]
        TOOL_MCP[Model Context Protocol Client & Server Manager]
        TOOL_UIA[Direct COM Windows UI Automation Engine]
        TOOL_CDP[Chrome DevTools Protocol Browser Bridge]
        TOOL_OS[Win32 API: Volume, Screenshot, App Launcher]
    end

    subgraph Layer7 ["Layer 7: Hybrid Persistent Memory"]
        MEM_Short[Working Context Window Buffer]
        MEM_FTS[SQLite FTS5 + BM25 Full-Text Search]
        MEM_Embed[FastEmbed BGE-Small CPU Dense Embeddings]
        MEM_Facts[Structured JSON User Facts & Preferences]
    end

    subgraph Layer8 ["Layer 8: Hardware & Runtime Management"]
        HW_Affinity[Intel P-Core / E-Core Thread Dispatcher]
        HW_VRAM[GPU VRAM Watchdog & KV Cache Quantization]
        HW_Watchdog[Process Watchdog & Crash Auto-Recovery]
    end

    Layer1 --> Layer2
    Layer1 --> Layer3
    Layer2 --> Layer4
    Layer3 --> Layer4
    Layer4 --> Layer5
    Layer4 --> Layer6
    Layer4 --> Layer7
    Layer5 --> Layer8
    Layer6 --> Layer8
```

---

## 2. End-to-End Command Execution Lifecycles

### A. Voice Interaction Flow (Sub-400ms TTFA)

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant Mic as Audio Ring Buffer
    participant VAD as Silero VAD v5
    participant STT as faster-whisper Large-v3-Turbo
    participant Lex as Dynamic Lexicon Generator
    participant Core as Cognitive Core (Gravitas)
    participant LLM as Ollama (Qwen 2.5 7B)
    participant Splitter as SentenceSplitter
    participant TTS as Piper TTS (ONNX)
    participant AudioOut as sounddevice Playback

    User->>Mic: Speaks command (Push-to-Talk or Hotkey)
    Mic->>VAD: Stream audio frames (16kHz PCM)
    VAD->>VAD: Detect speech onset (prepend 200ms pre-buffer)
    VAD->>VAD: Detect silence (append 350ms post-buffer)
    VAD->>STT: Hand complete speech chunk
    Lex->>STT: Provide active 224-token context prompt
    STT->>Core: Emit high-fidelity transcribed text
    Core->>LLM: Stream prompt to Ollama (FlashAttn + Q8 KV + PLD)
    
    loop Token Streaming
        LLM-->>Splitter: Stream generated tokens
        Splitter->>Splitter: Detect sentence clause boundary (e.g. ".")
        Splitter->>TTS: Immediately dispatch Clause 1 to Piper
        TTS->>AudioOut: Stream PCM audio chunk (Time-to-First-Audio ~380ms)
        AudioOut-->>User: User hears assistant begin speaking!
    end
```

---

### B. Tool Execution & Human-in-the-Loop Security Flow

```mermaid
sequenceDiagram
    autonumber
    actor User
    participant LLM as Privileged LLM
    participant Core as Gravitas Coordinator
    participant Firewall as Deterministic Firewall
    participant Modal as PySide6 Confirmation Dialog
    participant Tool as Target System Tool (UIA / OS)
    participant Verifier as Gravitas Verifier

    LLM->>Core: Emit structured tool call: sys_execute_command("git pull")
    Core->>Firewall: Check command & path against 3-Tier Policy
    Firewall->>Firewall: Evaluates risk: Classified as Tier 3 (Dangerous)
    Firewall->>Modal: Trigger modal: "Approve shell command: git pull?"
    Modal-->>User: Display action, command diff, and risk score
    User->>Modal: Clicks "Approve"
    Modal-->>Firewall: Confirmed by User
    Firewall->>Tool: Execute command in sandboxed subprocess
    Tool-->>Verifier: Return exit code 0, stdout, stderr
    Verifier->>Verifier: Check Invariant 3: Validate observable evidence
    Verifier-->>Core: Mutation verified: Contract criterion met
    Core-->>LLM: Feed tool result back into context
```

---

## 3. Hybrid Persistent Memory Architecture

To keep idle RAM footprint negligible and eliminate expensive external database services, S.H.A.M.U. deploys a **zero-daemon 4-tier memory hierarchy**:

```mermaid
graph LR
    subgraph MemoryHierarchy ["Zero-Daemon 4-Tier Memory Hierarchy"]
        TierA["Tier A: Working Context<br/>In-memory rolling buffer (last 8-16 turns)"]
        TierB["Tier B: Structured Facts<br/>Fast JSON Key-Value store (user preferences)"]
        TierC["Tier C: Lexical Search<br/>SQLite FTS5 + BM25 (zero-RAM full-text)"]
        TierD["Tier D: Semantic Retrieval<br/>FastEmbed BGE-Small (CPU ONNX, ~8ms)"]
    end

    Query[User Query] --> TierA
    Query --> TierC
    Query --> TierD
    TierC --> RRF[Reciprocal Rank Fusion]
    TierD --> RRF
    RRF --> ContextInject[Compact Context Injection in LLM Prompt]
```

### 1. Tier A: Active Working Context Window
- In-memory rolling buffer maintained by the Python process.
- Tracks the last 8 to 16 conversation turns.
- Uses **Context Compaction**: when the working buffer exceeds 4,000 tokens, older turns are summarized into compact semantic bullet points and committed to SQLite, keeping active VRAM consumption minimal.

### 2. Tier B: Structured Fact Store (`data/facts.json`)
- High-priority key-value store for immutable user preferences, nicknames, project directory paths, and authorized software profiles.
- Always injected as a concise 100-token system header:
  ```json
  {
    "user_name": "Developer",
    "primary_os": "Windows 11 Home",
    "active_projects": ["D:/PROJECTS/S.H.A.M.U", "D:/PROJECTS/disha"],
    "voice_activation": "Push-to-Talk (Ctrl+Shift+Space)"
  }
  ```

### 3. Tier C: Lexical Full-Text Search (SQLite FTS5 + BM25)
- Stored in `data/shamu_memory.db` using Python's built-in `sqlite3`.
- **FTS5 Virtual Table:** Indexes every previous conversation turn, tool output, and document chunk.
- **BM25 Scoring:** Computes instant lexical relevance scores with **0.0 ms idle RAM overhead**.
- Configured with `PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA cache_size = -64000;` for microsecond-fast concurrent read/write operations.

### 4. Tier D: Semantic Vector Retrieval (FastEmbed CPU)
- Uses `fastembed` with the `bge-small-en-v1.5` model (quantized ONNX, 384 dimensions).
- Runs strictly on the Intel CPU using ONNX Runtime.
- **Execution Time:** ~8 ms per embedding generation.
- **RAM Footprint:** ~65 MB total memory.
- **Hybrid Fusion:** Results from BM25 and FastEmbed are blended using **Reciprocal Rank Fusion (RRF)**:
  $$\text{RRF\_Score}(d) = \sum_{m \in \{\text{BM25}, \text{Dense}\}} \frac{1}{60 + \text{rank}_m(d)}$$

---

## 4. Failure Recovery & Auto-Healing Pipelines

| Failure Scenario | Root Cause | S.H.A.M.U. Automated Recovery Mechanism |
|---|---|---|
| **Ollama Local Engine Crash / OOM** | Local 7B model ran out of VRAM or subprocess crashed | Watchdog detects broken connection, restarts Ollama service in background, restores KV cache, and temporarily routes active query to OpenRouter (cloud fallback). |
| **STT Hallucination / Noise Loop** | Background audio triggered VAD on non-speech | Dynamic noise floor gate checks RMS energy; if SNR < 6dB or text matches known Whisper hallucination strings (`"Thank you."`, `"[Music]"`), transcript is silently discarded. |
| **Tool Mutation Failure** | Target file locked or shell command exited non-zero | **Gravitas Invariant 4 triggers:** Prohibits byte-identical retry; captures stderr, adjusts arguments or path, and re-evaluates. If still failing, prompts user. |
| **Windows UIA Element Not Found** | Application window moved or UI control re-rendered | Controller invalidates COM cache, invokes `searchDepth=1` top-level window scan, and performs fuzzy name matching against known controls. |
| **TTS Audio Playback Device Disconnect** | Bluetooth headphones disconnected or audio device busy | Audio worker catches `sounddevice.PortAudioError`, falls back to default Windows Multimedia device, or defaults to text-only UI output. |

