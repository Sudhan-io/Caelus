"""Configuration and secrets management for CAELUS."""

import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import shutil
import sys
from typing import Literal, Optional, Union
from pydantic import BaseModel, Field, ValidationError, field_validator

logger = logging.getLogger(__name__)

SERVICE_NAME = "caelus_assistant"


def get_resource_path(relative_path: Union[str, Path]) -> Path:
    """Resolve resource path across frozen PyInstaller bundles and source tree.

    If running in a PyInstaller bundle, sys._MEIPASS is used as the base.
    Otherwise, the path is resolved relative to the repository root.
    """
    if hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / relative_path
    return Path(__file__).resolve().parent.parent.parent / relative_path


class SpeechConfig(BaseModel):
    """Configuration for local speech recognition, synthesis, and VAD."""
    stt_model_size: str = Field(default="base", description="Whisper model size/variant (e.g. base, small.en, large-v3-turbo)")
    stt_device: str = Field(default="cpu", description="Whisper compute device: cpu or cuda")
    stt_cpu_threads: int = Field(default=4, description="Number of CPU threads dedicated to STT decoding")
    stt_p_cores: list[int] = Field(default_factory=lambda: [0, 1, 2, 3], description="Intel physical P-Core affinity list")
    vad_model_path: Optional[str] = Field(default=None, description="Optional path to Silero VAD ONNX model")
    vad_trailing_silence_ms: int = Field(default=400, description="Milliseconds of trailing silence to finalize recording")
    pre_speech_buffer_ms: int = Field(default=200, description="Milliseconds of audio pre-buffering to prevent clipped starts")
    custom_lexicon_path: str = Field(default="data/lexicon.json", description="Path to custom vocabulary and domain terminology file")
    tts_engine: str = Field(default="kokoro", description="Primary TTS engine: kokoro, piper, or sapi5")
    tts_model_path: Optional[str] = Field(default=None, description="Path to Kokoro ONNX model file or Piper onnx file")
    tts_voices_path: Optional[str] = Field(default=None, description="Path to Kokoro voices.bin file or voices directory")
    tts_voice: str = Field(default="af_heart", description="Default voice identifier for Kokoro TTS (e.g. af_heart, am_adam)")
    tts_speed: float = Field(default=1.0, description="Speech playback speed multiplier")
    tts_sample_rate: int = Field(default=24000, description="Audio sample rate (24000 Hz for Kokoro, 22050 Hz for Piper)")
    tts_provider: str = Field(default="builtin", description="Active TTS provider: builtin, piper, or cosyvoice")
    piper_binary_path: str = Field(default="piper", description="Path or executable name for optional Piper CLI binary")
    piper_model_path: str = Field(default="", description="Path to optional Piper .onnx voice model file")
    cosyvoice_host: str = Field(default="127.0.0.1", description="Loopback host for optional local CosyVoice server")
    cosyvoice_port: int = Field(default=50000, description="TCP port for optional local CosyVoice server")
    input_device: Optional[int] = Field(default=None, description="Optional sounddevice input device index (None = system default)")
    output_device: Optional[int] = Field(default=None, description="Optional sounddevice output device index (None = system default)")
    companion_voices: dict[str, str] = Field(
        default_factory=lambda: {"satura": "af_heart", "thena": "af_bella", "luna": "af_nova", "orbita": "bf_emma"},
        description="Default voice identifier per companion",
    )
    wake_word_enabled: bool = Field(default=False, description="Opt-in wake-word detection gate before PTT/VAD turn")
    wake_words: list[str] = Field(default_factory=lambda: ["hey caelus", "caelus"], description="Wake phrases recognized when wake_word_enabled=True")

    @property
    def resolved_lexicon_path(self) -> Path:
        """Returns the canonical absolute lexicon path anchored to ~/.caelus if default."""
        p = Path(self.custom_lexicon_path)
        if not p.is_absolute():
            return Path.home() / ".caelus" / p
        return p

    @property
    def resolved_tts_model_path(self) -> Optional[Path]:
        """Resolves Kokoro ONNX model path from config or standard locations."""
        if self.tts_model_path:
            p = Path(self.tts_model_path)
            if p.is_absolute() and p.exists():
                return p
            candidate = Path.home() / ".caelus" / p
            if candidate.exists():
                return candidate
        candidates = [
            Path.home() / ".caelus" / "models" / "kokoro-v1.0.onnx",
            Path.home() / ".caelus" / "models" / "kokoro-v1.0.int8.onnx",
            Path.home() / ".caelus" / "models" / "kokoro.onnx",
            Path("models/kokoro-v1.0.onnx"),
            Path("models/kokoro.onnx"),
        ]
        for c in candidates:
            if c.exists():
                return c.resolve()
        return None

    @property
    def resolved_tts_voices_path(self) -> Optional[Path]:
        """Resolves Kokoro voices.bin path from config or standard locations."""
        if self.tts_voices_path:
            p = Path(self.tts_voices_path)
            if p.is_absolute() and p.exists():
                return p
            candidate = Path.home() / ".caelus" / p
            if candidate.exists():
                return candidate
        candidates = [
            Path.home() / ".caelus" / "models" / "voices-v1.0.bin",
            Path.home() / ".caelus" / "models" / "voices.bin",
            Path("models/voices-v1.0.bin"),
            Path("models/voices.bin"),
        ]
        for c in candidates:
            if c.exists():
                return c.resolve()
        return None


