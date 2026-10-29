# SHAMU Phase 0 & Phase 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Establish SHAMU's foundational project architecture, configuration core, and a resilient, dual-provider streaming Model Gateway (Ollama local primary + OpenRouter cloud fallback) with an interactive CLI REPL.

**Architecture:** A decoupled, asynchronous Python 3.12 architecture based on Python `Protocol` interfaces and Pydantic v2 data models. The Model Gateway exposes a unified OpenAI-compatible streaming interface that defaults to a local Ollama instance (`localhost:11434`) and fails over gracefully to OpenRouter upon network or service failure, supporting both text generation and structured tool calls.

**Tech Stack:** Python 3.12, `pydantic>=2.0`, `httpx>=0.27.0`, `keyring>=24.0.0`, `pytest>=8.0.0`, `pytest-asyncio>=0.23.0`, Windows DPAPI.

**Spec:** [`docs/research/SHAMU_ARCHITECTURE_PROPOSAL.md`](../research/SHAMU_ARCHITECTURE_PROPOSAL.md) and [`docs/research/SHAMU_IMPLEMENTATION_ROADMAP.md`](../research/SHAMU_IMPLEMENTATION_ROADMAP.md).

## Global Constraints

- **Python Version:** Python 3.12 64-bit on Windows 11.
- **Dependencies:** All runtime dependencies must be explicitly pinned and compatible with standard Windows wheels.
- **VRAM Budget:** Maximum local model VRAM footprint must not exceed 5.4 GB on the NVIDIA RTX 3050 (6 GB).
- **Secrets Management:** Sensitive API tokens must never be written to configuration files or git; they must be managed via Windows Credential Manager (`keyring`).
- **Zero Daemon:** No unkillable background services or daemon loops; all networking is strictly on-demand.
- **No In-Place Mocking of Spec Contracts:** All abstract protocols in `protocols.py` must match the documented signatures in the architecture proposal.

## Review Focus

1. **Ollama Service Unreachable:** When Ollama is offline or not started, the gateway must not crash or hang; it must raise a typed `ProviderUnavailableError` within 1.5 seconds and trigger the fallback path.
2. **Streaming Cancellation:** When a streaming generator is interrupted or cancelled (`GeneratorExit` or `asyncio.CancelledError`), network sockets must close cleanly with zero orphaned connections.
3. **Tool Call Chunk Fragmentation:** Incremental JSON tool call chunks from streaming models must be correctly buffered and assembled into valid JSON schemas.
4. **Keyring Headless Fallback:** If Windows Credential Manager / DPAPI fails in non-interactive sessions, fallback to a local secured file store without leaking keys into source control.
5. **Disk Partition Allocation:** Model weights must default to `D:\ollama_models` rather than filling drive `C:`.

---

## Tasks

### Task 1: Environment Initialization, Git Setup & Dependency Manifest

**Files:**
- Create: `.gitignore`
- Create: `pyproject.toml`
- Create: `README.md`

- [ ] **Step 1:** Initialize git repository if not already initialized (`git init`).
- [ ] **Step 2:** Create `.gitignore` covering Python bytecode, `.venv/`, `.shamu/`, secrets, cache directories, model weights, and IDE files.
- [ ] **Step 3:** Create `pyproject.toml` with project metadata, dependencies (`pydantic>=2.7.0`, `httpx>=0.27.0`, `keyring>=24.3.0`, `rich>=13.7.0`), dev dependencies (`pytest>=8.2.0`, `pytest-asyncio>=0.23.0`), and pytest configuration.
- [ ] **Step 4:** Create a virtual environment `.venv` using Python 3.12 and install dependencies.
- [ ] **Step 5:** Run `pytest --version` using `.venv` to verify the test harness is operational.
- [ ] **Step 6:** Commit Task 1 files: `git add . && git commit -m "chore: initialize project scaffolding and dependency manifest"`.

---

### Task 2: Core Data Types & Abstract Provider Protocols

**Files:**
- Create: `src/shamu/__init__.py`
- Create: `src/shamu/types.py`
- Create: `src/shamu/protocols.py`
- Test: `tests/test_types.py`

