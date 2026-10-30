# S.H.A.M.U. — Technical Intelligence & Master Research Index

> **Project:** S.H.A.M.U. (Personal AI Desktop Assistant)  
> **Status:** Research, Reverse-Engineering & Architecture Phase Complete  
> **Date:** October 30, 2026  
> **Canonical Master Report:** [`docs/research/SHAMU_MASTER_RESEARCH_REPORT.md`](./docs/research/SHAMU_MASTER_RESEARCH_REPORT.md)

---

## The 10 Master Research Deliverables

All findings, comparative evaluations, hardware co-design budgets, security threat models, and execution blueprints have been compiled into dedicated, modular documents in [`docs/research/`](./docs/research/):

1. **[`01_EXECUTIVE_SUMMARY_AND_VISION.md`](./docs/research/01_EXECUTIVE_SUMMARY_AND_VISION.md)** — Project vision, local vs. cloud trade-offs, and make-vs-buy justification for a bespoke modular controller.
2. **[`02_OPEN_SOURCE_LANDSCAPE_ANALYSIS.md`](./docs/research/02_OPEN_SOURCE_LANDSCAPE_ANALYSIS.md)** — Comprehensive comparative matrix of 10 open-source projects; reverse-engineering of Disha, Gravitas, OpenJarvis (Stanford), and OpenClaw.
3. **[`03_ARCHITECTURE_EVALUATION_AND_DECISION.md`](./docs/research/03_ARCHITECTURE_EVALUATION_AND_DECISION.md)** — Rigorous architectural evaluation comparing an OpenClaw/OpenJarvis fork vs. composed agent frameworks (LangGraph/Semantic Kernel) vs. a bespoke PySide6 controller.
4. **[`04_CAPABILITY_AND_SUBSYSTEM_MAP.md`](./docs/research/04_CAPABILITY_AND_SUBSYSTEM_MAP.md)** — Capability breakdown across Native Subsystems (Tier 1 Core), Modular MCP Plugins (Tier 2 Tools), and Delegated Subagents (Tier 3 Gravitas Roles).
5. **[`05_TARGET_ARCHITECTURE_SPECIFICATION.md`](./docs/research/05_TARGET_ARCHITECTURE_SPECIFICATION.md)** — Detailed 8-layer architecture diagram, sub-400ms voice turn lifecycle, zero-daemon hybrid memory, and auto-healing recovery pipelines.
6. **[`06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md`](./docs/research/06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md)** — Hardware budgeting for the Lenovo LOQ (i5-12450HX, 16 GB RAM, RTX 3050 6GB): Flash Attention, Q8 KV Cache, Prompt Lookup Decoding (PLD), and Intel P-Core affinity.
7. **[`07_SECURITY_SANDBOX_PERMISSION_ARCH.md`](./docs/research/07_SECURITY_SANDBOX_PERMISSION_ARCH.md)** — STRIDE threat matrix, 3-tier deterministic permission firewall, and the Dual-LLM quarantine architecture neutralizing indirect prompt injection.
8. **[`08_PHASED_IMPLEMENTATION_ROADMAP.md`](./docs/research/08_PHASED_IMPLEMENTATION_ROADMAP.md)** — Milestone-driven 5-phase engineering roadmap with empirical Definition of Done (DoD) criteria and automated acceptance tests.
9. **[`09_SELF_DEVELOPMENT_AND_SKILL_STRATEGY.md`](./docs/research/09_SELF_DEVELOPMENT_AND_SKILL_STRATEGY.md)** — Autonomous skill synthesis, AST safety parsing, isolated subprocess testing, Gravitas Invariant 3 verification, and PySide6 visual diff confirmation modals.
10. **[`10_PHASE1_EXECUTION_SPECIFICATION.md`](./docs/research/10_PHASE1_EXECUTION_SPECIFICATION.md)** — Concrete engineering blueprint for Phase 1: Faster-Whisper `large-v3-turbo` (INT8 P-core), dynamic lexicon biasing, pre/post-speech buffering, and sub-400ms streaming TTS.

---

## Target Machine Profile

* **Host System:** Windows 11 Home 64-bit
* **CPU:** 12th Gen Intel Core i5-12450HX (4 P-Cores @ 4.4 GHz + 4 E-Cores @ 3.1 GHz = 8C / 12T)
* **RAM:** 16.48 GB DDR5/DDR4 (~7.2 GB actively free)
* **GPU:** NVIDIA GeForce RTX 3050 Laptop GPU (6.0 GB GDDR6 VRAM, ~5.4 GB usable)
* **Storage:** 476 GB NVMe SSD (`C:` 200 GB, `D:` 274 GB)
