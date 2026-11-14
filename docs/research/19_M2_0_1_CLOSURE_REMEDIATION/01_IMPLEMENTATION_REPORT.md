# S.H.A.M.U. — M2.0.1 Implementation Report
**Milestone:** M2.0.1 — Targeted Closure Remediation  
**Repository:** `D:\PROJECTS\S.H.A.M.U`  
**Branch:** `remediation/swarm-c`  
**Baseline Commit:** `855011366f0054dd4240e61cd6d2c920a14fd4d4` (`8550113`)  
**Date:** 2026-11-14  
**Status:** IMPLEMENTATION COMPLETE & VERIFIED

---

## 1. Executive Summary

Milestone 2.0 closure verification revealed one blocking security defect and two secondary correctness/documentation issues:
1. **Blocking Defect (CLI `--prompt` Mode):** `src/shamu/cli.py` inside `async_main()` previously contained an uncorrected code path that appended untrusted retrieved memory to `Role.SYSTEM` as `history.append(ChatMessage(role=Role.SYSTEM, content=context_str))` whenever the CLI was invoked non-interactively with `--prompt`.
2. **Correctness Bug (Query Extraction Edge Case):** `extract_user_query()` in `src/shamu/memory/hybrid.py` previously used `content.split(UNTRUSTED_CONTEXT_CLOSE)[-1].strip()`, causing authentic user prompts containing the literal string `</retrieved_context>` to be truncated.
3. **Documentation Clarification (XML Sanitization Scope):** Clarified that `sanitize_memory_content()` performs *targeted regex delimiter sanitization* to preserve envelope framing, not general XML entity encoding.

Under M2.0.1, all three issues have been definitively resolved with zero regressions across the codebase.

---

## 2. Technical Implementation Details