class MemoryConfig(BaseModel):
    """Configuration for persistent zero-daemon memory storage and hybrid retrieval."""
    db_path: str = Field(default="data/memory.db", description="Path to SQLite memory database")
    fts_enabled: bool = Field(default=True, description="Enable SQLite FTS5 full-text lexical indexing")
    bm25_k1: float = Field(default=1.2, description="BM25 term frequency saturation parameter")
    bm25_b: float = Field(default=0.75, description="BM25 document length normalization parameter")
    embedding_enabled: bool = Field(default=True, description="Enable local semantic embedding search")
    embedding_model: str = Field(default="BAAI/bge-small-en-v1.5", description="Local sentence transformer embedding model")
    hybrid_rrf_k: int = Field(default=60, description="Reciprocal Rank Fusion smoothing constant k")
    context_token_budget: int = Field(default=4000, description="Maximum token budget allocated for conversation history")
    max_retrieved_memories: int = Field(default=5, description="Maximum number of memory facts injected into prompt context")
    min_relevance_score: float = Field(default=0.30, description="Minimum hybrid score threshold for injection")

    @property
    def resolved_db_path(self) -> Path:
        """Returns the canonical absolute database path anchored to ~/.caelus if default."""
        p = Path(self.db_path)
        if not p.is_absolute():
            return Path.home() / ".caelus" / p
        return p



class InferenceConfig(BaseModel):
    """Configuration for local Ollama inference optimization parameters."""
    num_ctx: int = Field(default=4096, description="Context window size allocated in VRAM")
    temperature: float = Field(default=0.7, description="Generation sampling temperature")
    max_tokens: Optional[int] = Field(default=None, description="Optional max output tokens limit per turn")
    flash_attention: bool = Field(default=False, description="Enable Flash Attention in Ollama backend if supported")
    cache_type_k: str = Field(default="f16", description="KV cache key quantization type (e.g. f16, q8_0, q4_0)")
    cache_type_v: str = Field(default="f16", description="KV cache value quantization type (e.g. f16, q8_0, q4_0)")
    keep_alive: str = Field(default="15m", description="Model stay-in-VRAM duration after last inference (e.g. '15m', '-1' for never unload)")
    prompt_lookup_decoding: bool = Field(default=False, description="Enable speculative prompt lookup decoding if supported")


