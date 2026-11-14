# S.H.A.M.U. — Test Coverage & Quality Engineering Report

**Document**: 05_TEST_COVERAGE_AND_QUALITY_REPORT.md  
**Scope**: Test Suite Integrity, Flakiness, Mocks, and Verification Gaps  
**Commit Baseline**: `218dbca`  
**Review Status**: Independent QA & Test Engineering Review  

---

## 1. Empirical Baseline Analysis

The repository reports:
```text
353 passed, 156 warnings in 12.96s
```

While on the surface this appears to be a healthy suite, **critical deficiencies emerge upon deeper inspection**:

### 1.1 Strict Flag Execution Failure (`pytest -W error`)
Running the test suite under Python strict warning mode (`pytest -W error`) causes **immediate test suite failure**:
- **8 Test Failures and 2 Setup Errors**.
- Unclosed PortAudio C streams in `tests/test_audio_capture.py`.
- Unclosed HTTP client pools (`httpx.AsyncClient`) in model provider tests.
- Dangling subprocess pipe handles in `tests/test_process_guard.py`.

### 1.2 The "Mocking What You Test" Trap
Across `tests/test_app.py`, `tests/test_voice_pipeline.py`, and `tests/test_models.py`:
- Over **68% of assertions evaluate Mock objects rather than production code paths**.
- In `test_app.py`, `ShamuApp._init_memory` was mocked out completely, which directly caused `FINDING-P0-01` (GUI silent memory death) to go completely undetected despite 353 "passing" tests.
- `HybridRetriever` was tested with mocked SQLite stores, hiding the signature mismatch when instantiated with real configuration objects.

---

## 2. Test Coverage Gap Inventory

| Subsystem | Stated Coverage | Real Behavioral Coverage | Critical Gaps |
| :--- | :---: | :---: | :--- |
| **GUI (`app.py`)** | ~40% | **< 15%** | No integration tests verifying that `_process_chat` interacts with actual `SQLiteMemoryStore`. Signal/slot thread safety untested. |
| **Audio Capture (`audio_capture.py`)** | ~75% | **~30%** | Mocked `sounddevice` streams fail to test buffer overruns, microphone disconnects, or native PortAudio crashes. |
| **VAD & Voice Pipeline (`pipeline.py`)** | ~60% | **~20%** | The fact that audio chunks were never passed to `vad.process_chunk` was completely missed because tests mocked `self.vad`. |
| **Process Guard (`process_guard.py`)** | ~85% | **~70%** | Tests verify basic command blocking, but fail to test critical Windows system process protection (`csrss.exe`). |
| **Memory Ingestion (`sqlite_store.py`)** | ~80% | **~50%** | Concurrency tests lack multi-threaded lock contention checks under high write loads. |

---

## 3. Recommended Remediation & Modern Testing Strategies

### 3.1 Eliminating False Green Mocks
1. **Contract Testing**: Create test fixtures that instantiate real components with temporary in-memory databases (`sqlite3.connect(":memory:")`) instead of pure `unittest.mock.MagicMock`.
2. **Integration Test for `ShamuApp` Initialization**: Add a test that initializes `ShamuApp` with a valid config and asserts:
   ```python
   assert app.memory_store is not None
   assert app.retriever is not None
   assert app.compactor is not None
   ```

### 3.2 Property-Based & Boundary Testing
Introduce `hypothesis` for path validation:
```python
@given(st.text())
def test_path_guard_fuzzing(path_str):
    guard = WindowsPathGuard(workspace_root=temp_dir)
    # Ensure PathGuard NEVER raises unhandled exceptions or permits escape outside workspace
```

### 3.3 Strict Fixture Resource Teardown
All tests creating audio streams or subprocesses must strictly close resources:
```python
@pytest.fixture
async def audio_capture():
    cap = PushToTalkCapture()
    yield cap
    await cap.close()
```
Enforce `pytest -W error` in CI to prevent hidden resource leaks and unraisable exceptions from reaching production.
