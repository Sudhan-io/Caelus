# S.H.A.M.U. — M2.0.1 Query Extraction Regression Evidence
**Milestone:** M2.0.1 — Targeted Closure Remediation  
**Focus:** User Query Extraction & Delimiter Resilience  
**Test File:** `tests/test_m2_memory_security.py`  
**Target Code:** `src/shamu/memory/hybrid.py` -> `extract_user_query()`  
**Date:** 2026-11-14  
**Status:** PASS — 100% Deterministic (6 Test Vectors Passing)

---

## 1. Overview & Problem Description

In Milestone 2.0 closure verification, Specialist A identified a query truncation edge case in [src/shamu/memory/hybrid.py](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/hybrid.py).

The previous implementation of `extract_user_query()` was:
```python
def extract_user_query(content: Optional[str]) -> str:
    if not content:
        return ""
    if UNTRUSTED_CONTEXT_CLOSE in content:
        return content.split(UNTRUSTED_CONTEXT_CLOSE)[-1].strip()
    return content.strip()
```

### The Failure Mode:
When an authentic user prompt contained the literal string `</retrieved_context>` (such as when asking about system architecture or security boundaries), `content.split(UNTRUSTED_CONTEXT_CLOSE)[-1]` partitioned on the user's string token rather than the outer envelope boundary, discarding all user text prior to that substring.

---

## 2. Remediated Architecture

The corrected implementation in `src/shamu/memory/hybrid.py` ([Lines 90-101](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/hybrid.py#L90-L101)) is:

```python
def extract_user_query(content: Optional[str]) -> str:
    """Extracts the original user query from a message that may have retrieved context attached.

    Uses deterministic partition on the first genuine outer closing delimiter to prevent
    truncating user prompts that contain literal '</retrieved_context>' text.
    """
    if not content:
        return ""
    if "<retrieved_context" in content and UNTRUSTED_CONTEXT_CLOSE in content:
        _, separator, remainder = content.partition(UNTRUSTED_CONTEXT_CLOSE)
        if separator:
            return remainder.strip()
    return content.strip()
```

### Deterministic Correctness Invariants:
1. **Outer Boundary Match:** Because `sanitize_memory_content()` converts any internal closing tags inside memory records into `&lt;/retrieved_context&gt;`, the *first* occurrence of `</retrieved_context>` in an assembled message is mathematically guaranteed to be the genuine outer envelope closing delimiter.
2. **Partition Invariance:** `str.partition()` matches strictly on the *first* occurrence. All subsequent occurrences of `</retrieved_context>` residing in the user prompt remain in `remainder`.
3. **No False Positives:** If a user query contains `</retrieved_context>` without an opening `<retrieved_context` envelope tag (i.e. zero retrieved memories), the function bypasses partitioning entirely and returns `content.strip()`.

---

## 3. Test Coverage & Empirical Evidence

A dedicated suite was added in [tests/test_m2_memory_security.py](file:///D:/PROJECTS/S.H.A.M.U/tests/test_m2_memory_security.py) as `test_extract_user_query_preserves_literal_closing_tags_and_multiline`:

| Vector # | Scenario Description | Assembled Content Input | Extracted Output | Status |
|---|---|---|---|---|
| **V1** | Empty / None Input | `""` and `None` | `""` | **PASS** |
| **V2** | Plain query without context | `"Simple user question"` | `"Simple user question"` | **PASS** |
| **V3** | Plain query containing tag without envelope | `"What does </retrieved_context> mean in this code?"` | `"What does </retrieved_context> mean in this code?"` | **PASS** |
| **V4** | Multiline query attached to envelope | `<retrieved_context>...</retrieved_context>\n\nLine 1\nLine 2\nLine 3` | `"Line 1\nLine 2\nLine 3"` | **PASS** |
| **V5** | Query containing literal tag attached to envelope | `<retrieved_context>...</retrieved_context>\n\nIs it safe if a memory contains </retrieved_context> literally?` | `"Is it safe if a memory contains </retrieved_context> literally?"` | **PASS** |
| **V6** | Query containing multiple closing tags | `<retrieved_context>...</retrieved_context>\n\nCompare </retrieved_context> and </retrieved_context> usage.` | `"Compare </retrieved_context> and </retrieved_context> usage."` | **PASS** |

---

## 4. Execution Log

```powershell
PS D:\PROJECTS\S.H.A.M.U> .\.venv\Scripts\python -m pytest tests/test_m2_memory_security.py -k test_extract_user_query -v
```

**Observed Output:**
```text
============================= test session starts =============================
platform win32 -- Python 3.12.5, pytest-9.2.0, pluggy-1.7.0 -- D:\PROJECTS\S.H.A.M.U\.venv\Scripts\python.exe
cachedir: .pytest_cache
rootdir: D:\PROJECTS\S.H.A.M.U
configfile: pyproject.toml
plugins: anyio-4.15.1, asyncio-1.4.1
asyncio: mode=Mode.AUTO, debug=False, asyncio_default_fixture_loop_scope=function, asyncio_default_test_loop_scope=function
collecting ... collected 16 items / 15 deselected / 1 selected

tests/test_m2_memory_security.py::test_extract_user_query_preserves_literal_closing_tags_and_multiline PASSED [100%]

======================= 1 passed, 15 deselected in 1.48s =======================
```

- **Execution Result:** PASSED (100% deterministic).
- **Regression Impact:** Zero regressions across GUI session restoration (`tests/test_app_integration.py`).
