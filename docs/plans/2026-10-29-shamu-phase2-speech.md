# SHAMU Phase 2 Implementation Plan — Push-to-Talk Speech Pipeline

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a robust, low-latency, 100% CPU-offloaded speech pipeline for SHAMU comprising non-blocking audio capture, Silero VAD silence detection, Faster-Whisper INT8 transcription, and streaming neural text-to-speech with sentence-boundary chunking.

**Architecture:** An asynchronous, thread-safe speech pipeline that runs completely on the Intel Core i5-12450HX CPU, preserving 100% of the RTX 3050's 6 GB VRAM for LLM inference. Audio capture operates via `sounddevice` at 16 kHz mono. Silero VAD monitors 32 ms chunks, automatically finalizing the recording upon detecting 600 ms of trailing silence. `faster-whisper` transcribes on CPU in INT8 mode (<350 ms). Synthesized responses are generated incrementally using sentence-boundary detection (`.`, `!`, `?`), piping chunks to the TTS engine so voice playback begins while the LLM continues generating subsequent sentences.

**Tech Stack:** Python 3.12, `sounddevice>=0.4.6`, `numpy>=1.26.0`, `onnxruntime>=1.17.0`, `faster-whisper>=1.0.0`, Piper TTS / SAPI5 fallback, `asyncio`.

**Spec:** [`docs/research/SHAMU_ARCHITECTURE_PROPOSAL.md`](../research/SHAMU_ARCHITECTURE_PROPOSAL.md) and [`docs/research/COMPONENT_RESEARCH.md`](../research/COMPONENT_RESEARCH.md).

## Global Constraints

- **CPU Offloading:** Speech-to-Text (`faster-whisper`), VAD, and TTS must run on CPU (`device="cpu", compute_type="int8"`). Zero GPU VRAM allocation.
- **Audio Format:** 16 kHz, 16-bit mono PCM audio buffers.
- **VAD Threshold:** 600 ms of continuous silence after speech marks the end of an utterance.
- **Graceful TTS Fallback:** If the external Piper binary or neural voice model is not installed, the TTS subsystem must automatically fall back to Windows SAPI5 / system TTS without crashing.
- **Push-to-Talk State Machine:** The microphone must remain completely closed when idle; recording only occurs during active push-to-talk sessions.

## Review Focus

1. **Audio Device Missing / Disconnected:** If no default microphone is connected, the capture layer must fail with a descriptive `AudioDeviceError` rather than crashing the Python process.
2. **Buffer Underrun / Clipping:** Audio queues must be bounded and thread-safe between the real-time C sounddevice callback and the Python asyncio event loop.
3. **Barge-In Interruption:** When new speech is initiated while the assistant is speaking, any active audio playback stream and pending TTS synthesis tasks must be cancelled instantaneously (<50 ms).
4. **Zero-Byte Audio Handling:** If a user triggers push-to-talk but remains silent or ambient noise triggers a false start, VAD must timeout safely and reject empty buffers without sending zero-byte audio to Faster-Whisper.
5. **Sentence Boundary Chunking:** Abbreviations (e.g. `Mr.`, `Dr.`, `e.g.`, `v0.1.0`) must not prematurely split sentences.

---

## Tasks

### Task 1: Speech Dependencies & Audio Protocols

**Files:**
- Modify: `pyproject.toml`
- Modify: `src/shamu/protocols.py`
- Create: `src/shamu/speech/__init__.py`
- Test: `tests/test_speech_protocols.py`

- [ ] **Step 1:** Write `tests/test_speech_protocols.py` validating `SpeechToTextEngine`, `TextToSpeechEngine`, and `AudioCapture` protocols.
- [ ] **Step 2:** Add `AudioDeviceError` and `SpeechProcessingError` to `src/shamu/protocols.py`.
- [ ] **Step 3:** Install speech dependencies (`pip install sounddevice numpy onnxruntime faster-whisper`).
- [ ] **Step 4:** Run `pytest tests/test_speech_protocols.py` and verify all tests pass.
- [ ] **Step 5:** Commit Task 1: `git commit -m "feat(speech): add speech subsystem protocols and install dependencies"`.

---

### Task 2: Push-to-Talk Audio Capture & Ring Buffer

**Files:**
- Create: `src/shamu/speech/audio_capture.py`
- Test: `tests/test_audio_capture.py`

