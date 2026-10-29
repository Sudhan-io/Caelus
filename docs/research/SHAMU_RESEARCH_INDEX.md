# SHAMU — Technical Intelligence & Architecture Research Index

> **Project:** SHAMU (Personal AI Desktop Assistant)  
> **Date:** October 29, 2026  
> **Target Environment:** Windows 11 Home 64-bit | Intel Core i5-12450HX (8C/12T) | 16 GB RAM | NVIDIA RTX 3050 Laptop GPU (6 GB VRAM) | ~476 GB SSD (~65 GB total free disk)  
> **Status:** Research-Only Phase Completed | Foundational Architectural Blueprint  

---

## 1. Executive Summary & Research Scope

SHAMU is envisioned as an autonomous, privacy-respecting, low-latency, and local-first personal AI desktop assistant for Windows 11. Unlike cloud-dependent corporate assistants that perpetually stream telemetry or consume continuous background resources, SHAMU is designed as an **on-demand desktop companion** that activates when needed, respects strict security boundaries, keeps private data local, and operates efficiently within the hardware constraints of a modern 6 GB VRAM laptop.

This research initiative was conducted under strict **read-only and research constraints**: no application code was modified, no unvetted packages were installed, and no system configurations were altered. The current repository (`D:\PROJECTS\S.H.A.M.U`) was verified as a pristine, newly initialized workspace, providing a greenfield opportunity to establish clean, modular software engineering patterns from day one without technical debt.

---

## 2. Target Hardware Environment & Baseline Specifications

The target machine specifications were empirically inspected and verified via Windows Management Instrumentation (WMI) and the NVIDIA System Management Interface:

| Component | Hardware Specification | Available / Usable Capacity | Architectural Implication for SHAMU |
| :--- | :--- | :--- | :--- |
| **Operating System** | Windows 11 Home Single Language 64-bit | Build 22631 / Current | Native Windows UI Automation (UIA) COM API, Windows Graphics Capture, Mica/Acrylic UI support. |
| **CPU** | 12th Gen Intel Core i5-12450HX | 8 Cores / 12 Threads (4 Performance Cores @ 4.4 GHz, 4 Efficient Cores @ 3.1 GHz) | Fast enough to run speech recognition (CTranslate2 INT8) and neural TTS (Piper) on CPU concurrently with zero GPU contention. |
| **System RAM** | 16.48 GB (DDR4/DDR5) | ~7.2 GB currently free at idle | Limits model offloading: running models larger than 8B partially in RAM risks aggressive Windows pagefile swapping. |
| **GPU & VRAM** | NVIDIA GeForce RTX 3050 Laptop GPU (75W TGP) | **6,144 MiB (6.0 GB VRAM)**, CUDA 13.5, Driver 621.01 | **Primary Hard Constraint.** Max model size: 7B quantized (Q4_K_M ~4.7 GB) or 3B (Q4_K_M ~2.0 GB). 14B models do not fit in VRAM. |
| **Storage** | 476 GB NVMe SSD partitioned as `C:` and `D:` | `C:` 200.6 GB (26.41 GB free) \| `D:` 274.11 GB (39.16 GB free) | **Strict Storage Budget.** Model weights and cache dirs (`.ollama`, HuggingFace) must be directed to `D:` to avoid filling the system drive `C:`. |
| **Runtimes Installed** | Python 3.12.x / 3.10.11, Node.js v24.15.0, Git 2.52.0, Ollama 0.40.3 | Native CLI tools active | Ollama is pre-installed; Python 3.12 is the primary environment. |

---

## 3. Master Research Document Catalog

The technical intelligence gathered during this phase is organized into the following specialized research documents:

```
d:\PROJECTS\S.H.A.M.U\
├── SHAMU_RESEARCH_INDEX.md                          # Master index and research roadmap (this document)
└── docs/
    └── research/
        ├── SHAMU_RESEARCH_INDEX.md                  # Mirror master index
        ├── ASSISTANT_PROJECT_COMPARISON.md          # In-depth teardown of 13 open-source assistant projects
        ├── COMPONENT_RESEARCH.md                    # Deep dive into LLMs, Speech, Memory, MCP, and Automation
        ├── SHAMU_ARCHITECTURE_PROPOSAL.md           # Proposed 8-layer modular architecture and Mermaid flows
        ├── SECURITY_REVIEW.md                       # STRIDE threat model, sandboxing, and permission tiers
        ├── RESOURCE_AND_PERFORMANCE.md              # VRAM/RAM math, quantization benchmarks, and latency
        ├── LICENSE_AND_DEPENDENCY_REVIEW.md         # Open-source licenses, copyleft risks, model weight terms
        └── SHAMU_IMPLEMENTATION_ROADMAP.md          # 5-phase prioritized build plan with acceptance criteria
```

