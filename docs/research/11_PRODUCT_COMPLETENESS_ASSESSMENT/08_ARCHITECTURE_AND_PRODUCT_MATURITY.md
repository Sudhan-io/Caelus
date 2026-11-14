# S.H.A.M.U. — System Architecture, Developer Experience & Release Maturity

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/08_ARCHITECTURE_AND_PRODUCT_MATURITY.md`  
**Author:** Chief Engineering Coordinator (Specialist Agent E8 Audit Report)  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. Architectural Modularity & Extensibility

- **Tools Extensibility**: Declarative `ToolCapability` (`tool_registry.py:10-30`) and `ToolExecutor.register_custom_executor` (`firewall.py:553`) allow in-process Python registration. However, built-in tools are hardcoded in a monolithic `if-elif` chain (`firewall.py:563-650`), and no dynamic plugin discovery exists.
- **Model Extensibility**: `ModelProvider` protocol exists (`protocols.py:69-92`), but `ModelGateway` (`router.py:23-50`) is tightly coupled to Ollama and OpenRouter with a rigid 3-way `RoutingPolicy`. Adding direct Anthropic/OpenAI providers requires refactoring the gateway constructor.
- **Peripherals Extensibility**: Clean protocols exist (`SpeechToTextEngine`, `TextToSpeechEngine`, `AudioCapture`), but implementations are hardcoded defaults without a config-driven factory.

---

## 2. Configuration Management

- **Pydantic v2 Schemas**: `src/shamu/config.py` enforces strict type validation (`SpeechConfig`, `MemoryConfig`, `InferenceConfig`, `ShamuConfig`).
- **Atomic Persistence**: `save_to_file` uses atomic temporary file replacement (`.config.tmp` + `os.replace`).
- **Fail-Safe Recovery**: `load_from_file` catches syntax/validation errors, archives damaged files to `config.json.corrupted`, and falls back to defaults safely.
- **Secrets Management**: Windows DPAPI / Credential Manager via `keyring` (service `shamu_assistant`) with environment variable fallback (`<SERVICE>_API_KEY`).
- **Gaps**: Zero GUI settings dialog (users must edit JSON manually); `ShamuConfig` lacks automatic `SHAMU_*` environment variable binding.

---

## 3. Data Persistence & Security Isolation

- **Production-Grade State Segregation**: All runtime state is anchored to `%USERPROFILE%\.shamu`:
  - Memory DB: `~/.shamu/data/memory.db` (SQLite WAL, busy_timeout=30s).
  - Audit Log: `~/.shamu/audit/audit.jsonl` (HMAC-SHA-256 chain).
  - Checkpoints: `~/.shamu/checkpoints/checkpoints.db`.
  - Master Key: Windows Credential Manager (`shamu_audit_ledger` / `master_key`), fallback to DPAPI `~/.shamu/master.key`.
- **Workspace Security Containment**: Workspace defaults to `Path.cwd()`. `WindowsPathGuard` (`path_guard.py:14-53`) denylists `.shamu`, `master.key`, `audit.db`, `audit.key`, blocking any LLM tool access fail-closed.

---

## 4. Packaging & Installation Assessment

- **Source Installation**: `pip install -e ".[all]"` provides `shamu` (CLI) and `shamu-gui` (GUI) console entry points.
- **PyInstaller Standalone Distribution**: Dual-target build (`shamu.spec`) generates `dist\SHAMU\` (372 MB) with `SHAMU.exe` (windowed GUI without console flash) and `shamu-cli.exe` (console mode), bundling ONNX runtime, PortAudio DLLs, and Qt styles. `get_resource_path()` resolves runtime assets via `_MEIPASS`.
- **Packaging Gaps**: No Windows installer (`.msi` / Inno Setup), no Start Menu or Desktop shortcuts, no PATH registration, no code signing (`codesign_identity=None`), and external prerequisites (Ollama, models) require manual setup.

---

## 5. Developer Experience & Continuous Integration

- **Testing Infrastructure**: 477 automated tests across 44 test files in `tests/` with a 100% pass baseline.
- **Documentation Gaps**: `README.md` quickstart only specifies `pip install -e ".[dev]"`, omitting extras needed for GUI (`[desktop]`), speech (`[speech]`), and memory (`[memory]`). No `CONTRIBUTING.md` exists.
- **CI/CD Deficiency**: **ZERO CI WORKFLOWS** (`.github` directory is missing). There are no automated pull request checks, matrix testing, or automated release builds.

---

## 6. Technical Debt & Scaling Bottlenecks

1. **Single-Process GIL Bottleneck**: Running the Qt GUI, asyncio loop, Whisper STT, and audio capture in a single Python process risks UI frame drops and jitter under heavy compute loads.
2. **Monolithic Tool Dispatch**: Tools intermix OS, filesystem, and memory logic in `firewall.py`.
3. **Synchronous Audit Lock**: A single `threading.Lock()` serializes all tool completions and disk I/O.
4. **Code Duplication**: Sanitization regexes and helpers are duplicated between `orchestrator.py:26-50` and `app.py:44-68`.
