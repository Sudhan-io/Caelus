# License & Dependency Compliance Review

> **Document:** `LICENSE_AND_DEPENDENCY_REVIEW.md`  
> **Date Verified:** October 29, 2026  
> **Target:** SHAMU Personal AI Desktop Assistant  
> **Scope:** Software Licenses, Model Weights, Voice Assets, Dependency Supply-Chain Risks.

---

## 1. Executive Licensing Summary

SHAMU is designed to be an open, transparent, and legally clean software project. To ensure maximum flexibility for development, private usage, and potential public open-source distribution:
1. **Core Framework:** Licensed under the permissive **MIT License** or **Apache 2.0 License**.
2. **Third-Party Code Integration:** Permissive components (MIT, Apache 2.0, BSD-3) may be imported as library dependencies.
3. **Copyleft Handling (GPL / AGPL):** Copyleft software—specifically **Piper TTS (`OHF-Voice/piper1-gpl`, GPL-3.0)**—must be integrated strictly across **process boundaries via standard I/O (subprocess execution)** rather than dynamic Python C-extension linking. This preserves the permissive licensing of the SHAMU application core.
4. **Model Weight Verification:** Model weights for local inference (Qwen 2.5, Llama 3.2, Whisper) carry specific terms of use that have been audited and verified for commercial and private compatibility.

---

## 2. Software Component Licensing Audit

| Component | Upstream Repository / Author | Software License | Copyleft Risk | Integration Strategy for SHAMU | Compliance Requirements |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Ollama** | `ollama/ollama` | **MIT License** | None | External CLI / Local HTTP API (`localhost:11434`) | Include MIT copyright notice if redistributing installer. |
| **faster-whisper** | `SYSTRAN/faster-whisper` | **MIT License** | None | Direct Python library import (`import faster_whisper`) | Retain MIT notice. Underlying CTranslate2 is also MIT. |
| **Silero VAD** | `snakers4/silero-vad` | **MIT License** | None | Direct Python library / ONNX model runner | Retain MIT notice. |
| **Piper TTS** | `OHF-Voice/piper1-gpl` | **GPL-3.0** | **STRONG COPYLEFT** | **Subprocess Execution Boundary** (`piper.exe` via stdin/stdout pipe) | If Piper binaries are bundled, source code for Piper must be provided upon request. Main SHAMU code remains MIT. |
| **Model Context Protocol** | `modelcontextprotocol/python-sdk` | **MIT License** | None | Direct Python library import (`mcp`) | Retain MIT notice. |
| **uiautomation** | `yinkaisheng/Python-UIAutomation-for-Windows` | **Apache 2.0** | None | Direct Python library import | Retain Apache 2.0 notice. |
| **PySide6 (Qt)** | The Qt Company | **LGPL-3.0 / Commercial** | Weak Copyleft | Dynamic linking via standard PyPI wheels (`pip install PySide6`) | LGPL allows proprietary or permissive use provided Qt binaries are dynamically linked (standard in Python wheels) and not modified. |
| **Playwright** | Microsoft | **Apache 2.0** | None | Direct Python library import (`playwright`) | Retain Apache 2.0 notice. |
| **Pydantic** | Pydantic Services Inc. | **MIT License** | None | Direct Python library import | Retain MIT notice. |
| **HTTPX** | Encode | **BSD-3-Clause** | None | Direct Python library import | Retain BSD notice. |
| **SQLite3** | SQLite Consortium | **Public Domain** | None | Python standard library (`sqlite3`) | None (Dedicated to public domain). |
| **Keyring** | Jason R. Coombs / PSF | **MIT License** | None | Direct Python library import | Retain MIT notice. |

---

## 3. Model Weights & Voice Asset Licensing Audit

AI models and neural voice checkpoints are governed by custom legal terms separate from software code:

### A. Qwen 2.5 Model Family (Alibaba Cloud)
* **Model:** `Qwen2.5-7B-Instruct`
* **License:** **Apache 2.0 / Qwen Research License Agreement**
* **Terms & Commercial Rights:** Alibaba explicitly permits full commercial use, fine-tuning, and redistribution without royalties, provided the monthly active users (MAU) of the software do not exceed **100 million**.
* **Attribution Requirement:** Must retain Alibaba copyright notices in model metadata.
* **Compatibility with SHAMU:** Fully compatible with private, educational, and standard commercial deployment.

