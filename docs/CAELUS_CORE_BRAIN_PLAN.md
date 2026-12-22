# CAELUS Core-Brain Hardening & Harness Upgrade Plan

> **Status:** Planned (NOT started — awaiting user approval)
> **Scope:** Core brain (`src/caelus/memory/`, `src/caelus/agent/`, `src/caelus/gateway/`, `src/caelus/core/service.py`, `src/caelus/companions/`) + offline local-4B eval harness (`tests/evals/`)
> **Target Hardware:** i5-12450HX · RTX 3050 6 GB VRAM · 16 GB RAM · Windows 11 · local `qwen3.5:4b` via Ollama
> **Methodology:** Fail-first TDD for every single fix. Smallest viable surgical diffs. Zero cloud dependency. Zero extra models in VRAM.

---

## Goal Description

Fix the verified bugs, latency multipliers, KV-cache busts, and memory-corruption issues found in the strict adversarial core-brain audit, and selectively integrate the 5 highest-ROI, lowest-overhead patterns verified from open-source harnesses (**Hermes Agent**, **Roamies**, **Pi (`pi-mono`)**, **OpenCode**, **OpenJarvis**).

### Architecture Target Flow

```mermaid
flowchart TD
    U[User Turn] --> G{Trivial Greeting?}
    G -->|Yes| S[Static Frozen System Snapshot]
    G -->|No| R["Hybrid Retrieval (min_relevance_score >= 0.30)"]
    R --> S
    S --> T["Local-4B Lite Tool Cap (<= 8 schemas)"]
    T --> O["Ollama /api/chat (native fields, num_ctx=4096, think=False)"]
    O --> P{"Bounded XML Tool Repair\n(<= 4096 char holdback)"}
    P -->|Tool Call| E["Firewall + Execution"]
    E --> C["Newest-First micro_compact\n(with hysteresis)"]
    C --> O
    P -->|Final Draft| K{"Gates (working_history only):\n1. Tight unfinished-turn nudge\n2. SelfCritique only if tools/RAG used"}
    K -->|Accepted| H["Persist single final assistant msg\nto SQLite history"]
    H --> BG["Post-turn extraction + GraphRAG\n(outside session lock)"]
```

---

## User Review Required

> [!IMPORTANT]
> **Uncommitted baseline changes:** The workspace currently has uncommitted fixes from earlier testing (companion single-source-of-truth, continuous `OutputStream` locking, `voice-ptt:<companion>` thread routing, `sanitize_for_speech()`, and safe `<MarkdownText>` rendering). Commit or keep those clean before starting Batch 1 so diffs stay easy to review.

> [!WARNING]
> **Default `num_ctx` change (Batch 2):** Changing the default local `num_ctx` on `<= 6.5 GB VRAM` from `8192` to `4096` reduces max single-turn context to keep `qwen3.5:4b` 100% GPU-resident with Tauri + Whisper open. Users who set `OLLAMA_KV_CACHE_TYPE=q8_0` in their Ollama server environment can still use `6144`–`8192`.

> [!NOTE]
> **Do NOT copy (explicit exclusions):**
> - No `SelfCritiqueGate` LLM reflection on `qwen3.5:4b`.
> - No second local model in VRAM (no separate compaction/judge LLM).
> - No OpenClaw Docker/WSL2/K8s sandbox runtime.
> - No OpenJarvis DSPy/LoRA loops locally.
> - No Roamies unsolicited periodic screenshot loop.
> - No global `think=True` for interactive companion chat.
> - No removing `ExecutionFirewall` / `AuditLedger` (keep CAELUS safety invariants).

---

## Open Questions

1. **Retrieval threshold calibration:** Start `min_relevance_score` at `0.30` (normalized RRF `[0..1]`) and tune with the Batch 3 20-turn golden eval harness, or do you prefer a slightly looser `0.20` initially?
2. **Batch 1 → 3 cadence:** Should each batch be verified, presented for review, and committed separately (recommended), or executed sequentially before a single review?

---

