# Phase 1 Implementation Plan — High-Fidelity Speech Pipeline & Dynamic Lexicon

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a top-tier, low-latency, 100% CPU-offloaded speech pipeline for S.H.A.M.U. featuring Whisper `large-v3-turbo` with INT8 quantization, Intel P-core affinity pinning, dynamic vocabulary context biasing (`initial_prompt`), pre-speech ring buffering, and sub-sentence clause streaming TTS.

**Architecture:** The speech subsystem operates completely on the Intel Core i5-12450HX CPU without consuming GPU VRAM, keeping the RTX 3050 dedicated to LLM inference. Audio capture runs 16 kHz mono PCM with a 200 ms circular ring buffer that prevents initial consonant clipping. `faster-whisper` `large-v3-turbo` executes in INT8 quantized mode with threads explicitly pinned to physical Performance-cores (`0x0F` affinity mask, 4 threads), eliminating E-core synchronization throttling. A `DynamicLexicon` engine continuously extracts active workspace terms, project jargon, and user vocabulary (`data/lexicon.json`), formatting them into a natural 224-token prompt prefix injected via Whisper's `initial_prompt`. Synthesized speech is streamed via an upgraded `SentenceSplitter` that emits on clause boundaries (commas, semicolons, sentence ends) when buffer criteria are met, cutting Time-to-First-Audio (TTFA) to under 400 ms.

**Tech Stack:** Python 3.12, `faster-whisper>=1.0.3`, `piper-tts>=1.2.0`, `sounddevice>=0.4.6`, `numpy>=1.26.0,<3.0.0`, `psutil>=6.0.0`, `onnxruntime>=1.17.0`, `pydantic>=2.7.0`, `asyncio`, `pytest`.

**Spec:** [`docs/research/10_PHASE1_EXECUTION_SPECIFICATION.md`](../research/10_PHASE1_EXECUTION_SPECIFICATION.md) and [`docs/research/06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md`](../research/06_HARDWARE_DEPLOYMENT_PERFORMANCE_PLAN.md).

## Global Constraints

- **Zero GPU VRAM Usage:** Speech-to-Text (`faster-whisper`), VAD (`Silero`), and TTS (`Piper`) must run strictly on CPU (`device="cpu", compute_type="int8"`). Zero CUDA VRAM allocation.
- **Intel P-Core Thread Affinity:** Worker threads for heavy neural inference must be pinned to physical P-cores (cores 0, 1, 2, 3) to prevent 12th-Gen E-core poisoning.
- **Whisper Token Budget:** Dynamic `initial_prompt` generation must strictly respect Whisper's 224-token prefix limit to prevent decoder context overflow.
- **Deterministic Audio Specs:** 16,000 Hz, 16-bit mono PCM throughout the entire capture, VAD, and transcription pipeline.
- **Backward Compatibility:** All existing 42 automated tests must continue to pass with zero regressions.

## Review Focus

1. **OS Affinity Fallback:** On non-Windows platforms or environments where `psutil.cpu_affinity` fails due to permission constraints, affinity setting must degrade gracefully without raising unhandled exceptions.
2. **Dynamic Lexicon Missing File:** If `data/lexicon.json` does not exist or contains invalid JSON, the lexicon generator must create a default file or fall back to base system vocabulary without failing.
3. **Punctuation Truncation in Clause Splitting:** Sub-sentence clause splitting must never split inside abbreviations (`e.g.`, `Dr.`, `i.e.`) or decimal numbers (`3.14`, `v1.0`).
4. **Ring Buffer Overrun/Underrun:** Circular audio deques must be thread-safe between sounddevice C callbacks and Python asyncio consumer tasks.
5. **Whisper Transcription Failures:** In the event of silent audio, corrupted PCM buffers, or CTranslate2 inference exceptions, `FasterWhisperSTT.transcribe()` must return an empty string or raise a typed `SpeechProcessingError` rather than crashing the process.

---

## Tasks

### Task 1: Speech Configuration & Types Expansion

**Files:**
- Modify: `src/shamu/config.py`
- Modify: `src/shamu/types.py`
- Test: `tests/test_config.py`
- Test: `tests/test_types.py`

**Interfaces:**
- Consumes: Existing `ShamuConfig` and Pydantic types.
- Produces: `SpeechConfig` embedded in `ShamuConfig` with fields: `stt_model_size: str = "large-v3-turbo"`, `stt_cpu_threads: int = 4`, `stt_p_cores: list[int] = [0, 1, 2, 3]`, `vad_trailing_silence_ms: int = 400`, `pre_speech_buffer_ms: int = 200`, `custom_lexicon_path: str = "data/lexicon.json"`.