### B. Llama 3.2 Model Family (Meta Platforms)
* **Model:** `Llama-3.2-3B-Instruct` / `Llama-3.2-1B-Instruct`
* **License:** **Meta Llama 3.2 Community License Agreement**
* **Terms & Commercial Rights:** Free for commercial and research use. Requires compliance with Meta's Acceptable Use Policy. Royalty-free unless monthly active users exceed **700 million**.
* **Attribution Requirement:** Any derivative work or interface must state: *"Built with Meta Llama 3.2"*.
* **Compatibility with SHAMU:** Fully compatible.

### C. OpenAI Whisper Model Weights
* **Model:** `whisper-base.en` / `whisper-small.en`
* **License:** **MIT License**
* **Terms & Commercial Rights:** 100% open and unrestricted. Commercial use, modification, and redistribution are unconditionally permitted.

### D. Piper Neural Voice Models (Open Home Foundation / Rhasspy)
* **Models:** `en_US-lessac-medium`, `en_US-amy-medium`, etc.
* **License:** Varies by dataset:
  * Most community voices (`lessac`, `amy`): **Public Domain (CC0)** or **MIT**.
  * Some multi-speaker voices derived from LibriTTS: **Creative Commons Attribution 4.0 (CC-BY 4.0)**.
* **Compliance Requirement:** Audit each voice JSON metadata file (`.onnx.json`) before bundling. For SHAMU, standardize on CC0 or MIT voice assets to avoid attribution or non-commercial encumbrance.

---

## 4. Architectural Isolation of Copyleft Assets (GPL Mitigation)

Because `piper1-gpl` is licensed under GPL-3.0, linking it directly into a Python application using C-extensions or ctypes could legally trigger copyleft inheritance, requiring the entire application to be released under GPL-3.0.

### The Subprocess Isolation Invariant:
SHAMU strictly interacts with Piper through the **standard CLI executable boundary**:

```python
# Permissive MIT Layer (SHAMU Core)
import asyncio

async def synthesize_speech(text: str, model_path: str) -> bytes:
    """Executes Piper as an external OS subprocess.
    Interacts strictly via standard input/output pipes.
    This creates an unambiguous process boundary under GPL FAQ guidelines.
    """
    cmd = ["piper.exe", "--model", model_path, "--output-raw"]
    process = await asyncio.create_subprocess_exec(
        *cmd,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL
    )
    raw_audio, _ = await process.communicate(input=text.encode("utf-8"))
    return raw_audio
```

By communicating strictly across OS process pipes (`stdin`/`stdout`), SHAMU avoids derivative work contamination while maintaining native real-time performance.

---

## 5. Dependency Supply-Chain Risks & Maintenance Health

### A. Health & Maintenance Status Matrix

| Dependency | GitHub Stars | Active Maintainers | Release Cadence | Supply Chain Risk Assessment |
| :--- | :--- | :--- | :--- | :--- |
| **Ollama** | 120k+ | High (Full-time corporate team) | Weekly | **Low.** Extremely mature, audited binaries, extensive community vetting. |
| **faster-whisper** | 15k+ | High (SYSTRAN + OpenVoice community) | Monthly | **Low.** Stable CTranslate2 core, widely used in production transcription. |
| **Silero VAD** | 10k+ | Moderate | Stable / Mature | **Low.** Self-contained ONNX model with zero external network dependencies. |
| **PySide6** | N/A (Official Qt) | Exceptional (The Qt Company) | Continuous | **Very Low.** Enterprise-grade GUI standard with deterministic security patches. |
| **uiautomation** | 4.5k+ | Individual maintainer (yinkaisheng) | Steady | **Medium-Low.** Stable COM wrapper. Codebase is small enough to be easily vendored or forked if abandoned. |
| **FastMCP (mcp SDK)**| 8k+ | High (Anthropic + Community) | Bi-weekly | **Low.** Industry standard protocol for AI tool integration. |

### B. Supply Chain Security Recommendations for SHAMU:
1. **Pinned Dependency Versions:** Use `requirements.lock` or `pyproject.toml` with strict hash pinning (`poetry` or `pip-tools`) to prevent unexpected upstream dependency updates.
2. **Offline-Capable Wheel Caching:** Ensure all critical wheels (PySide6, onnxruntime, sounddevice) can be cached locally so the assistant can be built in an air-gapped environment.
3. **No Automatic Script Execution:** Never allow `pip` post-install scripts or third-party plugins to execute arbitrary compilation without review.

