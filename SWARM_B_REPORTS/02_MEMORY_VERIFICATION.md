# S.H.A.M.U. — Swarm B Deliverable 02: GUI Memory Verification Report

**Document:** `SWARM_B_REPORTS/02_MEMORY_VERIFICATION.md`  
**Agent:** Agent 02 — GUI Memory Subsystem Verification  
**Commit Baseline:** `218dbca`  
**Date:** November 14, 2026  
**Status:** Complete — 100% Empirically Verified (P0 / Critical Defect Confirmed)  

---

## 1. Executive Summary & Verdict

Agent 02 conducted an in-depth forensic investigation into the memory subsystem across both Desktop GUI (`src/shamu/app.py`) and CLI (`src/shamu/cli.py`) runtimes, as well as the unit test suite (`tests/test_app_integration.py` and `tests/test_agent_worker_firewall.py`).

### Verification Verdict:
**`FINDING-P0-01` / `W-01` (Complete Silent Memory Death in Desktop GUI): 100% EMPIRICALLY CONFIRMED (P0 / CRITICAL).**

In the desktop GUI runtime (`src/shamu/app.py`):
1. **Fatal Constructor Mismatches in `ShamuApp.__init__` (lines 368-382):**
   - `SQLiteMemoryStore(db_path=self.cfg.memory.sqlite_path)` raises `AttributeError` because `MemoryConfig` has no attribute `sqlite_path` (actual attribute is `db_path`). Even if corrected to a path string, `SQLiteMemoryStore.__init__(self, config: MemoryConfig)` expects `config`, not `db_path`.
   - `HybridRetriever(self.memory_store, self.embedding_engine)` raises `TypeError` because it passes only 2 positional arguments, whereas `HybridRetriever.__init__(self, store, embedding_engine, config)` requires 3 positional arguments (missing `config`).
   - `ContextCompactor(self.memory_store, self.embedding_engine, max_context_tokens=self.cfg.memory.max_context_tokens)` raises `AttributeError` because `MemoryConfig` has no attribute `max_context_tokens` (actual attribute is `context_token_budget`). Furthermore, `ContextCompactor.__init__(self, store, config)` takes only 2 arguments (`store` and `config`); passing `embedding_engine` corrupts the arguments and passing `max_context_tokens` raises `TypeError`.
2. **Silent Nullification via Blanket Exception Handler:**
   - Lines 377-382 wrap these constructor calls in an unchecked `try ... except Exception:`, which catches the fatal errors and silently nullifies all memory components:
     ```python
     self.memory_store = None
     self.embedding_engine = None
     self.retriever = None
     self.compactor = None
     ```
   - No log entry, error, or warning is produced. The GUI starts up in a completely amnesic state.
3. **Dead-Code Non-Existent Method Call in `AgentWorker._process_chat` (lines 136-148):**
   - Even if `retriever` were somehow initialized, `AgentWorker._process_chat` attempts to invoke:
     `memories = await self.retriever.hybrid_retrieve(user_text, top_k=3)`
   - `HybridRetriever` has **no method** named `hybrid_retrieve` (the method is `retrieve(self, query: str, limit: Optional[int] = None)`).
   - This raises `AttributeError: 'HybridRetriever' object has no attribute 'hybrid_retrieve'`, which is also silently caught and discarded by `except Exception: pass` (lines 147-148).
4. **The Mock & Assertion Traps in Test Suite:**
   - In `tests/test_app_integration.py:test_shamu_app_initialization`, the test instantiates `ShamuApp()`, but only asserts that the GUI shell (`window`, `tray`, `gateway`, `firewall`, `worker`) is not None. It never asserts that `memory_store`, `retriever`, or `compactor` are non-None.
   - In `tests/test_agent_worker_firewall.py:test_agent_worker_memory_context_injection`, the test mocked the retriever using `mock_retriever = MagicMock(spec=HybridRetriever)`. Because `spec_set=True` was omitted, `MagicMock` permitted the test author to dynamically attach a fictional method (`mock_retriever.hybrid_retrieve = AsyncMock(...)`), thereby asserting against a phantom interface and masking the fatal method mismatch.

---

## 2. Technical Forensic Breakdown

### 2.1 Initialization Failures in `src/shamu/app.py:368-382`