- [ ] **Step 1: Write the failing test in `tests/test_config.py`**
```python
def test_speech_config_defaults():
    cfg = ShamuConfig()
    assert cfg.speech.stt_model_size == "large-v3-turbo"
    assert cfg.speech.stt_cpu_threads == 4
    assert cfg.speech.stt_p_cores == [0, 1, 2, 3]
    assert cfg.speech.pre_speech_buffer_ms == 200
    assert cfg.speech.custom_lexicon_path == "data/lexicon.json"
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_config.py -k "test_speech_config_defaults" -v`
Expected: FAIL (`AttributeError: 'ShamuConfig' object has no attribute 'speech'`)

- [ ] **Step 3: Implement `SpeechConfig` in `src/shamu/config.py` and export in `src/shamu/types.py`**
Add `SpeechConfig(BaseModel)` to `src/shamu/config.py` with default values matching the specification, and include `speech: SpeechConfig = Field(default_factory=SpeechConfig)` in `ShamuConfig`.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_config.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/config.py src/shamu/types.py tests/test_config.py
git commit -m "feat(config): add SpeechConfig model and defaults for high-fidelity speech"
```

---

### Task 2: Dynamic Lexicon & Context Prompt Biasing Engine

**Files:**
- Create: `src/shamu/speech/lexicon.py`
- Create: `tests/test_speech_lexicon.py`
- Create: `data/lexicon.json`

**Interfaces:**
- Consumes: Workspace filesystem paths, `data/lexicon.json`.
- Produces: `DynamicLexicon.build_initial_prompt(workspace_dir: Optional[Path] = None, max_tokens: int = 224) -> str`.

- [ ] **Step 1: Write the failing test in `tests/test_speech_lexicon.py`**
```python
def test_dynamic_lexicon_generation(tmp_path):
    lexicon_file = tmp_path / "lexicon.json"
    lexicon_file.write_text('{"terms": ["PySide6", "Gravitas", "S.H.A.M.U.", "Ollama"]}')
    
    lex = DynamicLexicon(custom_lexicon_path=lexicon_file)
    prompt = lex.build_initial_prompt(workspace_dir=tmp_path)
    
    assert "PySide6" in prompt
    assert "Gravitas" in prompt
    assert "S.H.A.M.U." in prompt
    assert len(prompt.split()) < 224

def test_dynamic_lexicon_missing_file(tmp_path):
    missing_file = tmp_path / "nonexistent.json"
    lex = DynamicLexicon(custom_lexicon_path=missing_file)
    prompt = lex.build_initial_prompt()
    assert "S.H.A.M.U." in prompt
    assert missing_file.exists()
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_speech_lexicon.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'shamu.speech.lexicon'`)

- [ ] **Step 3: Implement `DynamicLexicon` in `src/shamu/speech/lexicon.py`**
Implement the class:
- Maintain default core terms: `["S.H.A.M.U.", "Disha", "Gravitas", "OpenClaw", "OpenJarvis", "PySide6", "Ollama", "Whisper", "Piper", "Pydantic", "CTranslate2"]`.
- Auto-create `data/lexicon.json` with initial terms if not present.
- Scan workspace directory for `.py` module names, directory names, and git branch if provided.
- Format into a natural priming sentence: `"The following is a technical voice conversation with S.H.A.M.U. discussing software engineering, including {terms}."`
- Truncate terms safely so total token approximation stays within 224 tokens.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_speech_lexicon.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/speech/lexicon.py tests/test_speech_lexicon.py data/lexicon.json
git commit -m "feat(speech): implement DynamicLexicon context biasing engine"
```

---

### Task 3: Faster-Whisper Upgrade with P-Core Affinity & `initial_prompt`

**Files:**
- Modify: `src/shamu/speech/stt.py`
- Modify: `tests/test_stt.py`

**Interfaces:**
- Consumes: `DynamicLexicon`, `psutil`.
- Produces: `FasterWhisperSTT.transcribe(audio_data: bytes, sample_rate: int = 16000, initial_prompt: Optional[str] = None) -> str`.

