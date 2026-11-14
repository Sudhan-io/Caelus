# S.H.A.M.U. — Voice, Multimodal & Desktop Experience Assessment

**Document:** `docs/research/11_PRODUCT_COMPLETENESS_ASSESSMENT/06_VOICE_MULTIMODAL_AND_DESKTOP_ASSESSMENT.md`  
**Author:** Chief Engineering Coordinator (Specialist Agents E5 & E6 Audit Reports)  
**Baseline Commit:** `b33ddb0`  
**Date:** November 14, 2026  
**Status:** Canonical & Evidence-Backed  

---

## 1. Voice & Multimodal Interaction Assessment

### 1.1 Speech Pipeline Usability
- **Audio Capture (`PushToTalkCapture`)**: **IMPLEMENTED**. Persistent 16kHz PortAudio input stream with a 200ms thread-safe pre-speech ring buffer and deterministic `atexit` closing.
- **Voice Activity Detection (`VoiceActivityDetector`)**: **IMPLEMENTED**. Silero VAD ONNX recurrent state tracking. Successfully terminates recording upon trailing silence detection (`VADState.FINISHED`) in ~200-300ms of speech cessation, eliminating hangs.
- **Speech-to-Text (`SpeechToTextEngine`)**: **IMPLEMENTED**. Faster-Whisper local decoding on CPU threads with Intel P-core affinity.
- **Text-to-Speech (`TextToSpeechEngine`)**: **IMPLEMENTED**. Clause-streamed Piper ONNX and PowerShell SAPI bound to Win32 Job Objects with 1GB RAM ceilings and `-ExecutionPolicy Restricted`.
- **Conversational Latency Profile**: Turnaround latency is **2.0s – 4.5s** (half-duplex push-to-talk). Real-time human turn-taking (<600ms) is not achieved due to the non-streaming batch Whisper decoding floor.
- **Interruption & Barge-In**: Process-level cancellation (`VoicePipeline.interrupt()`) terminates active speech processes and flushes audio buffers cleanly. However, **acoustic barge-in is absent** (no Acoustic Echo Cancellation [AEC], no full-duplex listening during playback).

### 1.2 Critical Speech Deficiencies
1. **The Silent GUI Speech Disconnect**: In the desktop GUI (`app.py`), speech is strictly one-way. Push-to-talk transcribes user voice, but assistant replies are **never spoken aloud via TTS**.
2. **The CLI Voice Security Bypass**: In `cli.py`, the `/voice` command completely bypasses `AgentOrchestrator` and calls `gateway.stream_chat()` directly, disabling all tool execution, memory retrieval, and firewall protection during voice turns.
3. **Dynamic Lexicon Disconnected**: `DynamicLexicon` generates domain priming prompts, but `pipeline.lexicon` is initialized as `None` in both GUI and CLI.
4. **Multimodal Perception Missing**: 0% implemented. Message payloads are strictly string-only. No screen capture, window grab, OCR, or image understanding tools exist.

---

## 2. Desktop Experience & User Interaction Assessment

### 2.1 Desktop GUI (`src/shamu/ui/window.py`, `app.py`)
- **Conversation View**: Dark-mode PySide6 chat cards distinguishing user (`#0077b6`) and assistant (`#24242d`). Features smart auto-scrolling that pauses on manual scroll and debounced markdown rendering (`debounce_ms=50`).
- **Floating Controls**: Always-on-top pin button (`📌`) and status pill.
- **Global Hotkey & System Tray**: Win32 `RegisterHotKey` listens globally for `Ctrl+Shift+Space`. System tray icon (`ShamuTrayIcon`) toggles window visibility.
- **Approval Modal (`ApprovalModal`)**: Secure Tier 2/3 confirmation dialog featuring strict HTML escaping (`html.escape(quote=True)`), double-confirmation checkboxes for high-impact actions, and 30-second fail-closed countdowns.

### 2.2 Desktop GUI Missing Chrome
- **Input Field Defect**: Uses a single-line `QLineEdit`. Pressing Enter immediately sends. Users cannot type multi-line prompts or paste indented code blocks (needs a multi-line `QPlainTextEdit`).
- **Misleading Hotkey Hint**: The input field placeholder displays `"Type a message or press Win+Space..."`, which conflicts with Windows language switching. The actual hotkey is `Ctrl+Shift+Space`.
- **Settings Panel Missing**: 100% missing. Zero settings dialogs or drawers. Users cannot configure Ollama URLs, API keys, speech engines, audio devices, or hotkeys from the UI.
- **Model Switcher Missing**: Model is locked to boot configuration. Users cannot switch models from the GUI.
- **Memory Browser Missing**: Users cannot inspect, search, or delete stored memories.
- **Session List Missing**: Users cannot browse or switch conversation threads.

### 2.3 Terminal CLI REPL (`src/shamu/cli.py`)
- Features a Rich interactive REPL with welcome banners, slash commands (`/model`, `/policy`, `/key`, `/voice`, `/listen`, `/clear`), and headless one-shot prompt execution (`--prompt`).
- Uses `sys.stdin.readline` without persistent disk history across restarts.