- [ ] **Step 1:** Write the failing test in `tests/test_types.py` verifying serialization and validation of `ChatMessage`, `ToolCall`, `ChatChunk`, and `ChatResponse`.
- [ ] **Step 2:** Run `pytest tests/test_types.py` and confirm failure (module not found).
- [ ] **Step 3:** Implement `src/shamu/types.py` with Pydantic v2 models:
  - `Role` enum (`system`, `user`, `assistant`, `tool`).
  - `ChatMessage` (role, content, name, tool_calls, tool_call_id).
  - `ToolDefinition` (name, description, parameters schema).
  - `ToolCall` (id, type, name, arguments).
  - `ChatChunk` (text_delta, tool_call_delta, is_tool_call, finish_reason).
  - `ChatResponse` (content, tool_calls, finish_reason, usage).
- [ ] **Step 4:** Implement `src/shamu/protocols.py` defining:
  - `ModelProvider(Protocol)` with `async def stream_chat(...)` and `async def complete_chat(...)`.
  - Typed exceptions: `ShamuError`, `ProviderUnavailableError`, `ProviderAuthError`, `ContextWindowExceededError`.
- [ ] **Step 5:** Run `pytest tests/test_types.py` and verify all tests pass.
- [ ] **Step 6:** Commit Task 2: `git commit -m "feat(core): implement core Pydantic data types and provider protocols"`.

---

### Task 3: Configuration & Windows DPAPI Keyring Management

**Files:**
- Create: `src/shamu/config.py`
- Test: `tests/test_config.py`

- [ ] **Step 1:** Write failing tests in `tests/test_config.py` testing config loading from disk, default values, model tier settings, and secret storage via `keyring`.
- [ ] **Step 2:** Run `pytest tests/test_config.py` and confirm test failures.
- [ ] **Step 3:** Implement `src/shamu/config.py`:
  - `ShamuConfig` Pydantic model (`local_model`, `fallback_model`, `ollama_url`, `timeout_seconds`, `workspace_root`, `data_dir`).
  - Auto-resolves `~/.shamu/config.json`.
  - Secret methods: `get_api_key(service_name: str) -> str | None` and `set_api_key(service_name: str, key: str) -> None` using `keyring` backed by Windows DPAPI.
- [ ] **Step 4:** Run `pytest tests/test_config.py` and confirm tests pass.
- [ ] **Step 5:** Commit Task 3: `git commit -m "feat(config): add settings manager and DPAPI keyring secret storage"`.

---

### Task 4: Ollama Local Provider with Streaming & Tool Calling

**Files:**
- Create: `src/shamu/gateway/ollama_provider.py`
- Create: `src/shamu/gateway/__init__.py`
- Test: `tests/test_ollama_provider.py`

- [ ] **Step 1:** Write unit tests in `tests/test_ollama_provider.py` with mocked HTTP responses covering:
  - Normal text token streaming.
  - Streaming with tool call delta assembly.
  - Connection refused error -> raises `ProviderUnavailableError`.
  - HTTP 500 Out of Memory error -> raises `ContextWindowExceededError` or `ProviderUnavailableError`.
- [ ] **Step 2:** Run `pytest tests/test_ollama_provider.py` and confirm failures.
- [ ] **Step 3:** Implement `OllamaProvider` in `src/shamu/gateway/ollama_provider.py`:
  - Uses `httpx.AsyncClient` with `http://localhost:11434/v1/chat/completions`.
  - Enforces `keep_alive="5m"` to permit idle GPU unpinning.
  - Handles OpenAI-compatible streaming chunks and tool calling schema.
  - Proper exception mapping and resource cleanup on cancellation.
- [ ] **Step 4:** Run `pytest tests/test_ollama_provider.py` and verify all tests pass.
- [ ] **Step 5:** Commit Task 4: `git commit -m "feat(gateway): implement Ollama local model provider with streaming"`.

---

### Task 5: OpenRouter Cloud Fallback Provider

