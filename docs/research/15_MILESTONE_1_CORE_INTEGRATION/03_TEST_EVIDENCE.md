# S.H.A.M.U. — Milestone 1: Test Evidence & Verification Matrix

**Document ID:** `03_TEST_EVIDENCE`  
**Classification:** Verification Evidence & Test Execution Record  
**Author:** Chief Engineering Coordinator  
**Target Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Target Branch:** `remediation/swarm-c`  
**Baseline Commit:** `92d3bed6f774dc3631bf2626e42bdf564bcedc21`  
**Date:** 2026-11-14  

---

## 1. Executive Summary

Milestone 1 introduces 8 new targeted integration tests in `tests/test_milestone1_integration.py` specifically validating the repairs for defects DEF-01, DEF-02, DEF-03, DEF-04, and DEF-05.

Together with the 480 verified baseline tests inherited from Milestone 0, the repository now features **488 automated tests** passing with **0 failures, 0 errors, and 0 skipped tests** (100% pass rate).

---

## 2. Dedicated Milestone 1 Integration Tests

Command executed:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_milestone1_integration.py -v
```

Output:
```text
============================= test session starts =============================
platform win32 -- Python 3.12.5, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\PROJECTS\S.H.A.M.U
configfile: pyproject.toml
plugins: anyio-4.15.1, asyncio-1.4.1
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collected 8 items

tests\test_milestone1_integration.py::test_m1_1_firewall_memory_injection_cli PASSED [ 12%]
tests\test_milestone1_integration.py::test_m1_1_firewall_memory_injection_gui PASSED [ 25%]
tests\test_milestone1_integration.py::test_m1_2_cli_hybrid_retrieval_turn_injection PASSED [ 37%]
tests\test_milestone1_integration.py::test_m1_3_sqlite_active_session_persistence PASSED [ 50%]
tests\test_milestone1_integration.py::test_m1_3_cli_session_restoration_across_restarts PASSED [ 62%]
tests\test_milestone1_integration.py::test_m1_4_gui_tts_streaming_playback PASSED [ 75%]
tests\test_milestone1_integration.py::test_m1_4_gui_tts_turn_reset_barge_in PASSED [ 87%]
tests\test_milestone1_integration.py::test_m1_5_cli_voice_mode_routes_through_orchestrator PASSED [100%]

============================== 8 passed in 5.69s ==============================
```

---

## 3. Core Integration Regression Suite

Command executed:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_agent_orchestrator.py tests/test_agent_worker_firewall.py tests/test_app_integration.py tests/test_firewall.py tests/test_cli.py tests/test_milestone1_integration.py
```

Output:
```text
============================= test session starts =============================
platform win32 -- Python 3.12.5, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\PROJECTS\S.H.A.M.U
configfile: pyproject.toml
plugins: anyio-4.15.1, asyncio-1.4.1
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collected 68 items

tests\test_agent_orchestrator.py ..........                              [ 14%]
tests\test_agent_worker_firewall.py .....................                [ 45%]
tests\test_app_integration.py ...........                                [ 61%]
tests\test_firewall.py ........                                          [ 73%]
tests\test_cli.py ..........                                             [ 88%]
tests\test_milestone1_integration.py ........                            [100%]

============================== warnings summary ===============================
tests/test_app_integration.py: 1916 warnings
tests/test_firewall.py: 1 warning

===================== 68 passed, 1917 warnings in 34.50s ======================
```

---

## 4. Full Repository Test Suite Verification

### Batch 1: Tests `test_agent_orchestrator.py` through `test_firewall.py` (11 test modules)
Command executed:
```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_agent_orchestrator.py tests/test_agent_worker_firewall.py tests/test_app_integration.py tests/test_approval_manager.py tests/test_audio_capture.py tests/test_audit_ledger.py tests/test_cli.py tests/test_config.py tests/test_context_compactor.py tests/test_e2e_gateway.py tests/test_firewall.py
```

Output:
```text
============================= test session starts =============================
platform win32 -- Python 3.12.5, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\PROJECTS\S.H.A.M.U
configfile: pyproject.toml
plugins: anyio-4.15.1, asyncio-1.4.1
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collected 121 items

tests\test_agent_orchestrator.py ..........                              [  8%]
tests\test_agent_worker_firewall.py .....................                [ 25%]
tests\test_app_integration.py ...........                                [ 34%]
tests\test_approval_manager.py ...........                               [ 43%]
tests\test_audio_capture.py ..........                                   [ 52%]
tests\test_audit_ledger.py ..............                                [ 63%]
tests\test_cli.py ..........                                             [ 71%]
tests\test_config.py .............                                       [ 82%]
tests\test_context_compactor.py ..........                               [ 90%]
tests\test_e2e_gateway.py ...                                            [ 93%]
tests\test_firewall.py ........                                          [100%]

===================== 121 passed, 1560 warnings in 35.48s =====================
```