## Batch 1 — Correctness, Data Safety & Zero-Cost Latency Wins *(All Effort: S)*

> Highest ROI, lowest risk. Stops silent memory deletion, stops noise injection into every prompt, stops false-positive latency doubling, and stops polluting persisted SQLite chat history.

### 1.1 Stop silent unrelated-memory deletion on correction turns
#### [MODIFY] [extractor.py](file:///D:/PROJECTS/CAELUS/src/caelus/memory/extractor.py#L268-L280)
Current bug at line `278`:
```python
if (fact.subject_key and prev_subj == fact.subject_key) or prev.content.lower() != clean_content.lower():
    old_ids_to_supersede.append(prev.id)
```
The `or prev.content.lower() != clean_content.lower()` clause supersedes **every non-identical lexical hit** returned by `search_lexical(clean_content, limit=5)` (even across unrelated categories).

**Proposed change:**
- Require matching `category` (remove cross-category fallback for supersession).
- Only supersede when:
  1. `fact.subject_key` is non-empty and equals `prev_subj`, **OR**
  2. non-stopword token Jaccard overlap between `prev.content` and `clean_content` is `>= 0.6`.
- Add a tiny stdlib `_content_overlap(a: str, b: str) -> float` helper (≤ 12 lines).

**Fail-first test:** `tests/test_core_brain_batch1.py::test_correction_does_not_supersede_unrelated_facts`
- Seed `"I prefer dark mode in VS Code"` (`preference`) and `"I switched my tea to green tea"` (`fact`).
- Run `extract_and_store` on `"Actually I switched my editor to Neovim"`.
- Assert the tea fact is still active (NOT superseded).

---