- [ ] **Step 1:** Write unit test in `tests/test_audio_capture.py` using mocked `sounddevice.InputStream` verifying:
  - Start capture opens 16 kHz stream.
  - Incoming float32 audio chunks are converted to int16 PCM bytes.
  - Stop capture cleanly closes stream and returns complete audio buffer.
- [ ] **Step 2:** Implement `AudioCapture` in `src/shamu/speech/audio_capture.py`.
- [ ] **Step 3:** Run `pytest tests/test_audio_capture.py` and verify pass.
- [ ] **Step 4:** Commit Task 2: `git commit -m "feat(speech): implement Push-to-Talk 16kHz audio capture"`.

---

### Task 3: Silero Voice Activity Detector (VAD)

**Files:**
- Create: `src/shamu/speech/vad.py`
- Test: `tests/test_vad.py`

- [ ] **Step 1:** Write unit tests in `tests/test_vad.py` testing:
  - Energy-based / state-machine speech detection on 32 ms audio frames (512 samples at 16 kHz).
  - Transition from SILENCE -> SPEECH -> TRAILING_SILENCE -> FINISHED.
  - Trailing silence threshold (600 ms).
- [ ] **Step 2:** Implement `SileroVAD` in `src/shamu/speech/vad.py` with ONNX Runtime CPU runner and fallback threshold detector.
- [ ] **Step 3:** Run `pytest tests/test_vad.py` and verify pass.
- [ ] **Step 4:** Commit Task 3: `git commit -m "feat(speech): implement Silero VAD silence detection state machine"`.

---

### Task 4: Faster-Whisper Speech-to-Text (STT on CPU)

**Files:**
- Create: `src/shamu/speech/stt.py`
- Test: `tests/test_stt.py`

- [ ] **Step 1:** Write unit tests in `tests/test_stt.py` with mocked Whisper model verifying:
  - Transcription of 16 kHz int16 audio buffers.
  - Setting `device="cpu", compute_type="int8"`.
  - Empty or near-silent audio handling returns empty string without error.
- [ ] **Step 2:** Implement `FasterWhisperSTT` in `src/shamu/speech/stt.py`.
- [ ] **Step 3:** Run `pytest tests/test_stt.py` and verify pass.
- [ ] **Step 4:** Commit Task 4: `git commit -m "feat(speech): implement Faster-Whisper CPU INT8 speech recognition"`.

---

### Task 5: Sentence-Level Streaming Text-to-Speech (TTS)

**Files:**
- Create: `src/shamu/speech/sentence_splitter.py`
- Create: `src/shamu/speech/tts.py`
- Test: `tests/test_tts.py`

- [ ] **Step 1:** Write unit tests in `tests/test_tts.py` verifying:
  - Sentence splitter handles periods, exclamation marks, question marks, and preserves abbreviations (`Dr.`, `e.g.`, `v1.0`).
  - TTS synthesizer dispatches audio stream.
  - SAPI5 fallback synthesis on Windows when Piper binary is absent.
- [ ] **Step 2:** Implement `SentenceSplitter` in `src/shamu/speech/sentence_splitter.py`.
- [ ] **Step 3:** Implement `TextToSpeech` in `src/shamu/speech/tts.py`.
- [ ] **Step 4:** Run `pytest tests/test_tts.py` and verify pass.
- [ ] **Step 5:** Commit Task 5: `git commit -m "feat(speech): implement sentence-boundary streaming TTS"`.

---

### Task 6: Unified Voice Pipeline & CLI Voice Mode

**Files:**
- Create: `src/shamu/speech/pipeline.py`
- Modify: `src/shamu/cli.py`
- Test: `tests/test_speech_pipeline.py`

- [ ] **Step 1:** Write integration test in `tests/test_speech_pipeline.py` connecting simulated audio input -> STT -> Model Gateway -> TTS output stream.
- [ ] **Step 2:** Implement `VoicePipeline` orchestrator in `src/shamu/speech/pipeline.py`.
- [ ] **Step 3:** Update `src/shamu/cli.py` with `--voice` flag and interactive `/listen` push-to-talk REPL command.
- [ ] **Step 4:** Run full test suite: `pytest -v`.
- [ ] **Step 5:** Final commit for Phase 2: `git commit -m "release: complete Phase 2 Push-to-Talk speech pipeline"`.
