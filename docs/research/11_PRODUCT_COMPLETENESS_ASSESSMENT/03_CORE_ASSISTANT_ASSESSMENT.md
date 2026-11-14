# S.H.A.M.U. — Core Assistant & Reasoning Capabilities Assessment

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/03_CORE_ASSISTANT_ASSESSMENT.md`  
**Author:** Chief Engineering Coordinator (Specialist Agent E1 Audit Report)  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. Scope & Investigated Artifacts

- **Primary Source Files**: `src/shamu/agent/orchestrator.py`, `src/shamu/app.py`, `src/shamu/cli.py`, `src/shamu/types.py`
- **Test Suites**: `tests/test_agent_orchestrator.py`, `tests/test_cli.py`, `tests/test_agent_worker_firewall.py`

---

## 2. Detailed Findings across Investigation Criteria

### 2.1 Multi-Turn Conversation Coherence & Context Retention
- **In-Session Coherence**: **IMPLEMENTED**. `AgentOrchestrator.run_turn()` standardizes multi-turn interaction across Desktop GUI (`AgentWorker`), CLI Interactive REPL (`ShamuREPL`), and CLI one-shot (`--prompt`). `ContextCompactor` conservatively estimates BPE tokens (~3.8 chars/token), isolates atomic assistant-tool turns (`group_messages_into_turns`), preserves the system prompt and the latest user turn, and prunes middle turns to prevent exceeding the 4,000-token context budget. Pruned turns are archived into SQLite.
- **Across-Session Retention**: **MISSING**. `history: List[ChatMessage]` is an ephemeral in-memory Python list in `AgentWorker` (`app.py:114`) and `ShamuREPL` (`cli.py:93`). No conversation session tables exist in SQLite. Exiting the desktop GUI or closing the terminal completely destroys conversation context, resetting dialogue history to `[]`.

### 2.2 Task Planning & Execution DAG
- **Status**: **MISSING (0% Implemented)**.
- **Evidence**: Inspection of `src/shamu/` confirms zero planning abstractions (`Planner`, `Task`, `DAG`, `PlanNode`, `ExecutionGraph`). S.H.A.M.U. operates purely as an immediate reactive assistant: each tool call emitted by the LLM is executed immediately and synchronously via `ExecutionFirewall.execute_tool()`, and results are fed directly back for the next streaming step. There is no intermediate plan generation, task decomposition, or dependency tracking.

### 2.3 Distinction of Planning, Execution, and Verification
- **Status**: **MISSING (Blind Trust in LLM Return Strings)**.
- **Evidence**: S.H.A.M.U. does not distinguish between requesting an action, attempting an action, successfully executing an action, and independently verifying the result.
- In `orchestrator.py:301-316`:
  ```python
  if hasattr(tool_result, "stdout") and hasattr(tool_result, "stderr"):
      res_str = tool_result.stdout
      if tool_result.stderr:
          res_str += f"\n[stderr]: {tool_result.stderr}"
  else:
      res_str = str(tool_result)
  ```
  This raw string is packaged into `ChatMessage(role=Role.TOOL, content=res_str)`. The system has zero post-condition state assertions (e.g., verifying that a file actually exists with the expected hash, or that a process is running). It relies 100% on the LLM's subjective interpretation of return strings.

### 2.4 Tool Failure Recovery & Retry Policies
- **Status**: **PARTIALLY IMPLEMENTED (Error Redaction Only, No Programmatic Re-plan)**.
- **Evidence**: Exceptions in tool execution (e.g. `PermissionDeniedError`, `ToolExecutionError`, OS errors) are safely caught, redacted against credential and path leaks via `sanitize_error_message()`, and converted into `Role.TOOL` messages. Runaway execution loops are strictly capped at `max_tool_turns=5` (forcing `tools=None` on turn 5 so the model must provide an explanatory text response). However, there are no programmatic retry decorators, parameter perturbation strategies, or rollback contracts.

### 2.5 Long-Running Tasks & State Persistence Across Restarts
- **Status**: **MISSING (0% Implemented)**.
- **Evidence**: No background task workers, asynchronous queues, or job checkpointing systems exist. Process executions under PowerShell are subject to strict Job Object timeouts (`process_guard.py`) and cannot run in the background detached from the active chat turn. The SQLite schema (`sqlite_store.py`) contains only `memories` and `embeddings` tables; there are no `tasks`, `jobs`, or `checkpoints` tables for active work.

### 2.6 Autonomous Execution vs Single-Turn Reactive Tool Calling
- **Status**: **PARTIALLY IMPLEMENTED (Turn-Bounded ReAct Loop Only)**.
- **Evidence**: Chained multi-tool calling within an active user turn is implemented up to 5 steps. However, autonomous agency is completely absent: the assistant cannot wake up on timers, cannot initiate tasks proactively, and cannot monitor system events.

---

## 3. Core Assistant Capability Scorecard

| Capability | Stated Requirement | Actual Implementation | Classification |
| :--- | :--- | :--- | :---: |
| Multi-turn in-session dialog | Seamless context maintenance | Bounded ReAct loop with `ContextCompactor` | **IMPLEMENTED** |
| Cross-session dialogue continuity | Persistent conversation history | Ephemeral RAM list; resets on exit | **MISSING** |
| Multi-step task planning | Task DAG and dependency decomposition | Immediate step-by-step tool execution | **MISSING** |
| State verification layer | Post-condition state assertions | Raw stdout/stderr string conversion | **MISSING** |
| Error recovery | Structured re-planning and retry | Sanitized error string injection | **PARTIALLY IMPLEMENTED** |
| Long-running task engine | Detached background job execution | Bounded synchronous process execution | **MISSING** |