class LoggingConfig(BaseModel):
    """Configuration for centralized application disk logging (OBS-P1-01)."""
    log_dir: Optional[str] = Field(default=None, description="Directory for log files, defaults to ~/.caelus/logs")
    log_filename: str = Field(default="caelus.log", description="Primary log file name")
    max_bytes: int = Field(default=10 * 1024 * 1024, description="Maximum log file size in bytes before rotation (10 MB)")
    backup_count: int = Field(default=5, description="Number of rotated backup log files to retain")
    level: str = Field(default="INFO", description="Default root logging level")
    console_logging: bool = Field(default=True, description="Enable formatted stderr/stdout logging")

    @property
    def resolved_log_dir(self) -> Path:
        """Returns the canonical absolute directory for log files."""
        if self.log_dir:
            p = Path(self.log_dir)
            if p.is_absolute():
                return p
            return Path.home() / ".caelus" / p
        return Path.home() / ".caelus" / "logs"

    @property
    def resolved_log_path(self) -> Path:
        """Returns the canonical absolute path to the active log file."""
        return self.resolved_log_dir / self.log_filename


class ObsidianConfig(BaseModel):
    """Configuration for local-first Obsidian vault sync and Knowledge Graph."""
    enabled: bool = Field(default=False, description="Enable Obsidian vault synchronization and knowledge graph")
    vault_path: Optional[Path] = Field(default=None, description="Absolute path to the local Obsidian vault directory")
    caelus_folder: str = Field(default="_caelus", description="Dedicated subfolder inside vault for CAELUS-authored notes")
    exclude_folders: list[str] = Field(
        default_factory=lambda: [".obsidian", ".git", ".trash"],
        description="Vault subfolders excluded from indexing",
    )
    auto_export_memories: bool = Field(
        default=True,
        description="Export curated non-history memories as Markdown notes during autoDream idle cycles",
    )
    max_note_bytes: int = Field(default=512 * 1024, description="Maximum Markdown file size in bytes to index")
    sync_mode: Literal["auto_watch", "manual_only", "paused"] = Field(
        default="auto_watch",
        description="Obsidian synchronization policy: live watchdog, manual only, or paused",
    )
    debounce_ms: int = Field(default=500, ge=50, le=10000, description="Filesystem event debounce window in ms")

    @field_validator("vault_path", mode="before")
    @classmethod
    def _normalize_vault_path(cls, v: object) -> Optional[Path]:
        if v is None:
            return None
        if isinstance(v, str):
            s = v.strip()
            if not s or s == ".":
                return None
            return Path(s)
        if isinstance(v, Path):
            if str(v).strip() in {"", "."}:
                return None
            return v
        return None

    @property
    def resolved_vault_path(self) -> Optional[Path]:
        if self.vault_path is None:
            return None
        raw = str(self.vault_path).strip()
        if not raw or raw == ".":
            return None
        p = Path(raw).expanduser()
        if not p.is_absolute():
            return None
        return p.resolve()

    @property
    def safe_caelus_folder(self) -> str:
        raw = (self.caelus_folder or "_caelus").strip("/\\ ")
        name = raw.rstrip(".")
        if (
            not name
            or name.lower() in {".", "..", ".obsidian", ".git", ".trash"}
            or name.startswith(".")
            or "/" in name
            or "\\" in name
            or ":" in name
        ):
            return "_caelus"
        return name


class CompanionConfig(BaseModel):
    """Configuration for companion persona, voice assignment, and personality growth."""
    default_companion: str = Field(default="satura", description="Default companion identifier on startup")
    active_companion: str = Field(default="satura", description="Currently selected companion identifier")
    default_role: str = Field(default="companion", description="Default functional specialist role on startup")
    active_role: str = Field(default="companion", description="Currently selected functional specialist role")
    role_models: dict[str, str] = Field(
        default_factory=dict,
        description="Optional per-specialist-role local/cloud model overrides (e.g. {'architect': 'qwen2.5-coder:7b'})",
    )
    personality_growth_enabled: bool = Field(
        default=True,
        description="Allow user interactions to feed and evolve companion personality traits",
    )


def _default_workspace_root() -> Path:
    """Uses ~/Documents when running packaged desktop binary so CWD never traps files in Program Files."""
    if getattr(sys, "frozen", False):
        docs = Path.home() / "Documents"
        return docs if docs.exists() else Path.home()
    return Path.cwd()


