# S.H.A.M.U. — Milestone 1: Implementation Report (The 5 Core Integration Repairs)

**Document ID:** `02_IMPLEMENTATION_REPORT`  
**Classification:** Authoritative Technical Implementation Report  
**Author:** Chief Engineering Coordinator  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c`  
**Baseline Checkpoint:** `92d3bed6f774dc3631bf2626e42bdf564bcedc21`  
**Date:** 2026-11-14  

---

## 1. Executive Summary

Milestone 1 successfully repairs the five severed integration wires identified during the Swarm F.2 Final Implementation Gate. Prior to Milestone 1, the individual subsystems (AgentOrchestrator, ExecutionFirewall, HybridRetriever, VoicePipeline, SQLiteMemoryStore) had passing unit tests in isolation, but were disconnected at key integration seams in both GUI and CLI runners.

With Milestone 1 complete:
1. `ExecutionFirewall` receives the active `SQLiteMemoryStore` in both GUI and CLI environments, enabling the agent to execute `search_local_history` without raising unconfigured memory errors (**DEF-01 / BND-16**).
2. `HybridRetriever` is wired into the CLI startup and turn execution path, retrieving curated declarative facts and wrapping them in `<retrieved_context integrity="untrusted">` boundary envelopes prior to LLM submission (**DEF-05 / BND-18**).
3. Active conversation sessions are atomically persisted to and restored from SQLite (`active_sessions` table), allowing multi-turn conversations with tool calls to survive application restarts (**DEF-04 / BND-23**).
4. `AgentWorker` in `src/shamu/app.py` streams incoming assistant text chunks to `SentenceSplitter` and non-blocking `voice_pipeline.tts.synthesize_stream`, routing audio chunks to hardware playback via `voice_pipeline.enqueue_audio` and un-muting the GUI (**DEF-02 / BND-28**).
5. The `/voice` mode in `src/shamu/cli.py` is unified through `AgentOrchestrator.run_turn()`, ensuring spoken user queries retain full tool execution capabilities subject to `ExecutionFirewall` policies and human approvals (**DEF-03 / BND-29**).

---

## 2. Detailed Technical Implementation

### 2.1 Repair M1.1: Firewall Memory Store Injection (Fixes DEF-01 / BND-16)

#### Problem
In `src/shamu/app.py` and `src/shamu/cli.py`, `ExecutionFirewall` was instantiated without passing `memory_store`. When the agent invoked `search_local_history`, the tool failed because `self.memory_store` on `ToolExecutor` was `None`.

#### Solution
- **`src/shamu/security/firewall.py`:**
  - Added class-level attribute `memory_store: Optional[Any] = None` on `ExecutionFirewall` for clean mock and spec introspection.
  - Updated `ToolExecutor.memory_store` property getter and setter to dynamically resolve `self._memory_store` or fallback to `self._firewall.memory_store`.
  - Updated `search_local_history` handler to support `search_lexical`, `search_memories`, and `search` on the underlying memory store, safely wrapping execution in `try/except` to return descriptive diagnostics rather than unhandled runtime crashes.
- **`src/shamu/app.py`:**
  - In `ShamuApp.__init__`: Injected `self.memory_store` into `self.firewall.memory_store` and `self.firewall.executor.memory_store`.
  - In `AgentWorker.__init__`: Added `memory_store` parameter and wired it into `self.firewall`.
- **`src/shamu/cli.py`:**
  - In `async_main()`: Initialized `SQLiteMemoryStore` before `ExecutionFirewall`, passing `memory_store=memory_store` to `ExecutionFirewall(approval_manager=..., memory_store=memory_store)`.
  - In `ShamuREPL.__init__`: Accepted `memory_store` and ensured `self.firewall.memory_store = self.memory_store`.

### 2.2 Repair M1.2: CLI HybridRetriever Integration (Fixes DEF-05 / BND-18)

#### Problem
`src/shamu/cli.py` did not import or instantiate `HybridRetriever`. As a consequence, while the GUI had factual recall from past memories, the CLI terminal assistant was completely unable to access curated facts.

#### Solution
- **`src/shamu/cli.py`:**
  - Imported `HybridRetriever`, `format_retrieved_context`, and `EmbeddingEngine`.
  - In `async_main()`: Instantiated `EmbeddingEngine(config=cfg.memory)` and `HybridRetriever(store=memory_store, embedding_engine=embedding_engine, config=cfg.memory)`. Passed `retriever` to `ShamuREPL`.
  - In `ShamuREPL.execute_turn(user_input)`:
    - Queries `self.retriever.retrieve(user_input, limit=3)` before executing the turn.
    - Formats retrieved memories using `format_retrieved_context(memories)`.
    - Inserts the formatted context envelope (`<retrieved_context integrity="untrusted">`) into `self.history[0]`.
    - Automatically refreshes the context envelope on subsequent turns without duplicate header accumulation.
  - In single prompt mode (`--prompt`): Also runs `retriever.retrieve(args.prompt, limit=3)` to prepend curated facts.

### 2.3 Repair M1.3: Active Conversation Session Persistence (Fixes DEF-04 / BND-23)

#### Problem
Active conversation sessions existed strictly in volatile process memory (`self.history`). Exiting or restarting either the GUI or CLI permanently destroyed all conversational context.

#### Solution
- **`src/shamu/memory/sqlite_store.py`:**
  - Added SQLite schema table in `_init_db()`:
    ```sql
    CREATE TABLE IF NOT EXISTS active_sessions (
        session_id TEXT NOT NULL,
        sequence INTEGER NOT NULL,
        role TEXT NOT NULL,
        content TEXT,
        name TEXT,
        tool_calls TEXT,
        tool_call_id TEXT,
        created_at REAL NOT NULL,
        PRIMARY KEY (session_id, sequence)
    );
    CREATE INDEX IF NOT EXISTS idx_active_sessions_id ON active_sessions(session_id);
    ```
  - Implemented async and synchronous persistence primitives:
    - `save_session(session_id, messages)` / `_sync_save_session`: Atomically replaces existing records for `session_id` within a `BEGIN IMMEDIATE` transaction, preserving message sequence, role, text content, serialized tool calls, and tool call IDs.
    - `load_session(session_id)` / `_sync_load_session`: Retrieves stored messages ordered by `sequence ASC` and reconstructs `ChatMessage` objects with accurate `Role`, `ToolCall`, and `tool_call_id`.
    - `clear_session(session_id)` / `_sync_clear_session`: Deletes stored records for `session_id` within a transaction.
- **`src/shamu/app.py`:**
  - In `ShamuApp.__init__`: Loads `default` active session from `self.memory_store`. Populates `self.worker.history` and reconstructs visual chat cards in `self.window` via `add_user_message` and `add_assistant_message`.
  - In `AgentWorker._process_chat()`: Persists `self.history` via `await self.memory_store.save_session(session_id, self.history)` upon turn completion.
  - Handles `/clear` by wiping in-memory history and calling `clear_session(session_id)`.
- **`src/shamu/cli.py`:**
  - In `ShamuREPL.__init__`: Loads active session from `self.memory_store` on startup.
  - In `ShamuREPL.execute_turn()`: Persists `self.history` to SQLite at the end of each turn.
  - In `ShamuREPL.handle_slash_command("/clear")`: Clears `self.history` and calls `self.memory_store._sync_clear_session(self.session_id)`.
- **`src/shamu/ui/window.py`:**
  - Added `add_assistant_message(text)` to restore assistant cards on startup.
  - Added `clear_messages()` to wipe all UI cards when `/clear` is entered.

### 2.4 Repair M1.4: GUI TTS Streaming Playback (Fixes DEF-02 / BND-28)

#### Problem
In `src/shamu/app.py`, `AgentWorker._process_chat()` received text chunks and emitted them to `UIBridge.chunk_received`, but never invoked TTS or sound hardware. The desktop GUI assistant was completely mute.

#### Solution
- **`src/shamu/app.py`:**
  - Imported `SentenceSplitter(min_clause_words=4)` from `shamu.speech.sentence_splitter`.
  - In `AgentWorker._process_chat()`:
    - Initialized `splitter = SentenceSplitter(min_clause_words=4) if self.voice_pipeline else None`.
    - On `TokenChunk`: Emitted UI bridge signal, fed token text to `splitter`, and for each completed sentence or clause, invoked `async for audio_chunk in self.voice_pipeline.tts.synthesize_stream(sentence)` and enqueued bytes via `self.voice_pipeline.enqueue_audio(audio_chunk)`.
    - On stream completion: Flushed remainder from `splitter.flush()` and synthesized remaining audio chunks.
    - On `TurnReset`: Called `await self.voice_pipeline.stop_playback()` and reset `splitter` to prevent stale/aborted speech on model failover retries.
    - On exception: Handled audio cleanup via `await self.voice_pipeline.stop_playback()`.
    - Protected all audio synthesis with `try/except` to ensure audio hardware anomalies never interrupt visual message delivery or tool execution.

### 2.5 Repair M1.5: CLI Voice Mode Orchestrator Routing (Fixes DEF-03 / BND-29)

#### Problem
In `src/shamu/cli.py`, the `/voice` command called `self.voice_pipeline.run_voice_turn()`, which directly called `self.gateway.stream_chat(conv_history)`. This completely bypassed `AgentOrchestrator` and `ExecutionFirewall`, stripping all tool execution capabilities from spoken interactions.

#### Solution
- **`src/shamu/cli.py`:**
  - Refactored `ShamuREPL.execute_turn()` to unify text and voice turns under `self.orchestrator.run_turn(self.history)`.
  - When `self.voice_mode` is enabled:
    - Assistant tokens streaming from `AgentOrchestrator` are printed to the terminal console while concurrently fed into `SentenceSplitter(min_clause_words=4)`.
    - Completed sentences are synthesized via `self.voice_pipeline.tts.synthesize_stream()` and queued via `self.voice_pipeline.enqueue_audio()`.
    - When `ToolRequested` occurs, terminal displays `⚡ Executing <tool>...`.
    - Tool calls execute under `ExecutionFirewall` policies with full approval manager prompts.
    - When tools complete (`ToolExecuted`), results are appended to history and fed back to LLM for final synthesis.
    - At turn end, remaining audio buffer is flushed, and `await self.voice_pipeline.wait_for_playback()` ensures clean acoustic turn completion.

---

## 3. Files Modified and Scope Verification

| File Path | Nature of Modification | Lines Added/Changed |
| :--- | :--- | :--- |
| `src/shamu/security/firewall.py` | Class attribute `memory_store = None`; dynamic property fallback; `search_local_history` error handling; `_focus_window` enumeration fix. | +31 lines |
| `src/shamu/memory/sqlite_store.py` | Schema `active_sessions` table and index; `save_session`, `load_session`, `clear_session` (async & sync). | +130 lines |
| `src/shamu/app.py` | Memory store injection into firewall; active session load on startup and save on turn; `SentenceSplitter` streaming TTS; `/clear` handling. | +94 lines |
| `src/shamu/cli.py` | `HybridRetriever` & `EmbeddingEngine` initialization; memory store injection into firewall; unified `/voice` orchestrator routing; active session load & save. | +89 lines |
| `src/shamu/ui/window.py` | Added `add_assistant_message` and `clear_messages`; `/clear` trigger in `add_user_message`. | +17 lines |
| `tests/test_milestone1_integration.py` | 8 dedicated integration tests covering M1.1 through M1.5. | +285 lines (new file) |

---

## 4. Invariant Preservation

1. **Safety Invariants (M0):**
   - Zero termination of `explorer.exe` or host processes.
   - `WindowsProcessGuard` Job Object limits (2.0 GB commit ceiling, 512 MB per-process) strictly preserved.
2. **Three-Tier Memory Architecture:**
   - Raw conversation turns archived by `ContextCompactor` remain unvectorized (lexical FTS5 only).
   - FastEmbed vector embeddings remain reserved strictly for curated declarative facts.
3. **ExecutionFirewall Boundaries:**
   - All tool invocations in both GUI and CLI (text or voice) route through `authorizer.authorize_tool_call()` and `executor.execute()`.
   - Tier 2 tools require interactive approval; Tier 3 tools require double confirmation.
4. **On-Demand Lifecycle:**
   - No background resident daemons or autostart registry keys introduced.
   - 0 MB RAM lingering on application exit.
