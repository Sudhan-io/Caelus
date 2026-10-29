# SHAMU — Personal AI Desktop Assistant

**SHAMU** is a modular, local-first personal AI desktop assistant engineered for Windows 11. It operates with zero idle background drain, respects strict user privacy, and runs on an asymmetric hardware pipeline (local LLM on discrete GPU, neural speech on CPU).

## Key Features

- **Local-First Model Routing:** Primary inference runs locally via Ollama (`Qwen2.5-7B-Instruct-Q4_K_M`), with seamless failover to OpenRouter for complex tasks.
- **Asymmetric Hardware Offloading:** Full 6 GB GPU VRAM dedicated to LLM inference; speech recognition (Faster-Whisper INT8) and neural TTS (Piper) run on CPU cores.
- **Zero-Daemon Architecture:** Launches on demand; unloads model weights when inactive to free GPU memory for games and creative apps.
- **3-Tier Security Firewall:** No unrestricted autonomous shell access. Reversible actions are audited, while destructive operations require explicit human confirmation.
- **Transparent Memory:** User instructions stored in user-editable Markdown (`profile.md`), backed by sub-millisecond SQLite FTS5 conversation search.

## Quickstart (Phase 1 CLI REPL)

### 1. Setup Environment
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### 2. Configure Local Model
Ensure Ollama is running with model weights configured on drive `D:`:
```powershell
[System.Environment]::SetEnvironmentVariable('OLLAMA_MODELS', 'D:\ollama_models', 'User')
ollama pull qwen2.5:7b-instruct-q4_K_M
```

### 3. Launch Interactive REPL
```powershell
shamu
```
Or with specific options:
```powershell
shamu --prompt "Summarize the current project architecture"
shamu --model qwen2.5:7b-instruct-q4_K_M --offline
```

## Documentation & Research

- **Master Research Index:** [`docs/research/SHAMU_RESEARCH_INDEX.md`](./docs/research/SHAMU_RESEARCH_INDEX.md)
- **Open-Source Comparisons:** [`docs/research/ASSISTANT_PROJECT_COMPARISON.md`](./docs/research/ASSISTANT_PROJECT_COMPARISON.md)
- **Architecture Proposal:** [`docs/research/SHAMU_ARCHITECTURE_PROPOSAL.md`](./docs/research/SHAMU_ARCHITECTURE_PROPOSAL.md)
- **Security & Threat Model:** [`docs/research/SECURITY_REVIEW.md`](./docs/research/SECURITY_REVIEW.md)
- **Hardware Performance:** [`docs/research/RESOURCE_AND_PERFORMANCE.md`](./docs/research/RESOURCE_AND_PERFORMANCE.md)
- **Implementation Roadmap:** [`docs/research/SHAMU_IMPLEMENTATION_ROADMAP.md`](./docs/research/SHAMU_IMPLEMENTATION_ROADMAP.md)

## License
MIT License.

