# Agent 06 — Architecture & AI Engine Verification

**Swarm B | STRICTLY READ-ONLY | No code modified**

---

## 1. FINDING-P1-03 / W-02 — Triplication of the Agent Cognitive Loop ✅ CONFIRMED

### Evidence

The streaming tool-delta reassembly algorithm is copy-pasted **verbatim** in three separate locations:

| # | File | Lines | Context |
|---|------|--------|---------|
| 1 | `src/shamu/app.py` | 165–270 | `AgentWorker._process_chat` (GUI QThread) |
| 2 | `src/shamu/cli.py` | 189–277 | `ShamuREPL.execute_turn` (interactive REPL) |
| 3 | `src/shamu/cli.py` | 443–535 | `run_async` single-prompt mode (non-REPL) |

### Core logic duplicated across all three

The following ~40-line block is structurally identical in all three loops (variable names differ cosmetically):

```python
# Identical in all 3 locations:
while turns < max_turns:
    completed_tool_calls: List[ToolCall] = []
    current_streaming_call: Optional[ToolCall] = None
    response_chunks: List[str] = []

    async for chunk in gateway.stream_chat(history, tools=tools):
        if chunk.reset_turn:
            response_chunks.clear()
        if chunk.text_delta:
            ...append / emit...
        if chunk.is_tool_call and chunk.tool_call_delta:
            tc = chunk.tool_call_delta
            if current_streaming_call is not None:
                is_prev_complete = is_complete_json_object(current_streaming_call.arguments)
                is_diff_id   = bool(tc.id   and current_streaming_call.id   and tc.id   != current_streaming_call.id)
                is_diff_name = bool(tc.name and current_streaming_call.name and tc.name != current_streaming_call.name)
                is_diff_distinct = is_prev_complete and not tc.arguments.startswith(current_streaming_call.arguments)
                if is_diff_id or is_diff_name or is_diff_distinct or (...):
                    completed_tool_calls.append(current_streaming_call)
                    current_streaming_call = tc.model_copy()
                else:
                    ...merge fields...
            else:
                current_streaming_call = tc.model_copy()
    if current_streaming_call is not None:
        completed_tool_calls.append(current_streaming_call)
```

### `is_complete_json_object` — also duplicated, with diverging implementations

| Location | Signature | Pre-filter |
|----------|-----------|-----------|
| `app.py:57` | `is_complete_json_object(text: str)` | Checks `startswith("{")` **and** `endswith("}")` before `json.loads` |
| `cli.py:28` | `is_complete_json_object(s: str)` | No pre-filter — calls `json.loads` directly |

The two functions are **semantically different**: a JSON array `[1,2,3]` returns `False` from both but via different code paths. Any future fix applied to one implementation will silently diverge from the other.

### Deduplication cache — present only in GUI loop

`app.py` carries a `executed_id_cache: Dict[str, str]` dedup guard for hallucinated repeated tool IDs. This safety mechanism is **absent** in both CLI loops (`cli.py:189` and `cli.py:443`), meaning the CLI paths could double-execute tools if the model hallucinates duplicate tool call IDs across turns.

### No `AgentCore` / `AgentOrchestrator` exists

Grep across the entire `src/shamu/` tree confirms **zero** references to:
- `AgentCore`, `AgentOrchestrator`
- `cognitive_loop`, `CognitiveLoop`
- Any unified turn-runner abstraction

**Verdict: CONFIRMED. The P1-03/W-02 finding is accurate. Three independent, copy-pasted cognitive loops with diverging helper functions and inconsistent deduplication guards.**

---

## 2. W-03 — `ExecutionFirewall` God Class ✅ CONFIRMED

`src/shamu/security/firewall.py` is **535 lines** and conflates at least **five distinct responsibilities** in a single class:

| Responsibility | Location in file | Proper layer |
|---|---|---|
| Capability lookup & prohibited check | `execute_tool` lines 185–210 | `ToolRegistry` |
| Argument schema validation | `execute_tool` lines 212–225 | `ToolRegistry` |
| Path security authorization (×2 — TOCTOU double-check) | lines 228–249, 300–314 | `WindowsPathGuard` |
| Interactive tiered approval gate | lines 251–277 | `ApprovalManager` |
| Two-phase write-ahead audit logging | lines 279–335 | `AuditLedger` |
| **Concrete file I/O execution** (`read_file`, `write_file`, `append_file`, `list_directory`, `delete_file`) | `_dispatch_tool_execution` lines 417–500 | Should be separate `FileToolExecutor` |
| **Concrete process execution** (`kill_process`, `powershell_exec`) | lines 502–531 | Should be `ProcessToolExecutor` |
| **Win32 window management** (`focus_application`, `_focus_window`) | lines 339–407 | Should be `UIToolExecutor` |
| **psutil metrics** (`get_system_metrics`) | lines 455–460 | Should be `SystemToolExecutor` |
| **Memory search** (`search_local_history`) | lines 462–478 | Should be `MemoryToolExecutor` |

