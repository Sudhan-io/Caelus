# S.H.A.M.U. — Open-Source Reference & Integration Provenance Audit

> **Audit Date:** October 30, 2026  
> **Auditor:** Independent Technical Integration & Provenance Reviewer  
> **Repository:** `D:\PROJECTS\S.H.A.M.U`  
> **Target Release:** `sudhan-io/S.H.A.M.U`  

---

## 1. Executive Summary

This provenance audit establishes the verifiable relationship between S.H.A.M.U. and the open-source projects cited in its research documentation ([`SHAMU_RESEARCH_INDEX.md`](file:///D:/PROJECTS/S.H.A.M.U/SHAMU_RESEARCH_INDEX.md), [`docs/research/02_OPEN_SOURCE_LANDSCAPE_ANALYSIS.md`](file:///D:/PROJECTS/S.H.A.M.U/docs/research/02_OPEN_SOURCE_LANDSCAPE_ANALYSIS.md), and [`docs/research/LICENSE_AND_DEPENDENCY_REVIEW.md`](file:///D:/PROJECTS/S.H.A.M.U/docs/research/LICENSE_AND_DEPENDENCY_REVIEW.md)).

Every reference project has been traced against actual imports, runtime dependencies, adapted algorithms, and test suites.

### Provenance Classification Key

- **Direct Dependency:** Installed via package manager (`pyproject.toml`) and imported directly at runtime.
- **Functional Integration:** External binary, CLI, or API service invoked over process or network boundaries.
- **Adapted Implementation:** Architectural patterns, schemas, or mathematical algorithms re-implemented in Python.
- **Architectural Adoption:** Design principles or constraints adopted conceptually without direct code reuse.
- **Research Reference Only:** Cited in literature reviews or comparisons; no code or runtime integration present.
- **Planned / Unverified:** Outlined in roadmaps but absent in current implementation.

---

## 2. Reference Project Provenance Register

| Project | Canonical URL | Maintainer / Org | License | Integration Category | S.H.A.M.U. Code Evidence | Attribution Requirement |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **OpenJarvis** | `https://github.com/open-jarvis/OpenJarvis` | Stanford Scaling Intelligence Lab | Apache-2.0 | **Adapted Implementation** | [`src/shamu/memory/sqlite_store.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/sqlite_store.py), [`src/shamu/speech/pipeline.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/pipeline.py) | Retain Apache 2.0 notice if distributing source bundles. |
| **OpenClaw** | `https://github.com/openclaw/openclaw` | OpenClaw Project | MIT | **Adapted Implementation** | [`src/shamu/memory/context_compactor.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/context_compactor.py), [`src/shamu/gateway/router.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/gateway/router.py) | Retain MIT copyright notice in third-party acknowledgments. |
| **Gravitas** | Local / `disha/.agents/skills/gravitas` | Sudhan D / Disha Architecture | MIT | **Architectural Adoption** | [`docs/research/02_OPEN_SOURCE_LANDSCAPE_ANALYSIS.md`](file:///D:/PROJECTS/S.H.A.M.U/docs/research/02_OPEN_SOURCE_LANDSCAPE_ANALYSIS.md) | Internal project lineage. |
| **Disha** | Local / `D:\PROJECTS\disha` | Sudhan D | Proprietary / Private | **Architectural Adoption** | [`data/lexicon.json`](file:///D:/PROJECTS/S.H.A.M.U/data/lexicon.json), [`src/shamu/ui/window.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/ui/window.py) | Internal project predecessor. |
| **Model Context Protocol** | `https://github.com/modelcontextprotocol` | Anthropic | MIT | **Architectural Adoption** | [`src/shamu/security/tool_registry.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/tool_registry.py) | Retain MIT notice for schema formats. |
| **faster-whisper** | `https://github.com/SYSTRAN/faster-whisper` | SYSTRAN | MIT | **Direct Dependency** | [`src/shamu/speech/stt.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/stt.py) | Include SYSTRAN copyright and MIT license. |
| **Silero VAD** | `https://github.com/snakers4/silero-vad` | Silero Team | MIT | **Direct Dependency** | [`src/shamu/speech/vad.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/vad.py) | Include Silero MIT license notice. |
| **Piper TTS** | `https://github.com/OHF-Voice/piper1-gpl` | Open Home Foundation / Rhasspy | GPL-3.0 | **Functional Integration** (Subprocess Pipe) | [`src/shamu/speech/tts.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/tts.py#L22-L43) | **Subprocess boundary isolation**; provide Piper source if binary is distributed. |
| **PySide6 (Qt)** | `https://www.qt.io` | The Qt Company | LGPL-3.0 | **Direct Dependency** (Dynamic Wheel) | [`src/shamu/ui/`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/ui/), [`src/shamu/app.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/app.py) | Dynamic linking via standard wheel satisfies LGPL-3.0. |
| **Ollama** | `https://github.com/ollama/ollama` | Ollama Inc. | MIT | **Functional Integration** (Local HTTP) | [`src/shamu/gateway/ollama_provider.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/gateway/ollama_provider.py) | Local REST client (`localhost:11434`). |
| **OpenRouter** | `https://openrouter.ai` | OpenRouter | Commercial API | **Functional Integration** (Cloud HTTPS) | [`src/shamu/gateway/openrouter_provider.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/gateway/openrouter_provider.py) | Cloud HTTPS client. |

---

## 3. Detailed Feature-Level Adoption Analysis

### A. OpenJarvis (`open-jarvis/OpenJarvis`)
* **Upstream Focus:** Local-first personal AI assistant framework developed by Stanford Scaling Intelligence Lab, featuring zero-daemon SQLite FTS5 BM25 memory, decoupled VoiceChannel, and multi-model routing.
* **Reason for Selection:** Demonstrated how to achieve sub-millisecond retrieval without hosting resource-heavy vector database daemons (Chroma/Milvus) on a consumer laptop.

| Original Feature | S.H.A.M.U. Implementation | Exact Evidence | Adoption Status | Missing Work / Gaps |
| :--- | :--- | :--- | :--- | :--- |
| **Zero-Daemon SQLite FTS5 Store** | Embedded SQLite with FTS5 virtual table, BM25 ranking, and WAL mode | [`src/shamu/memory/sqlite_store.py:27-142`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/sqlite_store.py#L27-L142) | **ADOPTED & VERIFIED** | Store is implemented and tested in unit suite, but not yet connected to `AgentWorker` or `MainWindow`. |
| **Decoupled VoiceChannel** | Asynchronous streaming pipeline separating capture, VAD, STT, and TTS | [`src/shamu/speech/pipeline.py:33-149`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/pipeline.py#L33-L149) | **ADOPTED & VERIFIED** | Functional in unit tests and CLI (`--voice`), but disabled in PySide6 GUI (`on_ptt_triggered` only emits status). |
| **Local / Cloud Model Engine** | Ollama local inference with OpenRouter failover routing policy | [`src/shamu/gateway/router.py:23-100`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/gateway/router.py#L23-L100) | **ADOPTED & VERIFIED** | Verified streaming chat and failover. |
| **Agent Trace Capture & Evaluation** | Trajectory logging and automated LLM self-evaluation | Not present in codebase | **RESEARCH REFERENCE ONLY** | No trajectory evaluation engine implemented. |

---

### B. OpenClaw (`openclaw/openclaw`)
* **Upstream Focus:** Autonomous desktop agent runtime emphasizing execution sandboxing, rolling conversation context compaction, and multi-client dispatch.
* **Reason for Selection:** Context window bounding algorithms and gateway/execution decoupling.

| Original Feature | S.H.A.M.U. Implementation | Exact Evidence | Adoption Status | Missing Work / Gaps |
| :--- | :--- | :--- | :--- | :--- |
| **Rolling Context Compaction** | `ContextCompactor` pruning oldest user/assistant turns while preserving system prompt | [`src/shamu/memory/context_compactor.py:18-72`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/context_compactor.py#L18-L72) | **ADOPTED & VERIFIED** | Implemented and tested; not integrated into `AgentWorker.history`. |
| **Execution Sandboxing** | Centralized gateway evaluating tool calls before execution | [`src/shamu/security/firewall.py:152-331`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L152-L331) | **PARTIALLY ADOPTED** | Firewall exists and verifies calls in test suite; bypassed/unwired in production `AgentWorker`. |
| **Multi-Client Gateway** | WebSocket/IPC router connecting multiple user interfaces | Single Qt UIBridge and CLI REPL | **NOT ADOPTED** | S.H.A.M.U. uses in-process Qt signals and asyncio queues instead of client-server sockets. |

---

### C. Gravitas (`disha/.agents/skills/gravitas`)
* **Upstream Focus:** Cognitive reliability runtime enforcing 6 architectural invariants (e.g. "completion needs evidence", "stay in declared scope", "never exact-retry a failure").
* **Reason for Selection:** Establishing an anti-hallucination, evidence-first engineering discipline.

| Original Feature | S.H.A.M.U. Implementation | Exact Evidence | Adoption Status | Missing Work / Gaps |
| :--- | :--- | :--- | :--- | :--- |
| **Invariant 2: Stay in Declared Scope** | `WindowsPathGuard` restricting file operations to declared workspace roots | [`src/shamu/security/path_guard.py:106-124`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/path_guard.py#L106-L124) | **ADOPTED & VERIFIED** | Handles NTFS junctions and ancestors; requires hardening against `CONIN$`/`CONOUT$`. |
| **Invariant 3: Completion Needs Evidence** | Audit ledger verifying exit code, stdout, and execution duration before confirming | [`src/shamu/security/firewall.py:259-330`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L259-L330) | **ADOPTED & VERIFIED** | Result and duration logged to HMAC-chained ledger. |
| **Subagent Hierarchy (Plan / Worker / Verify)** | Autonomous subagent delegation hierarchy | Single `AgentWorker` thread | **PLANNED / UNVERIFIED** | Multi-agent coordination planned for Phase 4; not currently present. |

---

### D. Model Context Protocol (MCP)
* **Upstream Focus:** Anthropic standard for declarative tool definitions, resource schemas, and structured client-side capability authorization.
* **Reason for Selection:** Universal schema standard for AI agent tools.

| Original Feature | S.H.A.M.U. Implementation | Exact Evidence | Adoption Status | Missing Work / Gaps |
| :--- | :--- | :--- | :--- | :--- |
| **JSON Schema Tool Descriptors** | `ToolCapability` dataclasses specifying parameters schema, required keys, and types | [`src/shamu/security/tool_registry.py:21-31, 57-219`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/tool_registry.py#L21-L31) | **ADOPTED & VERIFIED** | Implemented natively using Pydantic; full argument validation verified. |
| **Client-Side Authorization Gate** | Intercepting model tool calls before dispatch | [`src/shamu/security/firewall.py:192-257`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L192-L257) | **ADOPTED & VERIFIED** | Validates schema, tier, and path containment before asking for user approval. |
| **FastMCP Subprocess Servers** | External MCP server execution over stdio/SSE | In-process tool execution | **NOT ADOPTED** | Built as an in-process native firewall rather than external JSON-RPC daemons. |

---

### E. Piper TTS (`OHF-Voice/piper1-gpl`)
* **Upstream Focus:** Fast, local neural text-to-speech engine written in C++ and Python (GPL-3.0).
* **Reason for Selection:** High-speed local neural voice generation (< 50ms per sentence clause).
* **Legal Compliance Analysis:**
  Piper is licensed under **GPL-3.0**, a strong copyleft license. Integrating Piper via C-extension or dynamic in-process linking would obligate the surrounding application to be released under GPL-3.0.
* **Verification of Isolation:**
  Inspect [`src/shamu/speech/tts.py:22-43`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/speech/tts.py#L22-L43):
  ```python
  cmd = [self.piper_path]
  process = await asyncio.create_subprocess_exec(
      *cmd,
      stdin=asyncio.subprocess.PIPE,
      stdout=asyncio.subprocess.PIPE,
      stderr=asyncio.subprocess.DEVNULL,
  )
  ```
  S.H.A.M.U. interacts with Piper strictly across the OS process boundary over standard I/O pipes (`stdin` text in, `stdout` PCM audio out). Under standard FSF GPL interpretation, invoking a separate program as an external subprocess via command line and pipes does not create a combined or derivative work. S.H.A.M.U.'s core codebase retains its permissive MIT licensing.

---

## 4. Unused Dependencies & License Review

1. **`keyring` (MIT):**
   Used in [`src/shamu/config.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/config.py) and [`src/shamu/security/audit_ledger.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/audit_ledger.py). Backed by Windows DPAPI / Windows Credential Manager. Permissive, active, verified.
2. **`psutil` (BSD-3-Clause):**
   Imported in [`src/shamu/security/firewall.py:291`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/security/firewall.py#L291) for `get_system_metrics`. Permissive and verified.
3. **`fastembed` / `onnxruntime` (Apache-2.0 / MIT):**
   Used in [`src/shamu/memory/embedding.py`](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/embedding.py). Operates with graceful fallback when models are not downloaded. Permissive and verified.
4. **`PySide6` (LGPL-3.0):**
   Used for desktop UI. Dynamically loaded via standard PyPI binary wheels without modification, fulfilling LGPL-3.0 compliance.
5. **No Unused or Dormant Dependencies Detected:**
   Every package listed in `pyproject.toml` is exercised either by the speech, memory, security, or UI subsystems.