- [ ] **Step 1: Write the failing test in `tests/test_stt.py`**
```python
@pytest.mark.asyncio
async def test_stt_transcription_with_initial_prompt(monkeypatch):
    captured_kwargs = {}
    class CapturingWhisperModel:
        def __init__(self, *args, **kwargs):
            captured_kwargs.update(kwargs)
        def transcribe(self, audio_array, **kwargs):
            captured_kwargs.update(kwargs)
            return [MockSegment(" Hello from Faster Whisper with S.H.A.M.U.")], None

    monkeypatch.setattr("shamu.speech.stt.WhisperModel", CapturingWhisperModel)

    stt = FasterWhisperSTT(model_size="large-v3-turbo", p_cores=[0, 1, 2, 3])
    dummy_audio = np.zeros(16000, dtype=np.int16).tobytes()
    prompt = "Technical discussion on PySide6 and S.H.A.M.U."
    
    text = await stt.transcribe(dummy_audio, initial_prompt=prompt)
    assert text == "Hello from Faster Whisper with S.H.A.M.U."
    assert captured_kwargs.get("initial_prompt") == prompt
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_stt.py -k "test_stt_transcription_with_initial_prompt" -v`
Expected: FAIL (`TypeError: FasterWhisperSTT.__init__() got unexpected keyword argument 'p_cores'` or unexpected `initial_prompt`)

- [ ] **Step 3: Implement P-Core affinity & `initial_prompt` support in `src/shamu/speech/stt.py`**
- Update `FasterWhisperSTT.__init__`:
  - Default `model_size="large-v3-turbo"`.
  - Accept `p_cores: Optional[List[int]] = None`.
- In `_get_model()`:
  - If `self.p_cores` is set, attempt `psutil.Process().cpu_affinity(self.p_cores)` wrapped in `try/except (AttributeError, OSError, psutil.Error): pass`.
- Update `_sync_transcribe(audio_float, initial_prompt=None)`:
  - Pass `initial_prompt=initial_prompt` into `model.transcribe()`.
- Update `async def transcribe(audio_data, sample_rate=16000, initial_prompt=None)`.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_stt.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/speech/stt.py tests/test_stt.py
git commit -m "feat(speech): upgrade FasterWhisperSTT with P-core affinity and initial_prompt"
```

---

### Task 4: Audio Capture Pre-Speech Ring Buffer & Boundary Padding

**Files:**
- Modify: `src/shamu/speech/audio_capture.py`
- Modify: `tests/test_audio_capture.py`

**Interfaces:**
- Consumes: `sounddevice`, `collections.deque`.
- Produces: `PushToTalkCapture(sample_rate=16000, block_size=512, pre_buffer_ms=200)`.

- [ ] **Step 1: Write the failing test in `tests/test_audio_capture.py`**
```python
def test_capture_pre_speech_ring_buffer():
    capture = PushToTalkCapture(sample_rate=16000, block_size=512, pre_buffer_ms=200)
    # 200 ms at 16kHz int16 (32ms per 512-sample block) = ~6 blocks
    assert capture.pre_buffer_blocks >= 6
    
    # Simulate feeding chunks while idle/pre-recording
    chunk = np.ones(512, dtype=np.int16).tobytes()
    for _ in range(10):
        capture._audio_callback(np.ones((512, 1), dtype=np.int16), 512, None, None)
    
    # Starting capture should prepend pre-buffered blocks
    capture.start()
    assert len(capture._chunks) >= 6
    data = capture.stop()
    assert len(data) >= 6 * 512 * 2
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_audio_capture.py -k "test_capture_pre_speech_ring_buffer" -v`
Expected: FAIL (`AttributeError: 'PushToTalkCapture' object has no attribute 'pre_buffer_blocks'`)

- [ ] **Step 3: Implement pre-buffer ring in `src/shamu/speech/audio_capture.py`**
- In `__init__`, calculate `self.pre_buffer_blocks = math.ceil((pre_buffer_ms / 1000.0) * sample_rate / block_size)`.
- Maintain `self._ring_buffer = collections.deque(maxlen=self.pre_buffer_blocks)`.
- In `_audio_callback`, when not recording, append incoming chunks to `_ring_buffer`.
- In `start()`, initialize `self._chunks` with contents of `list(self._ring_buffer)` before recording begins.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_audio_capture.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/speech/audio_capture.py tests/test_audio_capture.py
git commit -m "feat(speech): implement pre-speech circular ring buffer in AudioCapture"
```

---

### Task 5: Sub-Sentence Clause Splitting for Fast TTFA

**Files:**
- Modify: `src/shamu/speech/sentence_splitter.py`
- Create: `tests/test_sentence_splitter_clauses.py`