**Files:**
- Create: `src/shamu/gateway/openrouter_provider.py`
- Test: `tests/test_openrouter_provider.py`

- [ ] **Step 1:** Write unit tests in `tests/test_openrouter_provider.py` covering:
  - Authorization header generation from keyring.
  - Missing API key -> raises `ProviderAuthError`.
  - OpenRouter streaming parsing and finish reason handling.
  - Rate limit (HTTP 429) mapping.
- [ ] **Step 2:** Run `pytest tests/test_openrouter_provider.py` and confirm failures.
- [ ] **Step 3:** Implement `OpenRouterProvider` in `src/shamu/gateway/openrouter_provider.py`:
  - Uses `httpx.AsyncClient` targeting `https://openrouter.ai/api/v1/chat/completions`.
  - Sets standard OpenRouter headers (`HTTP-Referer`, `X-Title: SHAMU`).
  - Supports model selection (e.g. `google/gemini-2.5-flash`, `anthropic/claude-3.5-sonnet`).
- [ ] **Step 4:** Run `pytest tests/test_openrouter_provider.py` and verify all tests pass.
- [ ] **Step 5:** Commit Task 5: `git commit -m "feat(gateway): implement OpenRouter cloud fallback provider"`.

---

### Task 6: Unified Model Gateway & Failover Router

**Files:**
- Create: `src/shamu/gateway/router.py`
- Test: `tests/test_router.py`

- [ ] **Step 1:** Write unit tests in `tests/test_router.py` testing:
  - Route to local Ollama when healthy.
  - Automatic fallback to OpenRouter when Ollama raises `ProviderUnavailableError`.
  - User warning event dispatch during fallback.
  - Raise `ShamuError` if both providers fail.
- [ ] **Step 2:** Run `pytest tests/test_router.py` and confirm failures.
- [ ] **Step 3:** Implement `ModelGateway` in `src/shamu/gateway/router.py`:
  - Coordinates `OllamaProvider` and `OpenRouterProvider`.
  - Manages active routing policy: `LOCAL_ONLY`, `AUTO_FALLBACK`, `CLOUD_ONLY`.
  - Provides seamless `stream_chat()` and `complete_chat()` methods conforming to `ModelProvider`.
- [ ] **Step 4:** Run `pytest tests/test_router.py` and verify all tests pass.
- [ ] **Step 5:** Commit Task 6: `git commit -m "feat(gateway): add unified ModelGateway with automated failover"`.

---

### Task 7: Interactive Terminal REPL & CLI Interface

**Files:**
- Create: `src/shamu/cli.py`
- Test: `tests/test_cli.py`

- [ ] **Step 1:** Write test in `tests/test_cli.py` verifying CLI argument parsing (`--model`, `--fallback`, `--offline`, `--prompt`).
- [ ] **Step 2:** Run `pytest tests/test_cli.py` and confirm failure.
- [ ] **Step 3:** Implement `src/shamu/cli.py`:
  - Rich terminal styling (`rich.console`).
  - Interactive REPL with conversation history maintenance.
  - Streaming token rendering in real time.
  - Special commands: `/status`, `/model`, `/key`, `/clear`, `/exit`.
- [ ] **Step 4:** Run `pytest tests/test_cli.py` and verify pass.
- [ ] **Step 5:** Commit Task 7: `git commit -m "feat(cli): add interactive terminal REPL with live streaming"`.

---

### Task 8: End-to-End System Verification & Benchmark Suite

**Files:**
- Create: `tests/test_e2e_gateway.py`

- [ ] **Step 1:** Write end-to-end integration tests in `tests/test_e2e_gateway.py` verifying end-to-end routing with real or mocked local endpoints.
- [ ] **Step 2:** Run full test suite: `pytest -v`.
- [ ] **Step 3:** Verify all tests pass with 100% success rate.
- [ ] **Step 4:** Document live model setup instructions in `README.md`.
- [ ] **Step 5:** Final commit for Phase 0 & Phase 1: `git commit -m "release: complete Phase 0 and Phase 1 milestone"`.

