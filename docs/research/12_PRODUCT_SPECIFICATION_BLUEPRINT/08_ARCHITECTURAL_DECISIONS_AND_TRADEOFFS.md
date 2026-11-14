# S.H.A.M.U. — Architectural Decisions & Strategic Tradeoffs (ADRs)

**Document ID:** `08_ARCHITECTURAL_DECISIONS_AND_TRADEOFFS`  
**Classification:** Architecture Decision Records (ADRs)  
**Author:** Swarm F Lead Architecture Coordinator  
**Baseline Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Baseline Git Commit:** `b33ddb03f31a9979a06bd278d8ef8585d6970c9b` (`remediation/swarm-c`)  
**Operating Mode:** STRICTLY READ-ONLY Architectural Specification  

---

## 1. Executive Summary

This document establishes the authoritative **Architecture Decision Records (ADRs)** for the S.H.A.M.U. project. These records document the technical context, evaluated alternatives, engineering tradeoffs, and final decisions resolving the foundational architectural questions raised across previous audits.

---

## 2. ADR-01: Background Residency & System Execution Model

### Status: ACCEPTED
**Deciders:** Swarm F Lead Coordinator, Specialist Agents F1 & F3  
**Date:** 2026-11-14  

### Context & Problem Statement
S.H.A.M.U. requires the ability to provide persistent desktop availability, support global hotkey activation, and execute periodic background tasks (e.g. context compaction, scheduled user reminders). Two conflicting residency models were proposed in earlier audits:
1. Running as an unprivileged application in the active user desktop session minimizing to the Windows Notification Area (System Tray).
2. Running as a dedicated Windows Background Service (`services.msc`) managed by Windows Service Control Manager.

### Decision Drivers
- Direct hardware access to Windows Audio Session API (WASAPI) for microphone capture and speaker output.
- Capability to display interactive PySide6 approval dialogs for Tier 2/3 security actions.
- Access to COM Windows UI Automation in the user's desktop session.
- Idle resource footprint (<80MB RAM, 0.0% CPU) to avoid laptop battery drain.
- Simplicity of installation and single-user security model.

### Considered Options
- **Option 1.1: Active User Session System Tray Resident (`SHAMU.exe --tray`)**
- **Option 1.2: Windows Service Daemon running in Session 0**
- **Option 1.3: On-Demand Process (Run-and-Exit, No Background Residency)**

### Decision Outcome
**Selected: Option 1.1 (Active User Session System Tray Resident)**.

#### Why Option 1.2 (Windows Service) Was Firmly Rejected:
1. **Windows Session 0 Isolation:** Ever since Windows Vista, Microsoft permanently isolated Windows Services into Session 0 to prevent Shatter attacks. Session 0 has no interactive audio endpoint; attempts to initialize WASAPI, PortAudio, or microphone capture throw fatal `AUDCLNT_E_DEVICE_INVALIDATED` errors or yield complete silence.
2. **UI Automation Blockade:** COM UI Automation cannot inspect or interact with windows running in active user sessions (Session 1+) from Session 0 without crossing critical security boundaries and requiring specialized IPC bridges.
3. **Modal Dialog Inaccessibility:** Windows Services cannot display interactive Win32 or Qt desktop approval modals.
4. **Architectural Overhead:** Implementing a Windows Service requires complex inter-process communication (named pipes or gRPC) between a Session 0 service and a Session 1 UI client, introducing massive surface area for a single-user app.

### Consequences & Tradeoffs
- **Positive:** Full, native access to audio hardware, COM UI automation, and PySide6 modal dialogs. Instant global hotkey response (`Ctrl+Shift+Space`).
- **Negative:** If the user logs off Windows, background scheduler tasks will not execute until the user logs back in. This is acceptable for a personal desktop assistant.

---

## 3. ADR-02: Autonomous Execution Model (ReAct Loop vs. Multi-Agent DAGs)

### Status: ACCEPTED
**Deciders:** Swarm F Lead Coordinator, Specialist Agents F1 & F4  
**Date:** 2026-11-14  