The initialization block in `ShamuApp.__init__` reads:
```python
368:         # Initialize Memory and Speech subsystems
369:         try:
370:             self.memory_store = SQLiteMemoryStore(db_path=self.cfg.memory.sqlite_path)
371:             self.embedding_engine = EmbeddingEngine(self.cfg.memory)
372:             self.retriever = HybridRetriever(self.memory_store, self.embedding_engine)
373:             self.compactor = ContextCompactor(
374:                 self.memory_store,
375:                 self.embedding_engine,
376:                 max_context_tokens=self.cfg.memory.max_context_tokens,
377:             )
378:         except Exception:
379:             self.memory_store = None
380:             self.embedding_engine = None
381:             self.retriever = None
382:             self.compactor = None
```

#### Defect 1: `SQLiteMemoryStore` Call Signature and Attribute Error
- **Code:** `SQLiteMemoryStore(db_path=self.cfg.memory.sqlite_path)`
- **Actual `MemoryConfig` definition (`src/shamu/config.py:47-68`):**
  ```python
  class MemoryConfig(BaseModel):
      db_path: str = Field(default="data/memory.db", description="Path to SQLite memory database")
      ...
  ```
  `self.cfg.memory` has field `db_path`, **not** `sqlite_path`. Accessing `sqlite_path` triggers:
  `AttributeError: 'MemoryConfig' object has no attribute 'sqlite_path'`
- **Actual `SQLiteMemoryStore.__init__` definition (`src/shamu/memory/sqlite_store.py:20`):**
  ```python
  def __init__(self, config: MemoryConfig) -> None:
  ```
  Passing keyword argument `db_path` triggers:
  `TypeError: SQLiteMemoryStore.__init__() got an unexpected keyword argument 'db_path'`

#### Defect 2: `HybridRetriever` Missing Positional Argument
- **Code:** `self.retriever = HybridRetriever(self.memory_store, self.embedding_engine)`
- **Actual `HybridRetriever.__init__` definition (`src/shamu/memory/hybrid.py:50-55`):**
  ```python
  def __init__(
      self,
      store: MemoryStore,
      embedding_engine: EmbeddingEngine,
      config: MemoryConfig,
  ) -> None:
  ```
  `HybridRetriever` requires 3 arguments (`store`, `embedding_engine`, `config`), but `app.py` passes only 2. This triggers:
  `TypeError: HybridRetriever.__init__() missing 1 required positional argument: 'config'`

#### Defect 3: `ContextCompactor` Signature and Attribute Error
- **Code:**
  ```python
  self.compactor = ContextCompactor(
      self.memory_store,
      self.embedding_engine,
      max_context_tokens=self.cfg.memory.max_context_tokens,
  )
  ```
- **Actual `MemoryConfig` definition:** The field is named `context_token_budget: int = Field(default=4000)`. `max_context_tokens` does not exist on `MemoryConfig`. This triggers:
  `AttributeError: 'MemoryConfig' object has no attribute 'max_context_tokens'`
- **Actual `ContextCompactor.__init__` definition (`src/shamu/memory/context_compactor.py:70`):**
  ```python
  def __init__(self, store: Optional[MemoryStore], config: MemoryConfig) -> None:
  ```
  `ContextCompactor` accepts only `(store, config)`. Passing `self.embedding_engine` assigns it to `config`, and passing `max_context_tokens` triggers:
  `TypeError: ContextCompactor.__init__() got an unexpected keyword argument 'max_context_tokens'`

#### Defect 4: Blanket Exception Swallowing
- Lines 378-382 catch `Exception` and nullify all 4 components. No log is written (`logger.error` is missing).
- Lines 390-397 pass `retriever=None` and `compactor=None` into `AgentWorker`.

---

### 2.2 Method Name Mismatch in `AgentWorker._process_chat`

Lines 136-148 of `src/shamu/app.py`:
```python
136:     async def _process_chat(self, user_text: str):
137:         # 1. Retrieve relevant memories via HybridRetriever
138:         if self.retriever:
139:             try:
140:                 memories = await self.retriever.hybrid_retrieve(user_text, top_k=3)
141:                 if memories:
142:                     context_str = format_retrieved_context(memories)
143:                     if self.history and self.history[0].role == Role.SYSTEM:
144:                         self.history[0].content = f"{self.history[0].content}\n\n{context_str}"
145:                     else:
146:                         self.history.insert(0, ChatMessage(role=Role.SYSTEM, content=context_str))
147:             except Exception:
148:                 pass
```

