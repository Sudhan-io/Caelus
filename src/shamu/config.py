"""Configuration and secrets management for SHAMU."""

import json
from pathlib import Path
from typing import Optional
from pydantic import BaseModel, Field
import keyring

SERVICE_NAME = "shamu_assistant"


class SpeechConfig(BaseModel):
    """Configuration for local speech recognition, synthesis, and VAD."""
    stt_model_size: str = Field(default="large-v3-turbo", description="Whisper model size/variant")
    stt_cpu_threads: int = Field(default=4, description="Number of CPU threads dedicated to STT decoding")
    stt_p_cores: list[int] = Field(default_factory=lambda: [0, 1, 2, 3], description="Intel physical P-Core affinity list")
    vad_trailing_silence_ms: int = Field(default=400, description="Milliseconds of trailing silence to finalize recording")
    pre_speech_buffer_ms: int = Field(default=200, description="Milliseconds of audio pre-buffering to prevent clipped starts")
    custom_lexicon_path: str = Field(default="data/lexicon.json", description="Path to custom vocabulary and domain terminology file")


class ShamuConfig(BaseModel):
    """Global SHAMU assistant settings."""
    local_model: str = Field(default="qwen2.5:7b-instruct-q4_K_M", description="Primary local Ollama model")
    fallback_model: str = Field(default="google/gemini-2.5-flash", description="Cloud OpenRouter fallback model")
    ollama_url: str = Field(default="http://localhost:11434", description="Base URL for local Ollama instance")
    timeout_seconds: int = Field(default=30, description="HTTP request timeout in seconds")
    workspace_root: Path = Field(default_factory=Path.cwd, description="Default root directory for workspace file tasks")
    data_dir: Path = Field(default_factory=lambda: Path.home() / ".shamu", description="User data directory")
    speech: SpeechConfig = Field(default_factory=SpeechConfig, description="Speech subsystem configuration")

    @classmethod
    def load_from_file(cls, path: Path) -> "ShamuConfig":
        """Loads configuration from JSON file."""
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return cls(**data)
        return cls()

    def save_to_file(self, path: Path) -> None:
        """Saves configuration to JSON file."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.model_dump_json(indent=2))


_ACTIVE_CONFIG: Optional[ShamuConfig] = None


def get_config() -> ShamuConfig:
    """Returns the singleton configuration instance, initializing if needed."""
    global _ACTIVE_CONFIG
    if _ACTIVE_CONFIG is None:
        default_path = Path.home() / ".shamu" / "config.json"
        _ACTIVE_CONFIG = ShamuConfig.load_from_file(default_path)
    return _ACTIVE_CONFIG


# =====================================================================
# Windows DPAPI Keyring Secret Store
# =====================================================================

def set_api_key(service: str, key: str) -> None:
    """Stores a secret securely in Windows Credential Manager via keyring."""
    kr = keyring.get_keyring()
    kr.set_password(SERVICE_NAME, service, key)


def get_api_key(service: str) -> Optional[str]:
    """Retrieves a secret from Windows Credential Manager via keyring."""
    try:
        kr = keyring.get_keyring()
        return kr.get_password(SERVICE_NAME, service)
    except Exception:
        return None


def delete_api_key(service: str) -> None:
    """Removes a secret from Windows Credential Manager."""
    try:
        kr = keyring.get_keyring()
        kr.delete_password(SERVICE_NAME, service)
    except Exception:
        pass

