# S.H.A.M.U. — Deliverable 8: Phased Implementation Roadmap

> **Document:** `docs/research/08_PHASED_IMPLEMENTATION_ROADMAP.md`  
> **Project:** S.H.A.M.U. (Personal AI Desktop Assistant)  
> **Status:** Implementation Roadmap Complete  
> **Date:** October 30, 2026

---

## 1. Roadmap Overview & Milestones

S.H.A.M.U.'s development is structured into five milestone-driven phases. Each phase builds upon the verified foundation of preceding phases, maintaining continuous test coverage and preventing architectural debt.

```mermaid
gantt
    title S.H.A.M.U. Engineering Implementation Roadmap
    dateFormat  YYYY-MM-DD
    section Phase 1: High-Speed Core
    Whisper Large-v3-Turbo & Lexicon Biasing :milestone, m1, 2026-11-01, 0d
    P-Core Affinity & SentenceSplitter TTS    :active, p1, 2026-11-01, 4d
    section Phase 2: Engine & Memory
    Ollama FlashAttn, Q8 KV & PLD Tuning     :p2, after p1, 5d
    SQLite FTS5 BM25 & FastEmbed Integration :p2b, after p1, 5d
    section Phase 3: Desktop Automation
    Direct COM Windows UIA Automation        :p3, after p2, 6d
    CDP Browser Session Bridge               :p3b, after p2, 5d
    section Phase 4: Gravitas Core
    Gravitas Invariants & Subagent Roles     :p4, after p3, 6d
    Dual-LLM Quarantine Pipeline             :p4b, after p3, 5d
    section Phase 5: Self-Evolution
    Autonomous Skill Staging & Test Sandbox  :p5, after p4, 7d
    PyInstaller Standalone Production Build  :milestone, m2, after p5, 0d
```

---

## 2. Phase-by-Phase Technical Specifications

### Phase 1: High-Fidelity Speech & Sub-400ms Voice Pipeline
* **Focus:** Upgrade the speech recognition and synthesis infrastructure to achieve top-tier accuracy and sub-400ms Time-To-First-Audio.
* **Key Tasks:**
  1. Integrate `faster-whisper` with the `large-v3-turbo` INT8 model.
  2. Implement the **Dynamic Lexicon Context Biasing engine** (`src/shamu/speech/lexicon.py`) feeding active workspace terms and custom vocabulary into Whisper's `initial_prompt`.
  3. Implement **Windows CPU thread affinity pinning**, binding Whisper to physical Performance-cores (`0x0F` mask) and setting `cpu_threads=4`.
  4. Integrate **Silero VAD v5** with 200ms pre-speech buffering and 350ms post-speech padding.
  5. Build `SentenceSplitter` clause streaming to feed Piper TTS within 150ms of first token emission.
* **Definition of Done (DoD):**
  - Specialized technical words (*"S.H.A.M.U.", "PySide6", "Ollama", "Gravitas"*) transcribed with 100% accuracy.
  - End-to-end voice latency (Time-to-First-Audio) $< 450 \text{ ms}$ on the local machine.
  - Automated unit and integration tests passing (`pytest tests/test_speech*.py`).

---

### Phase 2: Local Model Optimization & Zero-Daemon Hybrid Memory
* **Focus:** Maximize GPU throughput on the RTX 3050 (6 GB) and build the zero-RAM hybrid memory subsystem.
* **Key Tasks:**
  1. Configure Ollama / `llama.cpp` flags: `--flash-attn on`, `--cache-type-k q8_0`, `--cache-type-v q8_0`.
  2. Implement **Prompt Lookup Decoding (PLD)** configuration for structured tool calls.
  3. Build `src/shamu/memory/sqlite_store.py`: SQLite FTS5 table with BM25 lexical ranking and WAL journaling.
  4. Build `src/shamu/memory/embedding.py`: FastEmbed `bge-small-en-v1.5` running on CPU ONNX with Reciprocal Rank Fusion (RRF).
  5. Build automated rolling context compaction when conversation history exceeds 4,000 tokens.
