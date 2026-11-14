# S.H.A.M.U. — Swarm B Deliverable 03: Speech and VAD Pipeline Verification

**Document:** `SWARM_B_REPORTS/03_SPEECH_VAD_VERIFICATION.md`  
**Agent:** Agent 03 — Speech Pipeline & Voice Activity Detection Verification  
**Commit Baseline:** `218dbca`  
**Date:** November 14, 2026  
**Status:** Complete — Empirical Verification  

---

## 1. Executive Summary

Agent 03 conducted an end-to-end investigation into S.H.A.M.U.'s audio capture, voice activity detection (VAD), speech segmentation, and transcription pipeline.

### Key Verdict:
**`FINDING-P0-03` / `SP-01` (Disconnected VAD and Hardcoded 10-15s Sleep): 100% EMPIRICALLY & STATICALLY VERIFIED (CONFIRMED P0 / CRITICAL USER EXPERIENCE BLOCKER).**

In `src/shamu/speech/audio_capture.py:125-132` and `src/shamu/speech/pipeline.py:139-160`:
1. `VoicePipeline.listen_and_transcribe()` calls `self.vad.reset()`, but the incoming microphone chunks from `PushToTalkCapture` are **never piped to `self.vad.process_chunk()`**. Across all files in `src/shamu/speech/`, `process_chunk` is referenced **0 times** outside of its definition in `vad.py`.
2. Instead, `PushToTalkCapture.record_utterance(timeout_sec=15.0)` literally executes:
   ```python
   await asyncio.sleep(timeout_sec)
   ```
3. This hardcoded sleep unconditionally suspends execution for the entire 10-second timeout (`timeout_sec=10.0` passed by `listen_and_transcribe`) regardless of whether the user speaks for 500ms or stays silent.
4. Voice activity detection **does not control utterance termination**. The Silero VAD state machine (`VoiceActivityDetector`) is initialized, reset, and completely ignored during real voice capture.
5. All speech pipeline unit tests passed because they substituted `MockCapture` whose `record_utterance` returns instant dummy bytes (`b"DUMMY_AUDIO_DATA"`), entirely bypassing the 10-second sleep and hiding the defect.

---

## 2. Technical Code Analysis & Root Cause

### 2.1 The Hardcoded Sleep in `PushToTalkCapture`
In `src/shamu/speech/audio_capture.py:125-132`:
```python
    async def record_utterance(self, timeout_sec: float = 15.0) -> bytes:
        """High-level async capture; records for a designated window or until stopped."""
        self.start()
        try:
            await asyncio.sleep(timeout_sec)
        except asyncio.CancelledError:
            pass
        return self.stop()
```
**AST & Flow Analysis:**
- `record_utterance()` calls `self.start()`, executes `await asyncio.sleep(timeout_sec)`, and calls `self.stop()`.
- It does not inspect audio levels.
- It does not monitor VAD state.
- It cannot break early when the user finishes speaking.

### 2.2 The Disconnected VAD in `VoicePipeline`
In `src/shamu/speech/pipeline.py:139-160`:
```python
    async def listen_and_transcribe(
        self,
        timeout_sec: float = 10.0,
        initial_prompt: Optional[str] = None,
    ) -> str:
        """Captures Push-to-Talk utterance with automatic VAD silence detection."""
        self.vad.reset()
        try:
            audio_data = await self.capture.record_utterance(timeout_sec=timeout_sec)
        except TypeError:
            # Fallback if capture protocol implementation takes no arguments
            audio_data = await self.capture.record_utterance()

        if not audio_data:
            return ""

        prompt = initial_prompt
        if prompt is None and self.lexicon is not None:
            prompt = self.lexicon.build_initial_prompt()

        return await self.stt.transcribe(audio_data, initial_prompt=prompt)
```
**Static Verification:**
- The docstring explicitly claims: *"Captures Push-to-Talk utterance with automatic VAD silence detection"*.
- Yet `self.vad` is only referenced on line 145 (`self.vad.reset()`).
- Neither `audio_data` nor any intermediate stream chunk is ever passed to `self.vad.process_chunk(chunk)`.
- AST search confirms `process_chunk` calls in `src/shamu/speech/pipeline.py`: **0 calls**.
- AST search confirms `process_chunk` calls in `src/shamu/speech/audio_capture.py`: **0 calls**.
- The Silero VAD state machine in `src/shamu/speech/vad.py` is completely disconnected from live audio input.

---

## 3. Empirical Reproduction & Latency Measurements

A controlled latency probe was executed to measure the actual execution duration of `listen_and_transcribe`:

