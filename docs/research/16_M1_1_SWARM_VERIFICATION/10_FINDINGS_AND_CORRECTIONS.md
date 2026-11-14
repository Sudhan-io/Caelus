# S.H.A.M.U. — M1.1 Swarm Verification: Consolidated Findings & Corrections Register

**Document ID:** `10_FINDINGS_AND_CORRECTIONS`  
**Classification:** Canonical Verification Findings & Remediation Register  
**Coordinator:** Chief Engineering Coordinator (Consolidating Agents 1–8)  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c`  
**Target Commit:** `8550113cfa2a5c544e8d35689791eeb09aeb78ec` (`8550113`)  
**Date:** 2026-11-14  

---

## 1. Master Findings Register

| Finding ID | Title | Severity | Category | Affected Files | Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **M1.1-FIND-01** | `Role.SYSTEM` Contamination with Untrusted Retrieved Memory | **HIGH** | Security / Prompt Injection | `src/shamu/app.py:202-213`<br>`src/shamu/cli.py:223-234` | **Open — Condition for M2** |
| **M1.1-FIND-02** | Code Duplication in Turn Execution & Orchestration | **MEDIUM** | Architecture / DRY | `src/shamu/app.py:192-275`<br>`src/shamu/cli.py:214-290` | **Open — Scheduled for M2** |
| **M1.1-FIND-03** | Automated Audio Tests Rely Entirely on Test Doubles | **LOW** | Testing / Quality Assurance | `tests/test_milestone1_integration.py` | **Documented / Known Limitation** |
| **M1.1-FIND-04** | Spoken Voice Mode Cannot Approve Tier 2/3 Tools by Speech | **LOW** | UX / Voice Workflow | `src/shamu/cli.py:120-195` | **Documented / Planned for M3** |
| **M1.1-FIND-05** | Simultaneous CLI and GUI Collide on `session_id="default"` | **LOW** | Data Integrity / Concurrency | `src/shamu/app.py:172`<br>`src/shamu/cli.py:92` | **Open — Scheduled for M2** |

---

## 2. Detailed Finding Profiles & Remediation Blueprints

---

### M1.1-FIND-01: `Role.SYSTEM` Contamination with Untrusted Retrieved Memory

- **Severity:** **HIGH**
- **Reporting Specialists:** Agent 1 (Memory Security), Agent 8 (Adversarial Review)
- **Affected Source Lines:**
  - `src/shamu/app.py:202-213`
  - `src/shamu/cli.py:223-234`

#### Defect Analysis:
When `HybridRetriever` retrieves memories matching a user query, both GUI and CLI format the results via `format_retrieved_context()` into an XML-like envelope `<retrieved_context integrity="untrusted">` and then insert or append this string directly into `ChatMessage(role=Role.SYSTEM)`.

In modern instruction-tuned LLMs (ChatML, Llama 3, Mistral, Qwen), system prompts carry root instructional authority. Delimiters in plain text are formatting conventions, not structural sandboxes. An adversarial memory payload stored in SQLite (ingested from a document, website, or user note) placed inside `Role.SYSTEM` can override system instructions, disable tool safety boundaries, or trigger unintended tool invocations.

#### Remediation Blueprint (Mandatory for Milestone 2):
1. **Immutable System Instructions:** The `Role.SYSTEM` message must contain only the static developer persona, system instructions, and firewall boundaries. It must never be mutated or appended with dynamic external data.
2. **Untrusted Context at `Role.USER`:** Injected memories must be attached strictly to the untrusted user context channel (e.g. as a delimited preamble in `ChatMessage(role=Role.USER)`):
   ```python
   # Proposed clean pattern for Milestone 2
   if memories:
       context_str = format_retrieved_context(memories)
       composed_user_content = f"{context_str}\n\nUser Message: {user_text}"
       self.history.append(ChatMessage(role=Role.USER, content=composed_user_content))
   else:
       self.history.append(ChatMessage(role=Role.USER, content=user_text))
   ```
3. **Execution Condition:** This remediation must be executed as Task 1 of Milestone 2 prior to exposing advanced tool execution capabilities.

---

### M1.1-FIND-02: Algorithmic Duplication Between GUI and CLI

- **Severity:** **MEDIUM**
- **Reporting Specialists:** Agent 7 (Architecture), Agent 8 (Adversarial Review)
- **Affected Source Lines:**
  - `src/shamu/app.py:192-275`
  - `src/shamu/cli.py:214-290`

#### Defect Analysis:
Approximately 80 lines of identical logic are duplicated between `AgentWorker._process_chat()` and `ShamuREPL.execute_turn()`:
- Retrieval invocation, XML parsing, and history index manipulation.
- Instantiation of `SentenceSplitter(min_clause_words=4)`.
- Token chunk streaming, sentence feeding, and audio enqueuing.
- Sentence buffer flushing at turn conclusion.
- Saving session history to `SQLiteMemoryStore`.

This violates DRY principles and creates high maintenance overhead. If a change is made to audio streaming or prompt assembly in one file, it risks diverging from the other.

#### Remediation Blueprint (Scheduled for Milestone 2):
Extract a shared turn coordinator class `shamu.agent.turn_coordinator.TurnCoordinator`:
```python
class TurnCoordinator:
    """Shared execution engine for both GUI and CLI conversational turns."""
    def __init__(self, orchestrator, retriever, compactor, memory_store, voice_pipeline):
        ...
    async def prepare_turn(self, user_text: str, history: List[ChatMessage]) -> None:
        ...
    async def stream_turn(self, history: List[ChatMessage], voice_enabled: bool) -> AsyncIterator[TurnEvent]:
        ...
    async def finish_turn(self, session_id: str, history: List[ChatMessage]) -> None:
        ...