**Interfaces:**
- Consumes: Streaming text chunks from LLM.
- Produces: `SentenceSplitter.feed(text_chunk: str, enable_clause_splitting: bool = True) -> List[str]`.

- [ ] **Step 1: Write the failing test in `tests/test_sentence_splitter_clauses.py`**
```python
def test_clause_splitting_first_clause():
    splitter = SentenceSplitter(min_clause_words=4)
    # The first clause should split on comma if word count threshold is reached
    chunks = splitter.feed("Checking your local repositories now, please hold on.")
    assert len(chunks) == 2
    assert chunks[0] == "Checking your local repositories now,"
    assert chunks[1] == "please hold on."

def test_clause_splitting_ignores_abbreviations_and_numbers():
    splitter = SentenceSplitter()
    chunks = splitter.feed("I found version 3.14 on Dr. Smith's system today.")
    assert len(chunks) == 1
    assert chunks[0] == "I found version 3.14 on Dr. Smith's system today."
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_sentence_splitter_clauses.py -v`
Expected: FAIL (`TypeError: SentenceSplitter.__init__() got unexpected keyword argument 'min_clause_words'`)

- [ ] **Step 3: Implement clause boundary detection in `src/shamu/speech/sentence_splitter.py`**
- Update `SentenceSplitter.__init__(min_clause_words: int = 4)`:
- In `feed()`:
  - If no sentence terminator (`.!?`) is found yet, check for clause punctuation (`,;:---\n`) if word count in buffer $\ge \text{min\_clause\_words}$.
  - Ensure digits before/after punctuation are not split (e.g. `3.14`).
  - Preserve abbreviation exclusion list.

- [ ] **Step 4: Run test to verify it passes**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_sentence_splitter_clauses.py -v`
Expected: PASS

- [ ] **Step 5: Commit**
```bash
git add src/shamu/speech/sentence_splitter.py tests/test_sentence_splitter_clauses.py
git commit -m "feat(speech): add sub-sentence clause boundary detection for sub-400ms TTFA"
```

---

### Task 6: Voice Pipeline Integration & Full Regression Verification

**Files:**
- Modify: `src/shamu/speech/pipeline.py`
- Modify: `tests/test_speech_pipeline.py`

**Interfaces:**
- Consumes: `DynamicLexicon`, `FasterWhisperSTT`, `SentenceSplitter`, `PushToTalkCapture`.
- Produces: `VoicePipeline` initialized with dynamic context biasing and clause-streaming TTS.

- [ ] **Step 1: Write integration test in `tests/test_speech_pipeline.py`**
```python
@pytest.mark.asyncio
async def test_voice_pipeline_with_dynamic_lexicon(tmp_path):
    lexicon = DynamicLexicon(custom_lexicon_path=tmp_path / "lexicon.json")
    stt = MockSTT()
    tts = MockTTS()
    gateway = MockGateway()
    pipeline = VoicePipeline(stt=stt, tts=tts, gateway=gateway, lexicon=lexicon)
    
    # Run turn with mock capture
    chunks = [chunk async for chunk in pipeline.run_voice_turn(prompt="Test with S.H.A.M.U.")]
    assert len(chunks) > 0
    assert len(tts.spoken_sentences) > 0
```

- [ ] **Step 2: Run test to verify it fails**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" tests/test_speech_pipeline.py -k "test_voice_pipeline_with_dynamic_lexicon" -v`
Expected: FAIL (`TypeError: VoicePipeline.__init__() got unexpected keyword argument 'lexicon'`)

- [ ] **Step 3: Update `VoicePipeline` in `src/shamu/speech/pipeline.py`**
- Add `lexicon: Optional[DynamicLexicon] = None` to `VoicePipeline.__init__`.
- In `listen_and_transcribe()`, generate `prompt = self.lexicon.build_initial_prompt()` if lexicon present, and pass `initial_prompt=prompt` to `self.stt.transcribe(audio_data, initial_prompt=prompt)`.
- Use `SentenceSplitter(min_clause_words=4)` in `run_voice_turn()`.

- [ ] **Step 4: Run full test suite to verify 100% pass**
Run: `& "D:\PROJECTS\S.H.A.M.U\.venv\Scripts\pytest.exe" -v`
Expected: All tests pass (previous 42 + new tests).

- [ ] **Step 5: Commit**
```bash
git add src/shamu/speech/pipeline.py tests/test_speech_pipeline.py
git commit -m "feat(speech): integrate DynamicLexicon and clause streaming into VoicePipeline"
```