- **Actual method in `src/shamu/memory/hybrid.py:60`:**
  ```python
  async def retrieve(self, query: str, limit: Optional[int] = None) -> List[MemoryRecord]:
  ```
- `HybridRetriever` implements `.retrieve(query, limit=...)`.
- It does **not** implement `.hybrid_retrieve(user_text, top_k=...)`.
- Calling `.hybrid_retrieve` results in:
  `AttributeError: 'HybridRetriever' object has no attribute 'hybrid_retrieve'`
- This error is swallowed by `except Exception: pass` on line 147-148.

---

## 3. Discrepancy Analysis: CLI vs GUI Memory Subsystem

A thorough comparison of `src/shamu/cli.py` vs `src/shamu/app.py` reveals how CLI handles memory:

```
+--------------------------------+--------------------------------------+--------------------------------------+
| Subsystem Component            | CLI (src/shamu/cli.py)               | GUI (src/shamu/app.py)               |
+--------------------------------+--------------------------------------+--------------------------------------+
| SQLiteMemoryStore Init         | SQLiteMemoryStore(config=cfg.memory) | SQLiteMemoryStore(                   |
|                                | [CORRECT - succeeds]                 |   db_path=self.cfg.memory.sqlite_path|
|                                |                                      | ) [CRASHES - AttributeError/TypeError|
+--------------------------------+--------------------------------------+--------------------------------------+
| EmbeddingEngine Init           | Not initialized in CLI               | EmbeddingEngine(self.cfg.memory)     |
|                                |                                      | [Never reached due to crash above]   |
+--------------------------------+--------------------------------------+--------------------------------------+
| HybridRetriever Init           | Not initialized in CLI               | HybridRetriever(store, engine)       |
|                                |                                      | [CRASHES - missing 3rd arg 'config'] |
+--------------------------------+--------------------------------------+--------------------------------------+
| ContextCompactor Init          | ContextCompactor(                    | ContextCompactor(                    |
|                                |   store=memory_store,                |   self.memory_store,                 |
|                                |   config=cfg.memory                  |   self.embedding_engine,             |
|                                | ) [CORRECT - succeeds]               |   max_context_tokens=...             |
|                                |                                      | ) [CRASHES - bad args & kwargs]      |
+--------------------------------+--------------------------------------+--------------------------------------+
| Exception Handling at Init     | try ... except Exception:            | try ... except Exception:            |
|                                |   compactor = None                   |   all 4 memory objects = None        |
+--------------------------------+--------------------------------------+--------------------------------------+
| Context Compactor Invocation   | await self.compactor.compact(history)| await self.compactor.compact(history)|
|                                | [ACTIVE & WORKING in CLI]            | [DEAD - compactor is always None]    |
+--------------------------------+--------------------------------------+--------------------------------------+
| Memory Retrieval Invocation    | Not implemented in CLI               | await self.retriever.hybrid_retrieve |
|                                |                                      | [DEAD - retriever is None, AND       |
|                                |                                      |  method name does not exist]         |
+--------------------------------+--------------------------------------+--------------------------------------+
```

### Key Architectural Finding:
The CLI correctly wires `ContextCompactor` and `SQLiteMemoryStore`, which enables context pruning and transaction archiving in terminal sessions. However, the Desktop GUI was intended to feature advanced RAG (Retrieval-Augmented Generation) via `HybridRetriever` and `format_retrieved_context`. Due to rushed or unsynchronized implementation in `app.py`, the GUI was shipped with completely broken constructor calls and an invalid method invocation, running entirely in a memoryless state.

---

## 4. Test Integrity Analysis: Why Unit Tests Passed

Our investigation identified two critical testing gaps that allowed this bug to pass CI:

### 4.1 The Assertion Omission in `tests/test_app_integration.py`
In `test_shamu_app_initialization`:
```python
def test_shamu_app_initialization(qapp, monkeypatch):
    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()
    assert app.window is not None
    assert app.tray is not None
    assert app.gateway is not None
    assert app.firewall is not None
    assert app.worker is not None
    ...
```
- The test asserts that the UI window, tray, gateway, firewall, and worker are not None.
- **It never asserts:**
  ```python
  assert app.memory_store is not None
  assert app.retriever is not None
  assert app.compactor is not None
  ```
- Because lines 378-382 swallowed the initialization exception, `ShamuApp()` completed without raising, resulting in a false-positive test pass.

