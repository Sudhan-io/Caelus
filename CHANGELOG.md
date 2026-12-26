# Changelog

All notable changes to CAELUS are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-26

### Packaging & Installer
- Aligned Tauri bundle targets to NSIS only with always-on pre-bundle sidecar verification (#18).
- Injected `caelus-daemon` sidecar directory into Tauri `bundle.resources` at release build time (#1).
- Staged standalone `--onefile` `caelus.exe` CLI into `$INSTDIR` and pruned the unused legacy GUI target from `caelus.spec` (#2).
- Added unit-tested `caelus-daemon/caelus-daemon.exe` discovery without requiring a dev virtual environment.

### Voice & Vision
- Exposed Whisper model size, compute device (with CUDA availability detection and automatic CPU fallback), and local cache status in Voice Settings (#22).
- Aligned `get_voice_settings` fallback default for `stt_model_size` to `"base"` to match `SpeechConfig` and `WHISPER_MODEL_SIZES`.
- Added screen-capture context-window token hints and actionable `num_ctx` overflow guidance (#25).
- Preserved `ContextWindowExceededError` on local vision overflow when cloud vision fallback is disabled (and inspected `__cause__` in the orchestrator) so users receive actionable context guidance instead of a generic error.

### Agent & Desktop UX
- Surfaced persisted small-model recovery notices when hitting tool-call repair fallback or max tool-turn limits (#24).
- Preserved collected recovery `notices` on `TurnCompleted` when a subsequent subturn hits a provider stream error.
- Improved onboarding, accessibility labels, and keyboard/tab navigation across desktop controls (#26).

### CI & Stability
- Added GitHub Actions CI workflow covering `python-tests`, `desktop-frontend`, and `desktop-rust` (#26).
- Hardened `AuditLedger` WAL initialization, fake Win32 handle test teardown, and PowerShell cold-start timeouts on Windows (#28).

## [1.0.0]

### Added
- Initial CAELUS Windows 11 desktop assistant release with Tauri v2 host, local Ollama gateway with optional cloud failover, Named Pipe IPC, SQLite/hybrid memory, execution firewall and audit ledger, speech pipeline, and companion/dashboard UI.