### 2.1 Remediation of CLI Non-Interactive Prompt Mode
- **File:** [src/shamu/cli.py](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/cli.py)
- **Module Imports:** Added `import logging` and initialized `logger = logging.getLogger(__name__)`.
- **Target Function:** `async_main(args)` ([Lines 461-482](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/cli.py#L461-L482))

#### Previous Defective Code:
```python
if args.prompt:
    try:
        history: List[ChatMessage] = []
        if retriever:
            try:
                if hasattr(retriever, "hybrid_retrieve") and not hasattr(retriever, "_is_canonical_retriever"):
                    memories = await retriever.hybrid_retrieve(args.prompt, top_k=3)
                elif hasattr(retriever, "retrieve"):
                    memories = await retriever.retrieve(args.prompt, limit=3)
                else:
                    memories = []
                if memories:
                    context_str = format_retrieved_context(memories)
                    history.append(ChatMessage(role=Role.SYSTEM, content=context_str))  # <-- DEFECT
            except Exception:
                pass
        history.append(ChatMessage(role=Role.USER, content=args.prompt))
```

#### Remediated Production Code:
```python
if args.prompt:
    # Non-interactive single prompt execution with multi-turn tool support
    try:
        history: List[ChatMessage] = []
        memories = []
        if retriever:
            try:
                if hasattr(retriever, "hybrid_retrieve") and not hasattr(retriever, "_is_canonical_retriever"):
                    memories = await retriever.hybrid_retrieve(args.prompt, top_k=3)
                elif hasattr(retriever, "retrieve"):
                    memories = await retriever.retrieve(args.prompt, limit=3)
                else:
                    memories = []
            except Exception:
                logger.exception("Memory retrieval failed in prompt mode")
                memories = []

        user_content = assemble_user_message_content(
            args.prompt,
            memories if memories else None,
        )
        history.append(ChatMessage(role=Role.USER, content=user_content))
```

#### Acceptance Criteria Verified:
- `memories` initialized before retriever branch.
- Full compatibility with both canonical `retrieve()` and mock `hybrid_retrieve()` preserved.
- Retrieval exceptions logged via `logger.exception()` without aborting prompt execution.
- Context assembled via `assemble_user_message_content()` and attached to `Role.USER`.
- Zero dynamic `Role.SYSTEM` messages created.
- Exactly one `Role.USER` message appended per prompt.

---

### 2.2 Correction of User Query Extraction Bug
- **File:** [src/shamu/memory/hybrid.py](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/hybrid.py)
- **Target Function:** `extract_user_query(content)` ([Lines 90-101](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/hybrid.py#L90-L101))

#### Previous Defective Code:
```python
def extract_user_query(content: Optional[str]) -> str:
    if not content:
        return ""
    if UNTRUSTED_CONTEXT_CLOSE in content:
        return content.split(UNTRUSTED_CONTEXT_CLOSE)[-1].strip()
    return content.strip()
```
*Vulnerability:* If an authentic user prompt contained `</retrieved_context>`, `split()[-1]` split on the user's token and discarded all preceding prompt text.

#### Remediated Production Code:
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

#### Technical Guarantees:
- **Envelope Existence Check:** Only partitions if both `<retrieved_context` and `</retrieved_context>` exist. A user question like `"What does </retrieved_context> mean?"` submitted without retrieved context is untouched.
- **Deterministic Partition:** `partition()` matches the *first* closing delimiter. Because `sanitize_memory_content()` converts any internal closing tags inside memory records to `&lt;/retrieved_context&gt;`, the first literal `</retrieved_context>` is guaranteed to be the genuine outer envelope closing delimiter.
- **Remainder Integrity:** All text following the first delimiter (including multiline questions or queries with literal `</retrieved_context>` tags) is preserved exactly.

---

### 2.3 XML Sanitization Scope & Framing Invariant
- **Function:** `sanitize_memory_content()` in `src/shamu/memory/hybrid.py` ([Lines 22-31](file:///D:/PROJECTS/S.H.A.M.U/src/shamu/memory/hybrid.py#L22-L31)).
- **Mechanism:**
  ```python
  re.sub(
      r"(?i)<\s*(/?\s*retrieved_context\b[^>]*)>",
      lambda match: f"&lt;{match.group(1)}&gt;",
      content,
  )
  ```
- **Clarification:**
  - This is a **structural delimiter sanitizer**, designed specifically to prevent premature termination or spoofing of the outer `<retrieved_context>` boundary.
  - It does **not** perform full RFC XML entity encoding (`&lt;`, `&gt;`, `&amp;`) on arbitrary characters or tags (e.g., `<system>` tags remain unescaped inside the context block).
  - Delimiter integrity prevents envelope breakout; it does not claim to prevent cognitive or semantic prompt injection. Cognitive safety is enforced by out-of-band policy engines (`ExecutionFirewall` and `ApprovalManager`).

---

## 3. Repository-Wide Role Injection Audit

A comprehensive AST and pattern search was conducted across all Python source files in `src/shamu/`:

1. **`ChatMessage(.*role=Role.SYSTEM`:**
   - Result: **0 occurrences**. Dynamic system message creation has been completely eradicated.
2. **`Role.SYSTEM` References:**
   - Result: Only 2 legitimate references exist in `src/shamu/`:
     - `src/shamu/memory/context_compactor.py:97`: Checking if `messages[0]` is a system prompt during compaction.
     - `src/shamu/memory/hybrid.py:79`: Explanatory docstring.
3. **Retrieval Call Sites:**
   - GUI Chat: `src/shamu/app.py:212` -> `assemble_user_message_content()` -> `Role.USER`.
   - CLI REPL: `src/shamu/cli.py:236` -> `assemble_user_message_content()` -> `Role.USER`.
   - CLI Single-Prompt: `src/shamu/cli.py:478` -> `assemble_user_message_content()` -> `Role.USER`.

**Audit Conclusion:** 100% of application entry points now route through `assemble_user_message_content()`, attaching untrusted retrieved memory strictly to `Role.USER`.
