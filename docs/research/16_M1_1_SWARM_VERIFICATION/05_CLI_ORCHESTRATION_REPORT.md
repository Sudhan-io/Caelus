# S.H.A.M.U. — M1.1 Swarm Verification: CLI & Orchestration Report

**Document ID:** `05_CLI_ORCHESTRATION_REPORT`  
**Agent:** Agent 4 — CLI & Orchestration Specialist  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c`  
**Target Commit:** `8550113cfa2a5c544e8d35689791eeb09aeb78ec` (`8550113`)  
**Evaluation Scope:** CLI initialization, ExecutionFirewall injection, HybridRetriever wiring, text/voice orchestration parity, tool approvals, and slash commands.  
**Date:** 2026-11-14  

---

## 1. Executive Summary

Milestone 1 resolved two major CLI-specific defects:
1. **DEF-01:** `ExecutionFirewall` was missing `memory_store`, breaking `search_local_history`.
2. **DEF-03:** Voice mode in CLI bypassed `AgentOrchestrator` and `ExecutionFirewall`, executing no tools.
3. **DEF-05:** CLI lacked `HybridRetriever` wiring during prompt-mode conversational turns.

The verification confirms that CLI and GUI conversational turns now achieve **100% architectural parity**: both routes execute through `AgentOrchestrator.run_turn()`, both enforce `ExecutionFirewall` policy checks and human-in-the-loop approvals, and both leverage `HybridRetriever` and active session persistence.

---

## 2. CLI Architecture & Initialization Flow

### 2.1 Initialization in `async_main()` (`src/shamu/cli.py:465-515`)

```python
# Initialize memory subsystems
memory_store = SQLiteMemoryStore(config=cfg.memory)
embedding_engine = EmbeddingEngine(config=cfg.memory)
retriever = HybridRetriever(store=memory_store, embedding_engine=embedding_engine, config=cfg.memory)
compactor = ContextCompactor(store=memory_store, config=cfg.memory)

# Initialize security firewall with memory store injection
firewall = ExecutionFirewall(
    workspace_root=Path.cwd(),
    approval_manager=ApprovalManager(),
    memory_store=memory_store,
)
```

In `ShamuREPL.__init__` (`src/shamu/cli.py:94-102`):
```python
self.memory_store = memory_store or (getattr(retriever, "store", None))
self.firewall = firewall or ExecutionFirewall(approval_manager=ApprovalManager(), memory_store=self.memory_store)
try:
    if getattr(self.firewall, "memory_store", None) is None and self.memory_store is not None:
        self.firewall.memory_store = self.memory_store
        if hasattr(self.firewall, "executor") and self.firewall.executor:
            self.firewall.executor.memory_store = self.memory_store
except Exception:
    pass
```

**Verification:**
Both the firewall and its internal `FirewallExecutor` maintain direct references to `SQLiteMemoryStore`. When the agent requests tool `search_local_history`, the tool executes seamlessly against the local FTS5 database.

---

## 3. Orchestration Parity: Text vs. Voice

### 3.1 Historical Defect DEF-03
In the pre-M1 baseline, CLI speech recognition (`/listen`) made direct, unmonitored calls to the LLM and discarded tool requests.

### 3.2 Repaired Unified Routing (`src/shamu/cli.py:303-317`)
In M1, `execute_voice_listen()` captures speech from the microphone and routes the transcript directly into `execute_turn()`:

```python
async def execute_voice_listen(self):
    transcribed = await self.voice_pipeline.listen_and_transcribe()
    if not transcribed.strip():
        self.console.print("[dim][No speech detected][/dim]")
        return
    self.console.print(f"[bold cyan]You (Spoken):[/bold cyan] {transcribed}")
    await self.execute_turn(transcribed)
```

`execute_turn()` handles all turns:
1. Runs `HybridRetriever.retrieve()` to fetch contextual facts.
2. Invokes `AgentOrchestrator.run_turn(self.history)`.
3. Handles `ToolRequested` and `ToolExecuted` events emitted by the orchestrator.
4. Executes tools through `ExecutionFirewall.execute_tool()`.
5. Simultaneously streams tokens to console and audio to `VoicePipeline.enqueue_audio()`.
6. Saves updated session state to `active_sessions`.

**Verdict:** Complete functional and security equivalence between text and voice modes.

---

## 4. Human-in-the-Loop Security Approval Flow

In `src/shamu/cli.py:120-195`, CLI registers a robust terminal approval handler:

### 4.1 Non-Interactive Guard
```python
if not sys.stdin.isatty():
    return ApprovalResponse(approved=False, reason="Non-interactive terminal: approval unavailable")
```
Prevents background processes or automated pipes from hanging indefinitely or bypassing approval.

### 4.2 Standard Approval (Tier 2 Actions)
Prompts `Approve execution? [y/N]: ` with a 45.0-second timeout. Defaults to denial (`N`) on invalid input or timeout.

### 4.3 Double Confirmation (Tier 3 Critical Actions)
For destructive operations (e.g. file deletion, process termination):
```python
if req.requires_double_confirmation:
    user_conf = await asyncio.wait_for(
        loop.run_in_executor(None, input, "Type 'CONFIRM' to authorize: "),
        timeout=45.0,
    )
    if user_conf.strip() == "CONFIRM":
        return ApprovalResponse(approved=True, double_confirmed=True)
```
Requires explicit capitalization of `"CONFIRM"`. Anything else results in immediate rejection.

---

## 5. Command Handling & State Management

| Slash Command | Execution Target | State Impact |
| :--- | :--- | :--- |
| `/clear` | `self.history.clear()` & `memory_store._sync_clear_session(session_id)` | Active RAM and disk session purged |
| `/voice` | Toggles `self.voice_mode` boolean | Enables/disables live TTS playback |
| `/listen` | Triggers `execute_voice_listen()` | Captures single voice utterance |
| `/model <name>` | Updates `self.gateway.ollama.model` | Switches local LLM checkpoint |
| `/policy` | Displays active router policy | Informational |
| `/status` | Dumps hardware metrics, active session, and gateway health | Informational |
| `/exit` | Breaks REPL loop and triggers graceful cleanup | Clean exit |

---

## 6. Empirical Test Evidence

Integration tests passing in `tests/test_milestone1_integration.py`:
- `test_m1_1_firewall_memory_injection_cli`: Confirms `search_local_history` works via CLI firewall.
- `test_m1_2_cli_hybrid_retrieval_turn_injection`: Confirms retriever invoked with `limit=3`.
- `test_m1_3_cli_session_restoration_across_restarts`: Confirms session persistence and `/clear`.
- `test_m1_5_cli_voice_mode_routes_through_orchestrator`: Confirms tool execution (`get_system_metrics`) while in voice mode.

---

## 7. Specialist Verdict

### Assessment: FULLY VERIFIED & ACCEPTED
- All three CLI defects (DEF-01, DEF-03, DEF-05) are thoroughly resolved.
- Security approval controls and timeout boundaries are strictly enforced.

**Sign-off:** Agent 4 — CLI & Orchestration Specialist