### Document Directory & Summaries

1. **[`ASSISTANT_PROJECT_COMPARISON.md`](./ASSISTANT_PROJECT_COMPARISON.md)**
   * Rigorous examination of 10 primary open-source projects (**Dodaios / Personal Jarvis, eVi, OpenJarvis, Ari VoiceCommand, Samantha / ZenonAI, Jarvis by luccientertainment, OpenClaw, Leon, OpenVoiceOS, Interpreter Workstation**) plus 3 key supplementary frameworks (**Open Interpreter, Khoj, Jan**).
   * Compares module boundaries, model-provider abstractions, persistent memory, tool calling, speech pipelines, automation approaches, security postures, and licensing.
   * Concludes with an actionable comparison matrix and categorization: **Adopt**, **Adapt**, **Study Only**, or **Reject**.

2. **[`COMPONENT_RESEARCH.md`](./COMPONENT_RESEARCH.md)**
   * Granular technical analysis across 5 foundational component layers:
     * *Local Inference & Routing:* Ollama, OpenRouter, and OmniRoute (`diegosouzapw/OmniRoute`). Structured tool calling, streaming, and fallback.
     * *Agent Orchestration:* LangGraph vs. Semantic Kernel vs. Model Context Protocol (FastMCP) vs. Lightweight Custom Async Controller.
     * *Speech & Voice:* Faster-Whisper (CTranslate2 INT8), Silero VAD (ONNX Runtime CPU), and Piper Neural TTS (`OHF-Voice/piper1-gpl`). Push-to-talk state machine and sentence-level streaming synthesis.
     * *Memory & State:* Mem0 vs. SQLite FTS5 vs. Vector DBs. Demonstrates why embedded SQLite full-text search is optimal for SHAMU's initial scale.
     * *Windows Desktop Automation:* Pywinauto vs. Uiautomation (yinkaisheng) vs. Playwright browser control. Native accessibility tree navigation vs. coordinate clicking.

3. **[`SHAMU_ARCHITECTURE_PROPOSAL.md`](./SHAMU_ARCHITECTURE_PROPOSAL.md)**
   * Comprehensive 8-layer architectural specification: Desktop UI, Assistant Controller, Model Provider Gateway, Voice Pipeline, Tool Registry, Memory Store, Automation Engine, and Security Audit Logger.
   * Includes complete Mermaid diagrams: High-level System Architecture, Push-to-Talk Sequence Flow, and Tiered Tool Approval State Machine.
   * Defines decoupled Python Protocol/ABC interfaces enabling any module (e.g., swapping TTS or model backends) to be replaced independently.

4. **[`SECURITY_REVIEW.md`](./SECURITY_REVIEW.md)**
   * Full STRIDE threat model applied to desktop AI assistants.
   * Mitigations for direct and indirect prompt injection (web pages, documents, tool outputs).
   * Establishes a strict **3-Tier Permission Matrix** (Safe/Auto, Low-Risk/Audited, High-Risk/Interactive Confirmation).
   * Protection of Windows credentials via DPAPI/Keyring, preventing autonomous shell execution, and isolating untrusted browser execution.

5. **[`RESOURCE_AND_PERFORMANCE.md`](./RESOURCE_AND_PERFORMANCE.md)**
   * Precise VRAM and RAM allocation calculations for the RTX 3050 (6 GB VRAM) and 16 GB system memory.
   * Benchmarks model sizing: Qwen 2.5 7B (Q4_K_M ~4.7 GB VRAM) vs. Llama 3.2 3B (Q4_K_M ~2.0 GB VRAM) vs. 14B offloading.
   * Speech CPU offload strategy to preserve 100% of GPU memory for LLM generation.
   * Defines achievable latency targets: <500 ms VAD speech detection, <300 ms STT transcription, <1.2s LLM first token, and <250 ms TTS streaming start.