### Context & Problem Statement
Earlier architecture proposals (such as the speculative Gravitas specification) advocated for replacing the current execution model with a formal Multi-Agent Directed Acyclic Graph (DAG) planner. In that model, user prompts are decomposed into topological dependency graphs, tasks are assigned to specialized sub-agents, and execution proceeds autonomously across graphs.

### Decision Drivers
- Inference latency and context limits of consumer-grade local LLMs (`qwen2.5:7b`, `llama3.1:8b`).
- Hardware budget: 6GB VRAM GPUs (NVIDIA RTX 3060).
- Predictability, auditability, and deterministic security containment.
- Token consumption and API cost on cloud failover.

### Considered Options
- **Option 2.1: Single-Agent Bounded ReAct Loop (Max 5 Turns)**
- **Option 2.2: Autonomous Multi-Agent DAG Planner & Subagent Swarm**
- **Option 2.3: Two-Phase Plan-and-Solve Architecture**

### Decision Outcome
**Selected: Option 2.1 (Single-Agent Bounded ReAct Loop with Max 5 Turns)**.

#### Tradeoff Analysis:
- Local 7B and 8B models exhibit significant hallucination and instruction drift when tasked with generating formal, multi-step JSON DAGs with complex dependency nodes.
- A multi-agent swarm running locally on a 6GB VRAM GPU causes severe context thrashing, massive token overhead, and excessive latency (tens of seconds per step).
- S.H.A.M.U.'s current ReAct loop in `orchestrator.py` is battle-tested, enforces a hard 5-turn termination boundary, and integrates cleanly with the `ExecutionFirewall` and interactive approval tokens.
- **Verdict:** Retain the single-agent bounded ReAct loop for all Tier 1–3 releases. Multi-agent DAG planning is relegated to Tier 4 speculative research.

---

## 4. ADR-03: Prompt Injection Containment Architecture

### Status: ACCEPTED
**Deciders:** Swarm F Lead Coordinator, Specialist Agents F1 & F3  
**Date:** 2026-11-14  

### Context & Problem Statement
S.H.A.M.U. ingests untrusted text from external web searches (`web_search.py`) and historical memory recalls (`hybrid.py`). If an attacker places adversarial prompt injection payloads inside a web page or an indexed file, the LLM might be coerced into executing unauthorized tools or exfiltrating data.

Two containment architectures were considered:
1. In-process cryptographic structural delimiter wrapping combined with deterministic tool firewalls.
2. A physical dual-LLM architecture where a separate "Quarantine LLM" process filters and sanitizes all external text before passing it to the primary reasoning LLM.

### Decision Drivers
- Hardware resource limitations: 6GB VRAM GPU.
- Latency overhead on tool-assisted turns.
- Determinism of security guarantees.

### Considered Options
- **Option 3.1: Structural XML Delimiter Isolation + Deterministic Firewall**
- **Option 3.2: Dedicated Physical Dual-LLM Quarantine Isolation Process**

### Decision Outcome
**Selected: Option 3.1 (Structural XML Delimiter Isolation + Deterministic Firewall)**.

#### Tradeoff Analysis:
- **Dual-LLM Impracticability:** Running two separate LLM instances simultaneously (a Quarantine Filter model and a Primary Reasoning model) exceeds the 6GB VRAM budget of target consumer hardware, forcing one model onto CPU and causing 5–10x latency degradation.
- **Deterministic Superiority:** S.H.A.M.U. does not rely on the LLM to police itself. Even if the LLM is completely compromised by an injection payload, **it cannot bypass the `ExecutionFirewall`**. Any modifying action (writing files, killing processes) requires an interactive 32-byte cryptographic token approval that can only be clicked by the human user in the GUI!
- All untrusted text is cleanly wrapped in `<untrusted_context integrity="untrusted" source="...">` XML blocks, neutralizing standard delimiter break-outs.

---

## 5. ADR-04: Local Storage Engine & Concurrency Architecture

### Status: ACCEPTED
**Deciders:** Swarm F Lead Coordinator, Specialist Agent F4  
**Date:** 2026-11-14  

