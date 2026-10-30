import json
import pytest
from pathlib import Path
from shamu.config import ShamuConfig, get_config, set_api_key, get_api_key

def test_default_config():
    cfg = ShamuConfig()
    assert cfg.local_model == "qwen2.5:7b-instruct-q4_K_M"
    assert cfg.fallback_model == "google/gemini-2.5-flash"
    assert cfg.ollama_url == "http://localhost:11434"
    assert cfg.timeout_seconds == 30
    assert cfg.workspace_root.exists()

def test_save_and_load_config(tmp_path: Path):
    cfg_file = tmp_path / "config.json"
    custom_cfg = ShamuConfig(
        local_model="llama3.2:3b",
        fallback_model="anthropic/claude-3.5-sonnet",
        timeout_seconds=45,
    )
    custom_cfg.save_to_file(cfg_file)

    loaded = ShamuConfig.load_from_file(cfg_file)
    assert loaded.local_model == "llama3.2:3b"
    assert loaded.fallback_model == "anthropic/claude-3.5-sonnet"
    assert loaded.timeout_seconds == 45

def test_keyring_secret_management(monkeypatch):
    mock_store = {}
    import keyring.backend

    class MockKeyring(keyring.backend.KeyringBackend):
        priority = 1
        def get_password(self, service, username):
            return mock_store.get((service, username))
        def set_password(self, service, username, password):
            mock_store[(service, username)] = password
        def delete_password(self, service, username):
            mock_store.pop((service, username), None)

    monkeypatch.setattr("keyring.get_keyring", lambda: MockKeyring())

    set_api_key("openrouter", "sk-test-key-12345")
    retrieved = get_api_key("openrouter")
    assert retrieved == "sk-test-key-12345"


def test_speech_config_defaults():
    cfg = ShamuConfig()
    assert hasattr(cfg, "speech")
    assert cfg.speech.stt_model_size == "large-v3-turbo"
    assert cfg.speech.stt_cpu_threads == 4
    assert cfg.speech.stt_p_cores == [0, 1, 2, 3]
    assert cfg.speech.pre_speech_buffer_ms == 200
    assert cfg.speech.custom_lexicon_path == "data/lexicon.json"

