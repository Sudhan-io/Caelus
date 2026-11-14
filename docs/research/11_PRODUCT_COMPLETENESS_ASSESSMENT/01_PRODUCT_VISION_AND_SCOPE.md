# S.H.A.M.U. — Product Vision & Intended Scope

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/01_PRODUCT_VISION_AND_SCOPE.md`  
**Author:** Chief Engineering Coordinator, Swarm E  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. Product Vision Reconstruction

By synthesizing historical planning documents (`docs/plans/`), architectural whitepapers, configuration manifests, and production code in `src/shamu/`, the intended vision of **S.H.A.M.U.** (Secure Host-Automated Multimodal Utility) is reconstructed as follows:

> **The Intended Vision:**  
> A privacy-centric, local-first Windows 11 AI personal assistant that seamlessly unifies continuous voice interaction, local/cloud model intelligence, persistent memory, and secure host operating system automation within an airtight, tamper-evident security sandbox.

---

## 2. Capability Tier Breakdown

### Tier A: Explicitly Documented & Established Requirements
1. **Local-First Model Intelligence**: Primary local inference via Ollama (`qwen2.5-coder:7b`) with graceful cloud fallback to OpenRouter (`google/gemini-2.5-flash`), unified streaming, and turn-reset UI synchronization.
2. **Zero-Daemon Episodic & Semantic Memory**: Local SQLite storage with FTS5 BM25 lexical keyword matching, FastEmbed ONNX dense embeddings (`BAAI/bge-small-en-v1.5`), Reciprocal Rank Fusion (RRF), and context window compaction.
3. **Low-Latency Speech Pipeline**: Hardware-buffered push-to-talk audio capture, Silero VAD silence detection, Faster-Whisper local STT, and clause-streamed Piper/PowerShell TTS.
4. **Win32 Security Firewall & Sandboxing**: 3-tier capability permissions, handle-verified Windows path canonicalization (`WindowsPathGuard`), Win32 Job Object process sandboxing with CPU/RAM ceilings (`WindowsProcessGuard`), cryptographic approval tokens, and tamper-evident HMAC-SHA-256 audit logging.
5. **Native Windows Desktop UI & CLI**: PySide6 dark-mode floating chat desktop window with global hotkey (`Ctrl+Shift+Space`), system tray integration, and an interactive terminal CLI REPL.
6. **Standalone Windows Packaging**: Dual-target PyInstaller distribution (`SHAMU.exe` windowed GUI and `shamu-cli.exe` console) bundling native ONNX and PortAudio DLLs.

### Tier B: Implied Architectural Intentions (Partially Developed)
1. **True Autonomous Windows OS Automation**: Intended to manipulate desktop windows, run scripts, and control apps. In reality, strictly confined by `WindowsPathGuard` to the active project workspace, with PowerShell locked down to 11 safe read-only cmdlets.
2. **Conversational Memory & Continuous Personalization**: Intended to autonomously extract user facts, habits, and preferences. In reality, memory is only populated by dumping raw message turns when conversation history overflows the 4,000-token budget.
3. **Full-Duplex Conversational Voice**: Intended to feel like an ambient voice assistant. In reality, half-duplex push-to-talk with a 2.0s–4.5s turnaround, and speech output is completely omitted in the GUI.

### Tier C: Speculative Roadmap & Unimplemented Concepts
1. **Gravitas Cognitive Engine**: Formal 6-invariants verification, DAG-based task decomposition, and physical post-state verification. (Currently 0% implemented; exists purely as documentation).
2. **Dual-LLM Quarantine Architecture**: Unprivileged reader model sanitizing external inputs before passing to a privileged planner. (Currently 0% implemented; simple provider failover exists instead).
3. **Specialized Delegated Subagents**: Multi-agent coordination (Planner, Coder, Explorer, Verifier). (Currently 0% implemented; single-threaded linear ReAct loop exists).
4. **Background Proactive Intelligence**: Schedulers, cron tasks, system event monitors, and Windows toast notifications. (Currently 0% implemented; strictly reactive on-demand execution).
5. **Multimodal Perception**: Vision models, screenshot tools, OCR, and document attachments. (Currently 0% implemented; text-only payloads).

---

## 3. The Core Paradox of S.H.A.M.U.

The audit reveals a fundamental architectural duality:
- **Engineering Rigor & Security Foundations**: **90%+ Complete & Production-Grade**. The security firewall, Win32 Job Objects, path canonicalization, audit ledger, and test suite (477 passed) are impeccably engineered.
- **Product Completeness as an Autonomous Personal Assistant**: **~28% Complete**. It currently operates as an ephemeral, reactive desktop chatbot with sandboxed local tool execution, rather than an autonomous personal assistant operating in the background.