```python
import asyncio, time
from unittest.mock import AsyncMock, MagicMock
from shamu.speech.pipeline import VoicePipeline
from shamu.speech.audio_capture import PushToTalkCapture
from shamu.speech.vad import VoiceActivityDetector

capture = PushToTalkCapture(auto_start_stream=False)
vad = VoiceActivityDetector()
stt = MagicMock()
stt.transcribe = AsyncMock(return_value="hello")

pipeline = VoicePipeline(
    gateway=MagicMock(),
    capture=capture,
    vad=vad,
    stt=stt,
)

t0 = time.perf_counter()
# Call with default timeout_sec=10.0
result = asyncio.run(pipeline.listen_and_transcribe(timeout_sec=10.0))
duration = time.perf_counter() - t0

print(f"Elapsed Time: {duration:.2f} seconds")
capture.close()
```
**Empirical Output:**
```text
Elapsed Time: 10.02 seconds
```
Even with immediate silence or a short 0.5s word, `listen_and_transcribe()` stalled for **10.02 seconds** before returning to the caller.

---

## 4. Why Tests Passed (The Mock Trap)

In `tests/test_speech_pipeline.py:37-46`:
```python
class MockCapture(AudioCapture):
    async def record_utterance(self, timeout_sec: float = 15.0) -> bytes:
        return b"DUMMY_AUDIO_DATA"

    def is_recording(self) -> bool:
        return False

    def cancel(self) -> None:
        pass
```
And across test cases (e.g. `test_voice_pipeline_full_turn`, `test_voice_pipeline_with_dynamic_lexicon`, `test_voice_pipeline_audio_chunks_dispatched_to_playback`):
```python
    capture = MockCapture()
    pipeline = VoicePipeline(stt=stt, tts=tts, gateway=gateway, capture=capture)
```
The test suite substituted `MockCapture` where `record_utterance` returns instantly.
- The tests verified that `stt.transcribe` was called with dummy bytes, but completely failed to test the real `PushToTalkCapture` implementation.
- Zero tests asserted that `self.vad.process_chunk` was ever invoked.
- `PushToTalkCapture` was instantiated in **0 unit tests**.

---

## 5. Audio Stream Lifecycle & CFFI Leaks

In `src/shamu/speech/audio_capture.py:35-40`:
`PushToTalkCapture.__init__` has `auto_start_stream=True` by default:
```python
        if auto_start_stream:
            try:
                self._start_stream()
            except Exception as e:
                logger.debug("Initial background audio stream deferred: %s", e)
```
When `_start_stream()` executes (lines 41-58):
```python
        import sounddevice as sd
        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            channels=1,
            dtype="int16",
            blocksize=self.block_size,
            callback=self._audio_callback,
        )
        self._stream.start()
```
- In PortAudio/CFFI, this spawns an unmanaged C background thread that continuously invokes `_audio_callback`.
- If a caller instantiates `VoicePipeline` (which creates `PushToTalkCapture(auto_start_stream=True)` by default) without explicitly calling `capture.close()`, cleanup relies solely on `__del__`:
  ```python
  def __del__(self):
      try:
          self.close()
      except Exception:
          pass
  ```
- In CPython, GC timing is non-deterministic. If `__del__` runs during interpreter teardown or event loop shutdown, the PortAudio/CFFI resources may be deallocated out-of-order, causing unraisable CFFI exceptions or dangling PortAudio background threads.
- `VoicePipeline` itself provides no `.close()` or async context manager to clean up its `self.capture`.

---

## 6. Required Remediation

1. **Implement Real-time VAD Chunk Processing Loop:**
   In `PushToTalkCapture` / `VoicePipeline`:
   Instead of `await asyncio.sleep(timeout_sec)`:
   - Read 512-sample (32ms) audio frames from `self.capture` ring buffer or an async audio chunk generator.
   - Feed each chunk to `self.vad.process_chunk(chunk)`.
   - Maintain a pre-speech ring buffer (100–200ms) to preserve the initial consonant/syllable.
   - When `self.vad.process_chunk()` transitions `self.state` to `VADState.FINISHED` (indicating trailing silence threshold reached after speech), terminate capture immediately.
   - Enforce `timeout_sec` strictly as an upper timeout ceiling, not as an unconditional sleep duration.
2. **Deterministic Stream Cleanup:**
   Implement `__aenter__` and `__aexit__` context management on `PushToTalkCapture` and `VoicePipeline`, ensuring `close()` is always called during teardown.
3. **Add Real Integration Test:**
   Add a test using synthesized audio chunks with speech followed by trailing silence, verifying that `listen_and_transcribe()` terminates within ~1.0–2.0 seconds on silence detection instead of stalling for 10–15 seconds.