6. **[`LICENSE_AND_DEPENDENCY_REVIEW.md`](./LICENSE_AND_DEPENDENCY_REVIEW.md)**
   * Legal and licensing audit covering MIT, Apache 2.0, BSD, GPLv3, AGPLv3, and proprietary model licenses.
   * Resolves the GPLv3 boundary for Piper TTS via subprocess isolation.
   * Details model commercial rights: Qwen License (up to 100M MAU free commercial) and Meta Llama 3.2 Community License.
   * Supply chain security controls and automated dependency verification.

7. **[`SHAMU_IMPLEMENTATION_ROADMAP.md`](./SHAMU_IMPLEMENTATION_ROADMAP.md)**
   * Prioritized 5-stage implementation blueprint:
     * *Phase 0:* Project Setup, Type System & Configuration Core.
     * *Phase 1:* Dual Model Gateway (Ollama Local + OpenRouter Fallback) & Terminal REPL.
     * *Phase 2:* Push-to-Talk Speech Engine (Silero VAD + Faster-Whisper + Piper TTS).
     * *Phase 3:* Desktop UI (PySide6 / System Tray) & Tiered Tool Execution Engine.
     * *Phase 4:* Windows UI Automation & Safe Playwright Browser Automation.
     * *Phase 5:* SQLite FTS5 Memory, Hardening & Offline Resilience.
   * Detailed dependencies, acceptance tests, and risk checkpoints for every phase.

---

## 4. Source-Quality Hierarchy & Confidence Scoring

All evidence and recommendations in this research adhere to a strict source-quality hierarchy:

1. **Tier 1 (Authoritative Primary Sources):** Official project source code repositories, commit histories, GitHub issue trackers, and official documentation portals.
2. **Tier 2 (Official Release & Specification Data):** Release notes, PyPI/npm manifests, W3C/Microsoft architectural standards, and security advisories (CVE/NVD).
3. **Tier 3 (Technical Benchmark & Architecture Papers):** Peer-reviewed papers, vendor engineering blogs (e.g., HuggingFace, Anthropic, OpenAI, Meta AI), and reproducible local benchmarks.
4. **Tier 4 (Community Evaluations):** Developer forums, Reddit r/LocalLLaMA, and GitHub discussion threads (used strictly as supplementary verification).

### Confidence Classification
- **High Confidence (Verified):** Validated via active source inspection, official documentation, or local environment query on October 29, 2026.
- **Medium Confidence (Derived):** Standard engineering consensus supported by multiple consistent third-party implementations, awaiting local empirical test bench confirmation.
- **Low Confidence (Hypothetical):** Emerging features or unverified claims explicitly flagged for empirical validation in Phase 0/1.

---

## 5. Strategic Takeaways

1. **Avoid Heavyweight Agent Frameworks:** Monolithic frameworks like LangGraph, AutoGPT, or LangChain introduce excessive dependencies, steep breaking changes, and high runtime latency. A **lightweight custom async controller** (~500 lines of robust Python using `pydantic` and `asyncio`) combined with standard **Model Context Protocol (FastMCP)** provides vastly superior maintainability, transparency, and speed.
2. **Decouple Speech from GPU:** By running `faster-whisper` (INT8) and `piper` neural TTS entirely on the 8-core Intel i5-12450HX CPU, 100% of the 6 GB VRAM is reserved for the LLM. This prevents Out-Of-Memory (OOM) crashes and enables smooth concurrent voice generation.
3. **Push-to-Talk Over Continuous Listening:** Avoid continuous wake-word listening. It drains battery/power, introduces ambient false triggers, and presents privacy risks. Push-to-talk (via global hotkey or UI button) coupled with Silero VAD provides instantaneous, reliable interaction with zero idle CPU overhead.
4. **SQLite Over External Vector DBs:** At desktop scale (<100,000 interactions), SQLite with FTS5 (Full-Text Search) and structured JSON columns executes queries in under 2 ms with zero background daemon overhead. Vector databases (Chroma, Qdrant) should only be evaluated later if lexical and metadata search proves insufficient.
5. **Security as a First-Class Citizen:** Never grant an AI assistant unrestricted autonomous shell access. The 3-Tier Permission Matrix guarantees that high-risk actions (file deletion, command execution, elevated Windows controls) require explicit user approval.

