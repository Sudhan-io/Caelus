# S.H.A.M.U. — Deliverable 10: Phase 1 Concrete Execution Specification

> **Document:** `docs/research/10_PHASE1_EXECUTION_SPECIFICATION.md`  
> **Project:** S.H.A.M.U. (Personal AI Desktop Assistant)  
> **Status:** Implementation Blueprint Ready for Approval  
> **Date:** October 30, 2026

---

## 1. Phase 1 Objective & Scope

The objective of **Phase 1** is to build the **High-Fidelity, Sub-400ms Voice Pipeline**:
1. Upgrade the speech-to-text engine to **Faster-Whisper `large-v3-turbo`** running in **INT8 mode on Intel P-Cores**.
2. Build the **Dynamic Lexicon Context Biasing engine** (`initial_prompt`) so technical terms, project names, and slang are transcribed with zero phonetic corruption.
3. Implement **Windows CPU thread affinity pinning**, binding speech decoding to physical P-cores (`0x0F` mask) and setting `cpu_threads=4`.
4. Integrate **Silero VAD v5** with 200ms pre-speech buffering and 350ms post-speech padding to prevent truncated words.
5. Upgrade the **SentenceSplitter streaming TTS pipeline**, feeding Piper TTS within 150ms of the first emitted token clause to achieve sub-400ms Time-to-First-Audio.

> [!IMPORTANT]
> This specification is an architectural plan. Implementation will not begin until explicit user permission is granted.

---

## 2. Dependency Manifest Additions

The existing virtual environment (`.venv`) already has `sounddevice`, `numpy`, `PySide6`, `pydantic`, and `faster-whisper`. For Phase 1, dependencies will be strictly pinned:

```toml
# pyproject.toml additions
dependencies = [
    "faster-whisper>=1.0.3",
    "piper-tts>=1.2.0",
    "onnxruntime>=1.18.0",
    "sounddevice>=0.4.6",
    "numpy>=1.26.0,<3.0.0",
    "pydantic>=2.7.0",
    "psutil>=6.0.0",
    "pyside6>=6.7.0",
]
```

---

## 3. Exact Files to Create and Modify

```
src/shamu/
├── speech/
│   ├── audio_capture.py       # UPGRADE: Add 200ms pre-speech ring buffer
│   ├── vad.py                 # UPGRADE: Silero VAD v5 with dynamic padding (350ms)
│   ├── stt.py                 # UPGRADE: faster-whisper large-v3-turbo + P-core affinity
│   ├── lexicon.py             # NEW: Dynamic Lexicon Context Biasing Generator
│   ├── sentence_splitter.py   # UPGRADE: Sub-sentence clause boundary detection
│   └── tts.py                 # UPGRADE: Non-blocking Piper sentence worker
├── config.py                  # UPGRADE: Add speech tuning & lexicon config fields
└── types.py                   # UPGRADE: AudioTurn, LexiconContext, VoiceState models
tests/
├── test_speech_stt.py         # NEW: Accuracy benchmarks for technical vocabulary
├── test_speech_lexicon.py     # NEW: Context prompt generation tests
├── test_speech_latency.py     # NEW: End-to-end Time-to-First-Audio latency tests
└── test_sentence_splitter.py  # UPGRADE: Clause boundary regression tests
```

---

## 4. Detailed Component Implementation Specs

### A. Dynamic Lexicon Context Biasing (`src/shamu/speech/lexicon.py`)
* **Purpose:** Constructs an autoregressive prompt prefix string (up to 224 tokens) to bias Whisper's beam search decoder.
* **Sources:**
  1. Base Jargon: `"S.H.A.M.U., Disha, Gravitas, OpenClaw, OpenJarvis, PySide6, Ollama, CTranslate2, Pydantic"`
  2. Active Workspace: Scan open repository root folder name and recent `.py` filenames.
  3. User Lexicon: Load custom terms from `data/lexicon.json`.
* **Output Format:**
  ```python
  def build_initial_prompt(workspace_terms: list[str]) -> str:
      return (
          f"Technical voice session with S.H.A.M.U. discussing software engineering, "
          f"featuring PySide6, Ollama, Gravitas, Faster-Whisper, and {', '.join(workspace_terms)}."
      )
  ```

### B. P-Core Affinity Pinning (`src/shamu/speech/stt.py`)
* **Purpose:** Prevent Intel 12th Gen E-Core synchronization poisoning.
* **Implementation:**
  ```python
  import psutil
  from faster_whisper import WhisperModel

  class SpeechRecognizer:
      def __init__(self, model_size: str = "large-v3-turbo"):
          # Pin worker to physical P-cores (cores 0-3 on i5-12450HX)
          p = psutil.Process()
          p.cpu_affinity([0, 1, 2, 3])
          
          self.model = WhisperModel(
              model_size,
              device="cpu",
              compute_type="int8",
              cpu_threads=4,      # 4 physical P-cores
              num_workers=1
          )
  ```

### C. Ring-Buffered Audio Capture with Padding (`src/shamu/speech/audio_capture.py` & `vad.py`)
* **Audio Format:** 16,000 Hz, 16-bit Mono PCM.
* **Pre-Speech Buffer:** Circular `collections.deque(maxlen=6)` storing 200 ms of audio chunks.
* **Post-Speech Padding:** Keeps recording for 350 ms after Silero VAD flags `is_speech=False`, preventing clipped word endings.

### D. Sub-Sentence Streaming TTS (`src/shamu/speech/sentence_splitter.py`)
* Detects clause boundaries (`,`, `;`, `:`, `.`, `!`, `?`, `\n`) when token buffer length $\ge 5$ words.
* Emits clause immediately to Piper TTS worker queue while subsequent tokens generate.

---

## 5. Verification Commands & Acceptance Criteria

When Phase 1 execution is authorized, the following test battery will validate completion:

```bash
# 1. Run unit tests for dynamic lexicon generation
pytest tests/test_speech_lexicon.py -v

# 2. Run STT technical vocabulary accuracy test (must achieve 100% on domain terms)
pytest tests/test_speech_stt.py -v -k "test_technical_vocabulary_transcription"

# 3. Run end-to-end voice latency test (TTFA must be < 450ms)
pytest tests/test_speech_latency.py -v

# 4. Verify existing 42 regression tests remain passing
pytest tests/ -v
```

### Empirical Acceptance Gate:
1. Whisper `large-v3-turbo` (INT8) transcribes technical phrases (*"Launch PySide6 with Gravitas verification"*) with **zero phonetic errors**.
2. Time-to-First-Audio is measured at **$< 450 \text{ ms}$** on the Intel i5-12450HX CPU.
3. System memory footprint for speech services remains **$< 1.5 \text{ GB}$**, with **0 MB GPU VRAM utilized**.