class McpServerConfig(BaseModel):
    """Configuration for a sandboxed stdio MCP server."""

    name: str = Field(..., description="Unique server identifier used in mcp.<server>.<tool>")
    command: str = Field(..., description="Executable command to spawn inside Profile A sandbox")
    args: list[str] = Field(default_factory=list, description="Command arguments")
    env: dict[str, str] = Field(default_factory=dict, description="Explicit non-secret environment variables")
    enabled: bool = Field(default=True, description="Whether server auto-connects on startup")
    allowed_tools: Optional[list[str]] = Field(default=None, description="Optional allowlist of server tool names")
    default_tier: int = Field(default=2, ge=2, le=4, description="Minimum permission tier (Tier 2/3 default)")


class ProactiveConfig(BaseModel):
    """Configuration for the proactive intelligence engine."""

    enabled: bool = Field(default=True, description="Enable proactive rule evaluation loop")
    tick_interval_s: float = Field(default=30.0, ge=1.0, le=3600.0, description="Background tick interval in seconds")
    max_ram_percent: float = Field(default=85.0, ge=50.0, le=98.0, description="Yield proactive work above this RAM percentage")


DEFAULT_EXCLUDED_APPS: list[str] = [
    "1password.exe",
    "bitwarden.exe",
    "keepass.exe",
    "keepassxc.exe",
    "dashlane.exe",
    "lastpass.exe",
    "enpass.exe",
    "protonpass.exe",
]


class DesktopControlConfig(BaseModel):
    """Configuration for desktop automation mode and privacy exclusions."""

    mode: Literal["drive", "guide", "dry_run"] = Field(
        default="drive",
        description="Desktop control mode: drive (execute input), guide (highlight target on overlay without clicking), dry_run (preview only)",
    )
    excluded_apps: list[str] = Field(
        default_factory=lambda: list(DEFAULT_EXCLUDED_APPS),
        description="Process names excluded from screen capture and UIA inspection/input",
    )
    instant_commands_enabled: bool = Field(
        default=True,
        description="Allow fast deterministic routing for simple desktop navigation commands",
    )
    double_esc_abort: bool = Field(
        default=True,
        description="Allow rapid double-Esc press to trigger emergency UIA abort",
    )


class MessagingBridgeConfig(BaseModel):
    """Optional fail-closed messaging gateway settings (Telegram)."""

    telegram_enabled: bool = Field(default=False, description="Enable Telegram bot long-polling bridge (disabled by default)")
    allowed_chat_ids: list[int] = Field(
        default_factory=list,
        description="Explicit integer allowlist of authorized Telegram chat/user IDs (empty = fail closed)",
    )