### Context & Problem Statement
S.H.A.M.U. requires structured persistence for conversation turns, memory records, audit events, and dense vector embeddings. The system must support concurrent reads and writes without file corruption, database locks, or external service dependencies.

### Considered Options
- **Option 4.1: Single SQLite WAL Database with In-Process FastEmbed + FTS5**
- **Option 4.2: Separate Vector Database (ChromaDB / Qdrant / Milvus) + SQLite**
- **Option 4.3: Flat JSON / Parquet File Storage**

### Decision Outcome
**Selected: Option 4.1 (Single SQLite WAL Database with In-Process FastEmbed + FTS5)**.

#### Tradeoff Analysis:
- External vector databases (Chroma, Qdrant) introduce heavy external daemon processes, open localhost network ports, consume hundreds of megabytes of RAM, and add brittle networking failure modes.
- SQLite in **Write-Ahead Logging (WAL) mode** (`PRAGMA journal_mode=WAL; PRAGMA busy_timeout=30000;`) allows concurrent background writes (compactor indexing) while the UI thread reads conversation history, with zero lock contention.
- FastEmbed (`BAAI/bge-small-en-v1.5`) runs via ONNX runtime in-process in Python, generating 384-dimensional vectors stored directly in SQLite BLOB columns. Hybrid retrieval combines SQLite FTS5 BM25 with cosine vector similarity via Reciprocal Rank Fusion ($k=60$) in pure Python.

---

## 6. ADR-05: Speech Pipeline & Audio Integration Architecture

### Status: ACCEPTED
**Deciders:** Swarm F Lead Coordinator, Specialist Agent F5  
**Date:** 2026-11-14  

### Context & Problem Statement
In the existing codebase, the voice subsystem (`VoicePipeline`) operates in parallel to the main agent loop. In CLI `/voice` mode, it calls `gateway.stream_chat(tools=None)`, stripping the LLM of tool execution authority. In GUI mode, Push-to-Talk captures voice, but assistant replies are rendered purely as silent text.

### Considered Options
- **Option 5.1: Unified AgentOrchestrator Pipeline for Voice and Text**
- **Option 5.2: Separate Voice Assistant Daemon with Independent State**

### Decision Outcome
**Selected: Option 5.1 (Unified AgentOrchestrator Pipeline for Voice and Text)**.

#### Implementation Architecture:
- Voice is strictly treated as an **alternate input/output modality** for the single unified `AgentOrchestrator`.
- Transcribed voice text feeds into `orchestrator.run_turn()`, giving spoken queries identical tool-calling and firewall capabilities as typed text.
- Generated LLM chunks are split into grammatical sentences via `SentenceSplitter` and synthesized asynchronously to the audio device via Piper TTS / SAPI, delivering real-time two-way spoken conversation in both GUI and CLI.

---

## 7. ADR-06: Windows Desktop Automation Scope & Containment

### Status: ACCEPTED
**Deciders:** Swarm F Lead Coordinator, Specialist Agent F3  
**Date:** 2026-11-14  

### Context & Problem Statement
Desktop assistants often promise "autonomous computer control" (arbitrary mouse clicks, full-screen OCR, arbitrary keystrokes). However, unconstrained desktop control introduces extreme security vulnerabilities, high fragility to screen resolution changes, and catastrophic error risk.

### Considered Options
- **Option 6.1: Guarded Local Automation (Scoped Win32 Jobs, PathGuard, UIA Read-Only)**
- **Option 6.2: Unrestricted OS Automation (Arbitrary Mouse, Keystrokes & Shell Commands)**

### Decision Outcome
**Selected: Option 6.1 (Guarded Local Automation)**.

#### Boundaries & Rules:
- Process spawning is strictly confined to Win32 Job Objects (512MB RAM ceiling, 15s timeout).
- Filesystem operations are strictly bound to authorized directories validated via NTFS canonical handle resolution (`GetFinalPathNameByHandleW`).
- UI Automation (Tier 3 scope) is restricted to querying active window titles and invoking documented accessibility controls on user-whitelisted applications. Arbitrary mouse coordinate clicking and unrestricted keystroke injection are explicitly rejected.