### 4.2 The Mocking Trap in `tests/test_agent_worker_firewall.py:921-937`
In `test_agent_worker_memory_context_injection`:
```python
    bridge = UIBridge()
    mock_retriever = MagicMock(spec=HybridRetriever)
    mock_retriever.hybrid_retrieve = AsyncMock(return_value=[
        MemoryRecord(id="rec-1", content="User name is Alice", source="conversation", category="preference")
    ])

    mock_gateway = MockStreamingGateway([[ChatChunk(text_delta="Hello Alice!", finish_reason="stop")]])
    worker = AgentWorker(gateway=mock_gateway, bridge=bridge, retriever=mock_retriever)

    await worker._process_chat("Who am I?")

    assert mock_retriever.hybrid_retrieve.called
```
- **The Trap:** The test author used `mock_retriever = MagicMock(spec=HybridRetriever)`. In `unittest.mock`, `MagicMock(spec=Cls)` checks attributes on *access*, but **allows setting arbitrary attributes** on the mock instance unless `spec_set=True` (or `create_autospec`) is specified.
- The test author assigned `mock_retriever.hybrid_retrieve = AsyncMock(...)`. This fabricated a non-existent method directly onto the mock.
- When `AgentWorker._process_chat` called `self.retriever.hybrid_retrieve()`, it called the fabricated mock method, and `assert mock_retriever.hybrid_retrieve.called` succeeded!
- Had the author written `MagicMock(spec_set=HybridRetriever)`, the mock would have immediately failed with:
  `AttributeError: Mock object has no attribute 'hybrid_retrieve'`

---

## 5. Controlled Empirical Reproduction Probe

The following probe script was executed in the workspace `.venv` environment (`d:\PROJECTS\S.H.A.M.U\.venv\Scripts\python.exe`):

```python
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
from shamu.config import get_config
from shamu.app import ShamuApp, AgentWorker
from shamu.memory.hybrid import HybridRetriever
from shamu.memory.context_compactor import ContextCompactor
from shamu.memory.sqlite_store import SQLiteMemoryStore
from shamu.memory.embedding import EmbeddingEngine

cfg = get_config()

print("=== PROBE 1: ShamuApp.__init__ Memory Attributes ===")
with patch("shamu.ui.hotkey.GlobalHotkeyListener.start"), patch("shamu.app.AgentWorker.start"):
    app = ShamuApp()
    print("app.memory_store is None:", app.memory_store is None)
    print("app.embedding_engine is None:", app.embedding_engine is None)
    print("app.retriever is None:", app.retriever is None)
    print("app.compactor is None:", app.compactor is None)
    print("app.worker.retriever is None:", app.worker.retriever is None)
    print("app.worker.compactor is None:", app.worker.compactor is None)

print("\n=== PROBE 2: Exact Exceptions in app.py:368-377 ===")
try:
    s = SQLiteMemoryStore(db_path=cfg.memory.sqlite_path)
except Exception as e:
    print("Line 370 failure:", type(e).__name__, "->", e)

try:
    s = SQLiteMemoryStore(config=cfg.memory)
    e_eng = EmbeddingEngine(cfg.memory)
    r = HybridRetriever(s, e_eng)
except Exception as e:
    print("Line 372 failure:", type(e).__name__, "->", e)

try:
    s = SQLiteMemoryStore(config=cfg.memory)
    e_eng = EmbeddingEngine(cfg.memory)
    c = ContextCompactor(s, e_eng, max_context_tokens=cfg.memory.max_context_tokens)
except Exception as e:
    print("Line 373-376 failure:", type(e).__name__, "->", e)

print("\n=== PROBE 3: Method Call Mismatch in AgentWorker._process_chat ===")
real_retriever = HybridRetriever(s, e_eng, cfg.memory)
print("real_retriever has hybrid_retrieve:", hasattr(real_retriever, "hybrid_retrieve"))
print("real_retriever has retrieve:", hasattr(real_retriever, "retrieve"))
try:
    asyncio.run(real_retriever.hybrid_retrieve("test query", top_k=3))
except Exception as e:
    print("Calling hybrid_retrieve raises:", type(e).__name__, "->", e)

print("\n=== PROBE 4: The Mocking Trap in test_agent_worker_firewall.py:927 ===")
mock_with_spec = MagicMock(spec=HybridRetriever)
mock_with_spec.hybrid_retrieve = AsyncMock()
print("MagicMock(spec=HybridRetriever) allowed hybrid_retrieve assignment: True")

try:
    mock_with_spec_set = MagicMock(spec_set=HybridRetriever)
    mock_with_spec_set.hybrid_retrieve = AsyncMock()
except AttributeError as e:
    print("MagicMock(spec_set=HybridRetriever) raises AttributeError:", e)
```