class CaelusConfig(BaseModel):
    """Global CAELUS assistant settings."""
    local_model: str = Field(default="llama3.2:3b", description="Primary local Ollama model")
    vision_model: Optional[str] = Field(default=None, description="Optional dedicated local Ollama vision model")
    fallback_model: str = Field(default="google/gemini-2.5-flash", description="Cloud fallback model for active provider")
    cloud_provider: str = Field(default="openrouter", description="Active cloud provider: openrouter, gemini, nvidia, or freellmapi")
    cloud_models: dict[str, str] = Field(
        default_factory=lambda: {
            "openrouter": "google/gemini-2.5-flash",
            "gemini": "gemini-2.5-flash",
            "nvidia": "meta/llama-3.1-70b-instruct",
            "freellmapi": "auto",
        },
        description="Per-provider default model identifiers",
    )
    freellmapi_base_url: str = Field(default="http://localhost:3001/v1", description="OpenAI-compatible base URL for FreeLLMAPI")
    gateway_policy: str = Field(default="local_only", description="Persisted routing policy (local_only, auto_fallback, cloud_only)")
    ollama_url: str = Field(default="http://localhost:11434", description="Base URL for local Ollama instance")
    timeout_seconds: int = Field(default=120, description="HTTP request timeout in seconds")
    vision_timeout_seconds: int = Field(default=90, description="HTTP request timeout for vision/VLM turns")
    allow_cloud_vision: bool = Field(default=False, description="Explicit consent to upload screenshots to cloud VLM")
    allow_cloud_vault: bool = Field(default=False, description="Explicit consent to include private Obsidian vault context in cloud LLM requests")
    user_name: str = Field(default="", description="Preferred display name set during first-run onboarding")
    onboarding_completed: bool = Field(default=False, description="Whether first-run setup wizard has been completed")
    terms_version: Optional[str] = Field(default=None, description="Version string of accepted Terms & Privacy notice")
    terms_accepted_at: Optional[str] = Field(default=None, description="UTC ISO timestamp of Terms acceptance")
    enable_tools_in_chat: bool = Field(default=True, description="Allow authorized tool calling inside chat turns")
    http_fetch_allowed_domains: Optional[list[str]] = Field(
        default=None,
        description="Optional domain allowlist for http_fetch (None=unrestricted public hosts, []=deny all)",
    )
    http_fetch_require_per_host_approval: bool = Field(
        default=True,
        description="Scope http_fetch allow_session grants per normalized target host and block cross-host redirects",
    )
    workspace_root: Path = Field(default_factory=_default_workspace_root, description="Default root directory for workspace file tasks")
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".caelus", description="User data directory")
    speech: SpeechConfig = Field(default_factory=SpeechConfig, description="Speech subsystem configuration")
    memory: MemoryConfig = Field(default_factory=MemoryConfig, description="Persistent hybrid memory configuration")
    inference: InferenceConfig = Field(default_factory=InferenceConfig, description="Local inference optimization configuration")
    logging: LoggingConfig = Field(default_factory=LoggingConfig, description="Centralized disk logging configuration")
    obsidian: ObsidianConfig = Field(default_factory=ObsidianConfig, description="Obsidian vault and knowledge graph configuration")
    companion: CompanionConfig = Field(default_factory=CompanionConfig, description="Companion persona and voice configuration")
    mcp_servers: list["McpServerConfig"] = Field(default_factory=list, description="Configured stdio MCP servers")
    proactive: "ProactiveConfig" = Field(default_factory=lambda: ProactiveConfig(), description="Proactive intelligence configuration")
    messaging: MessagingBridgeConfig = Field(default_factory=MessagingBridgeConfig, description="Optional messaging bridge settings")
    desktop_control: DesktopControlConfig = Field(
        default_factory=DesktopControlConfig,
        description="Desktop automation mode and privacy exclusion settings",
    )

    @classmethod
    def load_from_file(cls, path: Optional[Path] = None) -> "CaelusConfig":
        """Loads configuration from JSON file with corrupted fallback recovery."""
        target_path = Path(path) if path is not None else (Path.home() / ".caelus" / "config.json")
        if target_path.exists():
            try:
                with open(target_path, "r", encoding="utf-8-sig") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError(
                        f"Expected a JSON object in configuration file, got {type(data).__name__}"
                    )
                return cls(**data)
            except PermissionError as e:
                logger.warning(
                    "Permission denied reading configuration from %s (%s); falling back to defaults without creating .corrupted backup.",
                    target_path,
                    e,
                )
                return cls()
            except (json.JSONDecodeError, ValidationError, ValueError, TypeError, OSError) as e:
                logger.warning(
                    "Failed to load configuration from %s: %s. Creating .corrupted backup and falling back to default.",
                    target_path,
                    e,
                )
                try:
                    corrupted_path = target_path.with_name(f"{target_path.name}.corrupted")
                    shutil.copy2(target_path, corrupted_path)
                except Exception as backup_err:
                    logger.error("Failed to create corrupted config backup: %s", backup_err)
                return cls()
        return cls()

    def save_to_file(self, path: Path) -> None:
        """Saves configuration to JSON file atomically."""
        import uuid
        dest_path = Path(path)
        dest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = dest_path.parent / f".config.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                f.write(self.model_dump_json(indent=2))
            os.replace(tmp_path, dest_path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise


_ACTIVE_CONFIG: Optional[CaelusConfig] = None


def get_config() -> CaelusConfig:
    """Returns the singleton configuration instance, initializing if needed."""
    global _ACTIVE_CONFIG
    if _ACTIVE_CONFIG is None:
        default_path = Path.home() / ".caelus" / "config.json"
        _ACTIVE_CONFIG = CaelusConfig.load_from_file(default_path)
    return _ACTIVE_CONFIG


def setup_logging(
    config: Optional[LoggingConfig] = None,
    log_dir: Optional[Union[str, Path]] = None,
    level: Optional[str] = None,
    filter_instance: Optional[logging.Filter] = None,
) -> logging.Logger:
    """Sets up centralized rotating disk logging writing to ~/.caelus/logs/caelus.log (OBS-P1-01).

    Configures:
    - RotatingFileHandler (max 10MB per file, 5 rotated backups).
    - Standardized ISO timestamp formatting: '%(asctime)s [%(levelname)s] [%(name)s] %(message)s'.
    - Console StreamHandler.
    - Attached to Python root logger for universal subsystem coverage.
    """
    cfg = config or (get_config().logging if hasattr(get_config(), "logging") else LoggingConfig())
    target_dir = Path(log_dir) if log_dir else cfg.resolved_log_dir
    target_dir.mkdir(parents=True, exist_ok=True)
    log_file = (target_dir / cfg.log_filename).resolve()

    if filter_instance is None:
        from caelus.security.log_scrubber import LogSecretScrubber

        filter_instance = LogSecretScrubber()

    root_logger = logging.getLogger()
    resolved_level = getattr(logging, (level or cfg.level).upper(), logging.INFO)
    root_logger.setLevel(resolved_level)

    formatter = logging.Formatter("%(asctime)s [%(levelname)s] [%(name)s] %(message)s")

    # Check if a RotatingFileHandler targeting this log file is already attached
    existing_file_handlers = [
        h for h in root_logger.handlers
        if isinstance(h, RotatingFileHandler) and Path(getattr(h, "baseFilename", "")).resolve() == log_file
    ]

    if not existing_file_handlers:
        file_handler = RotatingFileHandler(
            str(log_file),
            maxBytes=cfg.max_bytes,
            backupCount=cfg.backup_count,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        file_handler.setLevel(resolved_level)
        if filter_instance:
            file_handler.addFilter(filter_instance)
        root_logger.addHandler(file_handler)

    if cfg.console_logging and os.environ.get("CAELUS_DAEMON_QUIET_STDERR") != "1":
        has_stream = any(
            isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler)
            for h in root_logger.handlers
        )
        if not has_stream:
            stream_handler = logging.StreamHandler(sys.stderr)
            stream_handler.setFormatter(formatter)
            stream_handler.setLevel(resolved_level)
            if filter_instance:
                stream_handler.addFilter(filter_instance)
            root_logger.addHandler(stream_handler)

    return root_logger


# =====================================================================
# Windows DPAPI Keyring Secret Store
# =====================================================================

def _get_keyring():
    import keyring

    return keyring.get_keyring()


def set_api_key(service: str, key: str) -> None:
    """Stores a secret securely in Windows Credential Manager via keyring."""
    clean_key = (key or "").strip()
    if not clean_key:
        raise ValueError("API key cannot be empty")
    kr = _get_keyring()
    kr.set_password(SERVICE_NAME, service, clean_key)


def get_api_key(service: str) -> Optional[str]:
    """Retrieves a secret from environment variables or Windows Credential Manager via keyring."""
    svc = (service or "").strip().lower()
    # 1. Check process environment variables (e.g. OPENROUTER_API_KEY, CAELUS_OPENROUTER_API_KEY)
    env_candidates = [
        f"{svc.upper()}_API_KEY",
        f"CAELUS_{svc.upper()}_API_KEY",
    ]
    if svc == "gemini":
        env_candidates.append("GOOGLE_API_KEY")
    for env_var in env_candidates:
        val = os.environ.get(env_var)
        if val and val.strip():
            return val.strip()

    # 2. Check Windows Credential Manager via keyring
    try:
        kr = _get_keyring()
        val = kr.get_password(SERVICE_NAME, service)
        if isinstance(val, str):
            return val.strip() or None
        return None
    except Exception as exc:
        logger.warning("Failed reading API key for service '%s' from keyring: %s", svc or service, exc)
        return None


def delete_api_key(service: str) -> None:
    """Removes a secret from Windows Credential Manager."""
    try:
        kr = _get_keyring()
        kr.delete_password(SERVICE_NAME, service)
    except Exception as exc:
        logger.warning("Failed deleting API key for service '%s' from keyring: %s", service, exc)