The `_dispatch_tool_execution` method (lines 409–531) is a 120-line `if/elif` chain implementing **seven different domain executors**. This is a textbook God Class.

**Additional coupling note:** `ExecutionFirewall.__init__` takes an optional `memory_store` argument (line 89) — a memory subsystem dependency injected into a security firewall. This cross-cutting concern confirms the God Class pattern.

**Verdict: CONFIRMED. W-03 is accurate. `ExecutionFirewall` has at least 10 responsibilities and embeds concrete I/O for every tool domain.**

---

## 3. W-04 — Conflicting `PermissionTier` Schemas ✅ CONFIRMED

Two independent `PermissionTier` enums exist with **different values and semantics**:

### `src/shamu/security/tool_registry.py` lines 8–12
```python
class PermissionTier(str, Enum):
    TIER_1_READ_ONLY  = "TIER_1_READ_ONLY"   # Read-only / autonomous within bounds
    TIER_2_MUTATION   = "TIER_2_MUTATION"     # Reversible mutation → Interactive approval
    TIER_3_HIGH_IMPACT = "TIER_3_HIGH_IMPACT" # Destructive / shell → Double confirmation
    PROHIBITED        = "PROHIBITED"          # Hard deny
```

### `src/shamu/security/firewall.py` lines 41–46
```python
class PermissionTier(str, Enum):
    TIER_1_AUTO         = "TIER_1_AUTO"         # Safe / Read-Only → Auto executed
    TIER_2_AUDITED      = "TIER_2_AUDITED"      # Low-Risk Reversible → Executed and logged
    TIER_3_CONFIRMATION = "TIER_3_CONFIRMATION" # High-Risk → User modal confirmation mandatory
    PROHIBITED          = "PROHIBITED"          # Outright forbidden
```

### Runtime collision evidence

`firewall.py` imports the registry enum under an alias to avoid a name clash:
```python
# firewall.py line 19
from shamu.security.tool_registry import (
    PermissionTier as RegistryPermissionTier,
    ...
)
```

Then uses both in the same execution path. The `evaluate_tool_call` (backward-compat) method returns `firewall.PermissionTier` values (`TIER_1_AUTO`, etc.). The main `execute_tool` path uses `RegistryPermissionTier` (`TIER_1_READ_ONLY`, etc.). These two schemas are **not interchangeable** — a string value from one is not a valid member of the other. Any code that serializes/deserializes tier values from audit logs and compares against either enum will silently fail to match.

**Verdict: CONFIRMED. W-04 is accurate. Two divergent, non-interchangeable `PermissionTier` enums coexist with an alias import papering over the collision at runtime.**

---

## 4. Dual-LLM Quarantine / Gravitas — ✅ COMPLETELY ABSENT / UNIMPLEMENTED

Full-text grep across all 37 `.py` files in `src/shamu/` for:
- `gravitas`, `Gravitas`, `GravitasEngine` → **1 hit only**: `src/shamu/speech/lexicon.py:15` — a TTS pronunciation lexicon word list entry (`"Gravitas"` as a proper noun for TTS). Zero architectural meaning.
- `dual_llm`, `DualLLM`, `quarantine`, `Quarantine`, `secondary.*llm`, `llm.*secondary`, `DualModel` → **zero hits**.
- `AgentCore`, `AgentOrchestrator` → **zero hits**.

There is **no secondary LLM, no quarantine layer, no sanitization pipeline, no Dual-LLM architecture** anywhere in the codebase. The only "Gravitas" reference is a TTS pronunciation hint.

**Verdict: CONFIRMED ABSENT. Dual-LLM Quarantine / Gravitas is completely unimplemented. The concept exists only as a product name in the TTS lexicon.**

---

## Summary Table

| Finding | ID | Status | Severity |
|---|---|---|---|
| Triplication of cognitive loop (3 copy-paste loops, diverging dedup/helpers) | P1-03 / W-02 | ✅ CONFIRMED | P1 |
| `ExecutionFirewall` God Class (10 responsibilities, 535 lines) | W-03 | ✅ CONFIRMED | P1 |
| Dual `PermissionTier` enums with incompatible schemas | W-04 | ✅ CONFIRMED | P1 |
| Dual-LLM Quarantine / Gravitas completely absent | — | ✅ CONFIRMED ABSENT | Arch gap |

**All four Swarm A architecture findings are verified accurate. No false positives identified.**

---

*Report produced by archverify (Agent 06) — read-only investigation, no source files modified.*