### Batch 2: Tests `test_firewall_integration.py` through `test_vad.py` (33 test modules)
Command executed:
```powershell
$files = (Get-ChildItem tests/test_*.py | Where-Object { $_.Name -ge "test_firewall_integration.py" } | ForEach-Object { $_.FullName })
.\.venv\Scripts\python.exe -m pytest @files
```

Output:
```text
============================= test session starts =============================
platform win32 -- Python 3.12.5, pytest-9.2.0, pluggy-1.7.0
rootdir: D:\PROJECTS\S.H.A.M.U
configfile: pyproject.toml
plugins: anyio-4.15.1, asyncio-1.4.1
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collected 367 items

tests\test_firewall_integration.py ............                          [  3%]
tests\test_gateway_failover.py .....                                     [  4%]
tests\test_hotkey.py ....                                                [  5%]
tests\test_memory_embedding.py ......                                    [  7%]
tests\test_memory_hybrid.py ........                                     [  9%]
tests\test_memory_injection.py ..........                                [ 12%]
tests\test_memory_integration.py .                                       [ 12%]
tests\test_memory_sqlite.py ................                             [ 16%]
tests\test_memory_store.py ......                                        [ 18%]
tests\test_milestone1_integration.py ........                            [ 20%]
tests\test_modal.py .......                                              [ 22%]
tests\test_ollama_provider.py ...........                                [ 25%]
tests\test_openrouter_provider.py ........                               [ 27%]
tests\test_path_guard.py .......................                         [ 34%]
tests\test_process_guard.py ............................................ [ 46%]
................................................                         [ 59%]
tests\test_router.py ...                                                 [ 59%]
tests\test_secret_protection.py ............                             [ 63%]
tests\test_security_benchmarks.py ..                                     [ 63%]
tests\test_security_firewall.py ..........................               [ 70%]
tests\test_sentence_splitter_clauses.py ......                           [ 72%]
tests\test_speech_benchmark.py ...                                       [ 73%]
tests\test_speech_lexicon.py ......                                      [ 74%]
tests\test_speech_pipeline.py ...........                                [ 77%]
tests\test_speech_protocols.py ..                                        [ 78%]
tests\test_sqlite_store.py .........                                     [ 80%]
tests\test_stt.py ......                                                 [ 82%]
tests\test_tool_registry.py ..............                               [ 86%]
tests\test_tray.py ....                                                  [ 87%]
tests\test_tts.py ............                                           [ 90%]
tests\test_types.py .....                                                [ 92%]
tests\test_ui_modal.py ..............                                    [ 95%]
tests\test_ui_window.py ..........                                       [ 98%]
tests\test_vad.py .....                                                  [100%]

====================== 367 passed, 44 warnings in 18.70s ======================
```

### Cumulative Test Total:
- Batch 1 Passed: 121
- Batch 2 Passed: 367
- **Total Tests Passed:** **488**
- **Total Failures:** **0**
- **Total Errors:** **0**
- **Success Rate:** **100.0%**

---

## 5. Verification Matrix Against Scope

| Defect ID | Defect Description | Verifying Test(s) | Result |
| :--- | :--- | :--- | :--- |
| **DEF-01** (`BND-16`) | Firewall missing memory store injection; `search_local_history` crash | `test_m1_1_firewall_memory_injection_cli`, `test_m1_1_firewall_memory_injection_gui`, `test_search_local_history` | **PASSED** |
| **DEF-02** (`BND-28`) | GUI assistant mute; text received but TTS not invoked | `test_m1_4_gui_tts_streaming_playback`, `test_m1_4_gui_tts_turn_reset_barge_in`, `test_app_integration` (11 tests) | **PASSED** |
| **DEF-03** (`BND-29`) | CLI `/voice` mode bypasses orchestrator; no tools | `test_m1_5_cli_voice_mode_routes_through_orchestrator` | **PASSED** |
| **DEF-04** (`BND-23`) | Active session stored only in memory; erased on exit | `test_m1_3_sqlite_active_session_persistence`, `test_m1_3_cli_session_restoration_across_restarts` | **PASSED** |
| **DEF-05** (`BND-18`) | CLI does not initialize/call `HybridRetriever` | `test_m1_2_cli_hybrid_retrieval_turn_injection`, `test_cli.py` | **PASSED** |