```
Both `app.py` and `cli.py` will delegate turn preparation, streaming, and persistence to this shared component.

---

### M1.1-FIND-03: Automated Audio Tests Rely Entirely on Test Doubles

- **Severity:** **LOW**
- **Reporting Specialists:** Agent 3 (Voice & Audio), Agent 6 (Regression & Tests), Agent 8 (Adversarial)
- **Affected Source Lines:**
  - `tests/test_milestone1_integration.py:273-350`
  - `tests/test_milestone1_integration.py:356-422`

#### Defect Analysis:
All automated integration tests mock `VoicePipeline.tts.synthesize_stream` and `sounddevice`. While this enables fast, deterministic CI execution on headless runners, it leaves physical Windows audio playback, PortAudio bindings, and Piper ONNX execution unverified by automated scripts.

#### Remediation Blueprint:
Create a dedicated manual verification script (`scripts/verify_hardware_audio.py`) for host verification on Windows workstations with live audio hardware. Mark automated CI tests with explicit `@pytest.mark.audio_mocked` documentation.

---

### M1.1-FIND-04: Spoken Voice Mode Cannot Approve Tier 2/3 Tools by Speech

- **Severity:** **LOW**
- **Reporting Specialists:** Agent 4 (CLI Orchestration), Agent 8 (Adversarial)
- **Affected Source Lines:**
  - `src/shamu/cli.py:120-195`

#### Defect Analysis:
In CLI `/voice` mode, if the model requests a high-risk tool requiring approval or double-confirmation, the CLI pauses for terminal standard input (`sys.stdin`). It does not speak the approval prompt, and cannot accept spoken voice authorization ("yes" or "confirm").

#### Remediation Blueprint (Planned for Milestone 3):
Implement a spoken approval dialogue: when an approval is requested during voice mode, speak the prompt via TTS (`"Tool X requires approval. Say 'approve' or 'cancel'"`), and listen for a voice response with high VAD confidence.

---

### M1.1-FIND-05: Simultaneous CLI and GUI Collide on `session_id="default"`

- **Severity:** **LOW**
- **Reporting Specialists:** Agent 2 (Session Persistence), Agent 8 (Adversarial)
- **Affected Source Lines:**
  - `src/shamu/app.py:172`
  - `src/shamu/cli.py:92`

#### Defect Analysis:
Both GUI and CLI default to `session_id="default"`. Because `_sync_save_session` uses `DELETE FROM active_sessions WHERE session_id = ?`, running both simultaneously causes turns from one interface to overwrite turns from the other.

#### Remediation Blueprint (Scheduled for Milestone 2):
Default GUI to `session_id="gui_default"` and CLI to `session_id="cli_default"`, or generate unique persistent session UUIDs stored in user configuration.

---

## 3. Implementation Gate Criteria for Milestone 2

Before starting any feature work in Milestone 2:
1. **Mandatory Condition 1:** The implementation plan for M2 must explicitly include **Task M2.0: Remediation of `Role.SYSTEM` Memory Contamination (M1.1-FIND-01)**.
2. **Mandatory Condition 2:** M2.0 must preserve all 488 passing tests and update `test_m1_2_cli_hybrid_retrieval_turn_injection` to assert that untrusted context is placed outside `Role.SYSTEM`.

**Sign-off:** Chief Engineering Coordinator