### 1.2 Raise default `min_relevance_score` floor & compress anti-injection envelope
#### [MODIFY] [config.py](file:///D:/PROJECTS/CAELUS/src/caelus/config.py#L118)
#### [MODIFY] [hybrid.py](file:///D:/PROJECTS/CAELUS/src/caelus/memory/hybrid.py)
- Change `MemoryConfig.min_relevance_score` default from `0.0` to `0.30` (calibrated against normalized RRF `[0..1]`).
- Compress `ANTI_INJECTION_NOTICE` to a single crisp line (saves ~45–55 tokens on every prompt with retrieved context).
- Reuse `sanitize_memory_content` from `hybrid.py` inside [core_scratchpad.py](file:///D:/PROJECTS/CAELUS/src/caelus/memory/core_scratchpad.py#L11-L16) so delimiter escaping is identical across both stores.

**Fail-first test:** `tests/test_core_brain_batch1.py::test_irrelevant_query_injects_no_memories`
- Seed 5 memories about baking bread.
- Query `"What is the capital of France?"`.
- Assert `len(retrieved) == 0` and zero `<retrieved_context>` envelope is injected.

---

### 1.3 Fix false-positive `_is_unfinished_turn()` nudge & keep gate retries out of persisted `history`
#### [MODIFY] [orchestrator.py](file:///D:/PROJECTS/CAELUS/src/caelus/agent/orchestrator.py#L72-L85)
#### [MODIFY] [orchestrator.py](file:///D:/PROJECTS/CAELUS/src/caelus/agent/orchestrator.py#L816-L935)
- Tighten `_is_unfinished_turn(reply_text, has_active_tools: bool)`:
  - Return `False` when `not has_active_tools`.
  - Return `True` when `not stripped`.
  - Otherwise only return `True` if `len(stripped) < 160` AND (it ends with `:` OR matches a sentence-initial announcement `^(?:let me|i'll now|i will)\b` while excluding `"let me know"`).
- Do **not** append `final_asst` to `history` before gates run.
- Keep `stop_hook`, `critique_gate`, and truthfulness reprompts strictly in `working_history`. Append only the single accepted final `ChatMessage(role=Role.ASSISTANT, content=reply_text)` to `history` right before `TurnCompleted`.

**Fail-first tests:**
- `test_unfinished_turn_ignores_polite_closing`: `"Let me know if you want details."` with `active_tools=[read_file]` → `stream_chat` call count == `1`.
- `test_unfinished_turn_catches_short_action_announcement`: `"Let me inspect foo.py:"` with `active_tools=[read_file]` → call count == `2`.
- `test_critique_retry_does_not_pollute_persisted_history`: force critique fail once then pass → `history` has exactly `1` `Role.ASSISTANT` message and `0` messages containing `"SelfCritiqueGate rejected"`.

---

### 1.4 Skip `SelfCritiqueGate` on plain zero-tool / zero-retrieval chat
#### [MODIFY] [orchestrator.py](file:///D:/PROJECTS/CAELUS/src/caelus/agent/orchestrator.py#L855-L875)
- Gate `critique_gate.evaluate(...)` on `total_tool_calls_executed > 0 or has_retrieved_context`.
- Plain conversational replies (e.g. `"Show me an example FastAPI layout with app.py"`) skip path/URL verification with `0 ms` overhead.

**Fail-first test:** `test_critique_skipped_on_zero_tool_zero_rag_chat` — assert `critique_gate.evaluate` is NOT called and only 1 LLM turn executes.

---

### 1.5 Unify trivial-greeting detection & stop scanning benign `read_file` bodies for error keywords
#### [MODIFY] [service.py](file:///D:/PROJECTS/CAELUS/src/caelus/core/service.py#L1638-L1645)
#### [MODIFY] [orchestrator.py](file:///D:/PROJECTS/CAELUS/src/caelus/agent/orchestrator.py#L1066-L1079)
- Reuse one shared greeting detector covering 1–3 word greetings/acks (`"hi"`, `"hey"`, `"yo"`, `"sup"`, `"good morning"`, `"how are you"`, `"thanks"`, etc.) with zero workspace/question cues.
- Gate the substring tool-failure heuristic on `is_error`, `exit_code != 0`, or status-string tools (`uia_*`, `powershell_exec`, `run_build_tests`) — never scan `read_file` / `grep_search` / `search_*` file content for `"permission denied"`.

---

## Batch 2 — VRAM Safety, Ollama Payload Cleanup & KV-Cache Stability *(Effort: S–M)*

> Keeps `qwen3.5:4b` 100% GPU-resident on RTX 3050 6 GB and stops busting Ollama's prefix KV cache mid-session and mid-turn.

### 2.1 Clean native Ollama `/api/chat` payload & drop dead per-request options
#### [MODIFY] [ollama_provider.py](file:///D:/PROJECTS/CAELUS/src/caelus/gateway/ollama_provider.py#L252-L340)
- Remove duplicate/non-native keys from `/api/chat` payload:
  - Keep `keep_alive` **top-level only** (normalized via `_normalize_keep_alive`); remove raw `keep_alive` from `options`.
  - Remove top-level OpenAI-compat fields (`temperature`, `max_tokens`, `stream_options`, `reasoning_effort`) from native `/api/chat`; keep `think: False` (with optional per-call override) and `options: {num_ctx, temperature, num_predict}`.
  - Remove dead `flash_attention` / `cache_type_k` / `cache_type_v` from per-request `options` (document them as Ollama server env vars: `OLLAMA_FLASH_ATTENTION`, `OLLAMA_KV_CACHE_TYPE`).

**Fail-first test:** `tests/test_core_brain_batch2.py::test_ollama_native_payload_fields_only` — assert normalized `keep_alive` is top-level only, no dead fields in `options`, `options.num_predict == 256`, `think is False`.

---

### 2.2 Lower default `num_ctx` recommendation on `<= 6.5 GB VRAM`
#### [MODIFY] [resource_governor.py](file:///D:/PROJECTS/CAELUS/src/caelus/gateway/resource_governor.py#L90-L105)
#### [MODIFY] [config.py](file:///D:/PROJECTS/CAELUS/src/caelus/config.py#L130)
- Default `recommended_max_ctx = 4096` when `vram_total_gb <= 6.5` (keeping headroom for Windows DWM, Tauri, and Whisper alongside `qwen3.5:4b`). Allow `6144`–`8192` via explicit config override when `OLLAMA_KV_CACHE_TYPE=q8_0` is enabled on the Ollama server.
- Avoid unloading Ollama embedding models in `prepare_local_inference` when free VRAM is above `vram_elevated_free_gb`.

---

### 2.3 Freeze session memory snapshot *(Hermes Agent pattern)*
#### [MODIFY] [service.py](file:///D:/PROJECTS/CAELUS/src/caelus/core/service.py#L1602-L1636)
#### [MODIFY] [personality.py](file:///D:/PROJECTS/CAELUS/src/caelus/companions/personality.py#L271-L292)
#### [MODIFY] [core_scratchpad.py](file:///D:/PROJECTS/CAELUS/src/caelus/memory/core_scratchpad.py#L90-L105)
- Cache the rendered `USER.md` / `MEMORY.md` / `learned_traits` system block **per `session_id`** at session start (frozen snapshot) so mid-session writes never mutate `history[0]` and bust Ollama's KV cache. Refresh on explicit session reset or `/reload-memory`.
- Only record explicit style traits (`"keep it short"`, `"be brief"`, `"step by step"`, `"deep dive"`) in `extract_interaction_trait`, not single topic keywords (`"code"`, `"design"`, `"thanks!"`).
- On `CoreScratchpad.append_memory` overflow, return an explicit error message indicating the cap was reached instead of silently dropping line 0.

**Fail-first test:** `test_mid_session_trait_update_preserves_system_prefix_hash` — trigger `record_interaction_trait` mid-session; assert `history[0].content` stays byte-identical on the next turn.

---

### 2.4 Newest-first `micro_compact` with hysteresis & async post-turn extraction
#### [MODIFY] [orchestrator.py](file:///D:/PROJECTS/CAELUS/src/caelus/agent/orchestrator.py#L1098-L1110)
#### [MODIFY] [service.py](file:///D:/PROJECTS/CAELUS/src/caelus/core/service.py#L2092-L2120)
- Inside the tool loop, when `estimate_history_tokens(working_history) > dynamic_budget`, truncate the **newest** oversized `Role.TOOL` output first (targeting `dynamic_budget - 512` hysteresis) before rewriting older prefix tool messages.
- Move `memory_extractor.extract_and_store` + `graph_rag.index_text_entities` outside `async with self._get_session_lock(session_id):` into a bounded background task tracked per session so rapid follow-up turns never stall.

**Fail-first tests:**
- `test_micro_compact_preserves_older_tool_prefix_when_newest_truncation_suffices`
- `test_post_turn_extraction_does_not_block_next_turn` (2s mock extraction sleep; turn 2 starts in `< 100 ms`).

---

## Batch 3 — 4B Reliability, OSS Harness Upgrades & Eval Harness *(Effort: S–M)*

> Hardens `qwen3.5:4b` tool calling, adds the Roamies/Pi Lite tool profile, upgrades compaction (OpenCode pattern), fixes supervisor ceiling inheritance, and adds a 20-turn golden eval script (OpenJarvis pattern).

### 3.1 Bounded `<tool_call>` JSON repair & unclosed-tag stream flush
#### [MODIFY] [orchestrator.py](file:///D:/PROJECTS/CAELUS/src/caelus/agent/orchestrator.py#L202-L280)
- Add a bounded `_repair_tool_call_json(raw: str)` helper (strip markdown fences, strip trailing commas before `}/]`, fallback to `ast.literal_eval` only if result is a `dict`). Keep strict tool-name allowlist checks unchanged.
- Cap `_split_tool_call_stream_buffer` holdback at `4096` chars so an unclosed `<tool_call>` never stalls streaming until EOF.

**Fail-first test:** `test_xml_tool_call_repairs_trailing_comma_and_flushes_unclosed_tag`.

---

### 3.2 Local-4B "Lite" Tool Profile *(Roamies + Pi pattern)*
#### [MODIFY] [roles.py](file:///D:/PROJECTS/CAELUS/src/caelus/companions/roles.py#L111-L235)
#### [MODIFY] [service.py](file:///D:/PROJECTS/CAELUS/src/caelus/core/service.py#L2026-L2035)
- Cap local-4B tool definitions sent per turn to **`<= 8` orthogonal core schemas** (`read_file`, `write_file`, `edit_file`, `powershell_exec` for `architect`; core chat/memory/search tools for `companion`/`scholar`/`advisor`). Heavy UIA/browser/SoM tools activate only on explicit matching intent or via deferred `tool_search`.
- Keep full `ExecutionFirewall` / RBAC / `AuditLedger` gating intact.

**Fail-first test:** Assert `estimate_tools_tokens(selected_tools) <= 900` across 10 sample local-4B `companion` turns.

---

### 3.3 Structured Deterministic Handoff Summary *(OpenCode pattern)*
#### [MODIFY] [context_compactor.py](file:///D:/PROJECTS/CAELUS/src/caelus/memory/context_compactor.py#L148-L176)
- Upgrade `_build_deterministic_summary` to preserve exact state via regex with zero extra LLM calls:
  - `[Goal / Last Request]`
  - `[Files & Tools Touched]`
  - `[Recent Errors]`
  - `[Key Decisions]`
- Keep the recent token tail verbatim (atomic turn groups so `Role.TOOL` is never orphaned).

**Fail-first test:** Compact a 15-turn coding session containing `src/auth.py` and `AssertionError: token expired`; assert both exact strings survive in the summary.

---

### 3.4 Fix `SubagentSupervisor` parent session ceiling inheritance
#### [MODIFY] [supervisor.py](file:///D:/PROJECTS/CAELUS/src/caelus/agent/supervisor.py#L249-L285)
- Distinguish between a role's default allowlist and an explicit parent `session_allowed_ceilings` restriction; intersect child tools with `p_allow_ceil` when set instead of passing `allowed_tools=None`.

**Fail-first test:** Set `session_allowed_ceilings["parent"] = frozenset({"read_file"})`, delegate to `architect`, assert child cannot invoke `powershell_exec`.

---

### 3.5 20-Turn Golden Local-4B Eval Harness *(OpenJarvis + `hermes-compression-eval` pattern)*
#### [NEW] `tests/evals/golden_local_4b_eval.py`
- Reusable offline script scoring 20 representative local `qwen3.5:4b` turns against:
  - tool-call accuracy & XML-leak rate
  - false-positive `SelfCritiqueGate` & unfinished-turn nudge rate
  - retrieval precision (relevant vs irrelevant noise injection)
  - TTFT, generation tok/s, total latency
  - `ollama ps` GPU residency (`100% GPU` vs CPU offload)
- Emits a compact JSONL summary for before/after comparison of every change.

---

## Verification Plan

### Automated Tests
Run after each batch:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_core_brain_batch1.py -q
.\.venv\Scripts\python.exe -m pytest tests/test_core_brain_batch2.py -q
.\.venv\Scripts\python.exe -m pytest tests/test_core_brain_batch3.py -q
.\.venv\Scripts\python.exe -m pytest -q
```
Live eval (run outside sandbox with Ollama + `qwen3.5:4b`):
```powershell
.\.venv\Scripts\python.exe tests/evals/golden_local_4b_eval.py
```

### Manual Verification
1. Check `ollama ps` during a 4K turn with `CAELUS Workspace` + orb open → confirm `100% GPU` (no CPU spill).
2. Send `"What is the capital of France?"` → confirm zero unrelated notes retrieved in logs.
3. Say `"Actually I switched my editor to Neovim"` → confirm unrelated saved preferences remain intact in `data/memory.db`.
4. Test a multi-sentence reply ending with `"Let me know if you need anything else."` → confirm only **1** Ollama `/api/chat` call in `caelus.log`.
5. Test a coding question referencing `` `app.py` `` → confirm zero spurious critique retry in `caelus.log`.