### Probe Output:
```text
=== PROBE 1: ShamuApp.__init__ Memory Attributes ===
app.memory_store is None: True
app.embedding_engine is None: True
app.retriever is None: True
app.compactor is None: True
app.worker.retriever is None: True
app.worker.compactor is None: True

=== PROBE 2: Exact Exceptions in app.py:368-377 ===
Line 370 failure: AttributeError -> 'MemoryConfig' object has no attribute 'sqlite_path'
Line 372 failure: TypeError -> HybridRetriever.__init__() missing 1 required positional argument: 'config'
Line 373-376 failure: AttributeError -> 'MemoryConfig' object has no attribute 'max_context_tokens'

=== PROBE 3: Method Call Mismatch in AgentWorker._process_chat ===
real_retriever has hybrid_retrieve: False
real_retriever has retrieve: True
Calling hybrid_retrieve raises: AttributeError -> 'HybridRetriever' object has no attribute 'hybrid_retrieve'

=== PROBE 4: The Mocking Trap in test_agent_worker_firewall.py:927 ===
MagicMock(spec=HybridRetriever) allowed hybrid_retrieve assignment: True
MagicMock(spec_set=HybridRetriever) raises AttributeError: Mock object has no attribute 'hybrid_retrieve'
```

---

## 6. Prescribed Remediation (Read-Only Specification)

To resolve `FINDING-P0-01` without altering system behavior elsewhere:

### 1. Update `src/shamu/app.py:368-382`
```python
        # Initialize Memory and Speech subsystems
        try:
            self.memory_store = SQLiteMemoryStore(config=self.cfg.memory)
            self.embedding_engine = EmbeddingEngine(self.cfg.memory)
            self.retriever = HybridRetriever(self.memory_store, self.embedding_engine, self.cfg.memory)
            self.compactor = ContextCompactor(
                store=self.memory_store,
                config=self.cfg.memory,
            )
        except Exception as e:
            # Log error explicitly rather than silent discard
            import logging
            logging.getLogger(__name__).error(f"Failed to initialize memory subsystem: {e}", exc_info=True)
            self.memory_store = None
            self.embedding_engine = None
            self.retriever = None
            self.compactor = None
```

### 2. Update `src/shamu/app.py:140`
Change method name from `hybrid_retrieve` to `retrieve`, and argument from `top_k` to `limit`:
```python
        if self.retriever:
            try:
                memories = await self.retriever.retrieve(user_text, limit=3)
                if memories:
                    ...
```

### 3. Update `tests/test_agent_worker_firewall.py:927-937`
Change the mock and assertion to use the canonical method name `retrieve` and enforce `spec_set=True`:
```python
    mock_retriever = MagicMock(spec_set=HybridRetriever)
    mock_retriever.retrieve = AsyncMock(return_value=[
        MemoryRecord(id="rec-1", content="User name is Alice", source="conversation", category="preference")
    ])
    ...
    await worker._process_chat("Who am I?")
    assert mock_retriever.retrieve.called
```

### 4. Update `tests/test_app_integration.py:test_shamu_app_initialization`
Add explicit assertions that the memory subsystem components are instantiated:
```python
    assert app.memory_store is not None
    assert app.embedding_engine is not None
    assert app.retriever is not None
    assert app.compactor is not None
    assert app.worker.retriever is not None
    assert app.worker.compactor is not None
```

---

## 7. Conclusion

`FINDING-P0-01` is conclusively confirmed. The GUI memory subsystem suffers from a quadruple defect:
1. `sqlite_path` attribute does not exist on `MemoryConfig` + `db_path` kwarg mismatch on `SQLiteMemoryStore`.
2. Missing 3rd parameter `config` on `HybridRetriever`.
3. `max_context_tokens` attribute does not exist on `MemoryConfig` + extra argument on `ContextCompactor`.
4. Blanket exception handler swallows all 3 exceptions silently, setting all memory components to `None`.
5. Non-existent method `hybrid_retrieve` called in `_process_chat`, masking retrieval even if retriever was non-None.
6. Permissive mock in unit test permitted fantasy method `hybrid_retrieve` to pass.

All findings have been empirically documented and verified under strict read-only protocol.
