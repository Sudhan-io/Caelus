# S.H.A.M.U. — Architecture & Design Assessment

**Document**: 04_ARCHITECTURE_ASSESSMENT.md  
**Scope**: Repository Architectural Integrity & Modularity  
**Commit Baseline**: `218dbca`  
**Review Status**: Independent Principal Engineer Review  

---

## 1. Architectural Overview & Component Diagram

S.H.A.M.U. is designed as a local-first Windows 11 AI assistant. The current architecture partitions functionality into several top-level domains:

```
                      +-----------------------------+
                      |   Presentation / Drivers    |
                      |   - CLI (REPL / One-shot)   |
                      |   - Desktop GUI (PySide6)   |
                      +--------------+--------------+
                                     |
                                     ▼
                      +-----------------------------+
                      |  *Current Bottleneck*       |
                      |  Triplicated Agent Loop     |
                      |  (app.py vs cli.py x2)      |
                      +--------------+--------------+
                                     |
              +----------------------+----------------------+
              |                      |                      |
              ▼                      ▼                      ▼
    +-------------------+  +-------------------+  +-------------------+
    | Security Layer    |  | Tools System      |  | Memory Subsystem  |
    | - PathGuard       |  | - Filesystem      |  | - SQLite Store    |
    | - ProcessGuard    |  | - Process Control |  | - MiniLM Embed    |
    | - Audit Logger    |  | - Windows System  |  | - Hybrid Search   |
    +-------------------+  +-------------------+  +-------------------+
              |                      |                      |
              +----------------------+----------------------+
                                     |
                                     ▼
                      +-----------------------------+
                      | Peripherals & Speech Layer  |
                      | - SoundDevice (Capture)     |
                      | - Silero VAD (Activity)     |
                      | - Whisper (STT)             |
                      | - Piper / PowerShell (TTS)  |
                      +-----------------------------+
```

---

## 2. Key Architectural Deficiencies

### 2.1 The Triplication of the Cognitive Loop (Divergent Brains)
The single most glaring architectural weakness is that **there is no central `AgentCore` module**.
Instead, the core conversational execution loop is duplicated across:
1. `src/shamu/app.py:120-210` (`AgentWorker._process_chat`)
2. `src/shamu/cli.py:180-265` (`ShamuREPL.execute_turn`)
3. `src/shamu/cli.py:310-390` (CLI `--prompt` one-shot mode)

**Consequences**:
- Fixes applied to CLI are omitted in GUI (e.g., memory grounding and retrieval logic diverged).
- In `app.py`, tool argument parsing and exception catching quietly swallow critical runtime errors (`except Exception: pass`), whereas `cli.py` handles them differently.
- Tier-2 confirmation modals are wired via Qt signals in GUI, but via `click.confirm` in CLI without a common authorization abstraction.

### 2.2 God Classes & Responsibility Blurring
- **`ShamuApp` (`src/shamu/app.py`)**: Simultaneously acts as the Qt application lifecycle manager, the DI container, the window factory, the worker thread orchestrator, and the memory initializer.
- **`VoicePipeline` (`src/shamu/speech/pipeline.py`)**: Combines audio device enumeration, stream threading, VAD chunk analysis, Whisper inference dispatch, and TTS synthesis in a single monolithic controller.

### 2.3 Broken Inversion of Control & Silent Initialization Traps
In `src/shamu/app.py`, subsystems are instantiated inline inside `_init_memory()` with hardcoded configurations instead of utilizing dependency injection.
When signatures drift between `shamu.memory` and `shamu.app`, the compiler and runtime fail to raise immediate alerts because of broad try/except blocks:
```python
# Anti-pattern identified in src/shamu/app.py:380
try:
    self.memory_store = SQLiteMemoryStore(...)
except Exception:
    self.memory_store = None # Silently runs with broken capabilities
```

---

## 3. Target Architecture: Hexagonal / Clean Core

To achieve production stability, S.H.A.M.U. must adopt a clean decoupled architecture:

```
                         [ DRIVING ADAPTERS ]
              +------------------------------------------+
              |   PySide6 Desktop UI   |   CLI Driver    |
              +--------------------+---------------------+
                                   |
                                   ▼
              +------------------------------------------+
              |           APPLICATION CORE               |
              |     src/shamu/agent/orchestrator.py      |
              |  - Unified Turn Execution Loop           |
              |  - Streaming & Tool Delta Reassembly     |
              |  - Policy & Confirmation Port            |
              +--------------------+---------------------+
                                   |
                                   ▼
                        [ DRIVEN ADAPTERS ]
              +--------------------+---------------------+
              | Security Ports     | Tool Execution Port |
              | - WindowsPathGuard | - Sandboxed Tools   |
              | - ProcessGuard     | - Windows Actions   |
              +--------------------+---------------------+
              | Memory Port        | Peripheral Port     |
              | - SQLite / Vector  | - Voice Engine      |
              +--------------------+---------------------+
```

### Proposed Refactoring Steps:
1. **Create `src/shamu/agent/orchestrator.py`**:
   - Encapsulates `execute_turn(prompt, context, tools, confirmation_handler)`.
   - Emits standardized async events (`TurnStarted`, `TokenChunk`, `ToolRequested`, `ToolExecuted`, `TurnCompleted`).
2. **Standardize `ConfirmationHandler`**:
   - Protocol with `request_approval(tool_call) -> bool`.
   - CLI implements via stdin prompts; GUI implements via Qt modal dialogs.
3. **Fail-Fast Initialization**:
   - Eliminate blanket `except Exception: pass` during subsystem startup. An assistant must not pretend to have memory when its database failed to initialize.