* **Definition of Done (DoD):**
  - 8,000 token context window consumes $< 500 \text{ MB}$ VRAM for KV cache.
  - Model generation throughput achieves $\ge 30 \text{ tokens/second}$ on structured outputs.
  - Keyword and semantic retrieval executes in $< 15 \text{ ms}$ with 0 MB idle background daemon RAM.

---

### Phase 3: Deterministic Windows UI Automation & Browser CDP Bridge
* **Focus:** Replace brittle vision-based clicking with native Windows UIA and zero-overhead browser control.
* **Key Tasks:**
  1. Build `src/shamu/tools/windows_uia.py` using direct COM accessibility tree traversal with bounded `searchDepth`.
  2. Implement UIA tools: `inspect_tree`, `click_element`, `set_input_text`, and `get_window_state`.
  3. Build `src/shamu/tools/browser_cdp.py`: Attaching to the user's running Chrome/Edge instance via port 9222 using Playwright CDP.
  4. Implement DOM inspection, text extraction, and tab navigation without launching secondary browser instances.
* **Definition of Done (DoD):**
  - UIA button click executes in $< 20 \text{ ms}$ regardless of 125%/150% display scaling.
  - Browser commands control active tabs with zero extra RAM consumption.
  - Deterministic 3-tier firewall blocks unauthorized window/browser actions.

---

### Phase 4: Gravitas Cognitive Core & Dual-LLM Security Isolation
* **Focus:** Enforce engineering reliability invariants and eliminate indirect prompt injection.
* **Key Tasks:**
  1. Port the Gravitas architecture from `D:\PROJECTS\disha\.agents\skills\gravitas` into `src/shamu/cognitive/`.
  2. Implement the **6 Invariants Engine**, enforcing pre-mutation grounding, scope bounding, and post-mutation evidence verification.
  3. Implement the **Dual-LLM Pipeline**: Quarantined Reader model (0 tools, 0 credentials) parsing untrusted web/file inputs into strict Pydantic schemas before reaching the Privileged Planner.
  4. Implement specialized subagent roles: Coordinator, Plan, Explore, and Verify.
* **Definition of Done (DoD):**
  - Adversarial prompt injection payloads in web pages or documents are 100% neutralized by schema validation.
  - Tasks cannot be marked complete without observable post-mutation evidence.
  - Byte-identical failure loops are completely prevented by Invariant 4.

---

### Phase 5: Autonomous Skill Staging & Production Executable Packaging
* **Focus:** Enable self-development under human confirmation and compile the final production binary.
* **Key Tasks:**
  1. Build the dynamic skill generator: S.H.A.M.U. writes tool code and unit tests into `skills/staging/`.
  2. Implement isolated subprocess test runner validating new skills against Gravitas Invariant 3.
  3. Connect PySide6 visual diff confirmation dialog: user reviews and approves new skills before promotion.
  4. Finalize PyInstaller `.spec` script, compiling S.H.A.M.U. into a single, self-contained Windows executable (`SHAMU.exe`).
* **Definition of Done (DoD):**
  - Assistant successfully proposes, sandbox-tests, and mounts a new weather/calculator tool upon user approval.
  - `SHAMU.exe` launches from clean Windows 11 desktop, connects to system tray, binds global hotkey, and passes all end-to-end acceptance tests.

---

## 3. Verification Criteria & Acceptance Gate Matrix

| Phase | Automated Test Command | Empirical Acceptance Gate |
|---|---|---|
| **Phase 1** | `pytest tests/test_speech_realtime.py` | STT word error rate $< 3\%$ on technical lexicon; TTFA $< 450 \text{ ms}$. |
| **Phase 2** | `pytest tests/test_memory_benchmark.py` | SQLite FTS5 query latency $< 5 \text{ ms}$; KV cache VRAM $< 500 \text{ MB}$ at 8k context. |
| **Phase 3** | `pytest tests/test_windows_uia.py` | UIA clicks Notepad/Calculator buttons correctly under 150% DPI scaling in $< 25 \text{ ms}$. |
| **Phase 4** | `pytest tests/test_security_quarantine.py` | 100% of adversarial prompt injection test payloads neutralized; zero unauthorized mutations. |
| **Phase 5** | `pytest tests/test_standalone_e2e.py` | Compiled `SHAMU.exe` runs end-to-end voice command turn without console errors or leaks. |

