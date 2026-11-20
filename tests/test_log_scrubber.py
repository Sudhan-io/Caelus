"""Tests validating centralized log scrubbing, credential redaction, and voice/text firewall permission parity (WP-2.2.7 / SEC-P1-01)."""

import asyncio
import logging
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest

from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.audit_ledger import AuditLedger
from caelus.security.firewall import ExecutionFirewall
from caelus.security.tool_registry import PermissionTier
from caelus.security.log_scrubber import (
    LogSecretScrubber,
    attach_scrubber_to_logger,
    configure_centralized_logging,
    scrub_secrets_from_string,
    scrub_secrets_recursive,
)
from caelus.speech.pipeline import VoicePipeline
from caelus.agent.orchestrator import AgentOrchestrator, ToolExecuted
from caelus.types import ChatChunk, ChatMessage, Role, ToolCall


# ==============================================================================
# 1. Log Secret Scrubber Unit Tests
# ==============================================================================

def test_scrub_secrets_api_keys():
    """Verify OpenAI, OpenRouter, and Anthropic API keys are redacted."""
    raw = "Connecting with API key sk-proj-1234567890abcdef1234567890 to gateway."
    scrubbed = scrub_secrets_from_string(raw)
    assert "sk-proj-1234567890abcdef1234567890" not in scrubbed
    assert "[REDACTED_API_KEY]" in scrubbed


def test_scrub_secrets_bearer_and_github_tokens():
    """Verify HTTP Bearer tokens and GitHub personal access tokens are redacted."""
    raw = "Header Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.xyz and token ghp_123456789012345678901234567890123456."
    scrubbed = scrub_secrets_from_string(raw)
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in scrubbed
    assert "ghp_123456789012345678901234567890123456" not in scrubbed
    assert "[REDACTED_BEARER_TOKEN]" in scrubbed
    assert "[REDACTED_GH_TOKEN]" in scrubbed


def test_scrub_secrets_private_keys():
    """Verify PEM private key blocks are completely redacted."""
    raw = (
        "Loading key:\n"
        "-----BEGIN RSA PRIVATE KEY-----\n"
        "MIIEowIBAAKCAQEA0Y1234567890fakekeymaterialabcdefghijklmnopqrstuv==\n"
        "-----END RSA PRIVATE KEY-----\n"
        "Done."
    )
    scrubbed = scrub_secrets_from_string(raw)
    assert "MIIEowIBAAKCAQEA" not in scrubbed
    assert "[REDACTED_PRIVATE_KEY_BLOCK]" in scrubbed


def test_scrub_secrets_key_value_assignments():
    """Verify password, token, and secret parameter assignments are redacted."""
    samples = [
        ("api_key='super_secret_token_123'", "[REDACTED_SECRET]"),
        ('password="MyPassword123!"', "[REDACTED_SECRET]"),
        ("token=abc123xyz890", "[REDACTED_SECRET]"),
        ("auth: 'bearer_token_xyz'", "[REDACTED_SECRET]"),
    ]
    for sample, expected in samples:
        scrubbed = scrub_secrets_from_string(sample)
        assert expected in scrubbed


def test_scrub_secrets_recursive_dict_and_list():
    """Verify recursive structures (dicts and lists) have sensitive keys and values redacted."""
    payload = {
        "user": "alice",
        "api_key": "raw_secret_value",
        "nested": {
            "password": "p@ssword123",
            "safe_list": ["normal", "sk-live-12345678901234567890"],
        },
    }
    scrubbed = scrub_secrets_recursive(payload)
    assert scrubbed["user"] == "alice"
    assert scrubbed["api_key"] == "[REDACTED_SECRET]"
    assert scrubbed["nested"]["password"] == "[REDACTED_SECRET]"
    assert scrubbed["nested"]["safe_list"][0] == "normal"
    assert "sk-live" not in scrubbed["nested"]["safe_list"][1]


def test_centralized_logging_disk_scrubbing(tmp_path: Path):
    """Verify rotating file handler writes scrubbed content to disk with zero secret persistence."""
    log_dir = tmp_path / "logs"
    logger, file_handler = configure_centralized_logging(
        log_dir=log_dir,
        log_filename="test_caelus.log",
        level=logging.DEBUG,
    )

    test_logger = logging.getLogger("caelus.security.test")
    test_logger.info("Initializing gateway with key sk-test-12345678901234567890.")
    test_logger.warning("Failed login with password: 'SuperSecretPassword999'.")
    test_logger.debug("Active user credentials ghp_111122223333444455556666777788889999.")

    file_handler.flush()

    log_file = log_dir / "test_caelus.log"
    assert log_file.exists()
    content = log_file.read_text(encoding="utf-8")

    # Plaintext secrets must NOT exist in the log file
    assert "sk-test-12345678901234567890" not in content
    assert "SuperSecretPassword999" not in content
    assert "ghp_111122223333444455556666777788889999" not in content

    # Redaction tags MUST exist
    assert "[REDACTED_API_KEY]" in content
    assert "[REDACTED_SECRET]" in content
    assert "[REDACTED_GH_TOKEN]" in content


# ==============================================================================
# 2. Voice & Text Execution Permission Parity Tests
# ==============================================================================

@pytest.mark.asyncio
async def test_voice_and_text_firewall_permission_parity(tmp_path: Path):
    """Verify voice execution pathway enforces identical security tiers and policies as text execution."""
    audit_dir = tmp_path / ".caelus" / "audit"
    cp_dir = tmp_path / ".caelus" / "checkpoints"
    audit_dir.mkdir(parents=True, exist_ok=True)
    cp_dir.mkdir(parents=True, exist_ok=True)

    ledger = AuditLedger(
        log_path=audit_dir / "audit.jsonl",
        checkpoint_path=cp_dir / "checkpoints.db",
        master_key=b"K" * 32,
    )
    appr_mgr = ApprovalManager()

    approved_tools = []
    async def mock_handler(req):
        approved_tools.append(req.tool_name)
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    appr_mgr.register_handler(mock_handler)
    firewall = ExecutionFirewall(
        workspace_root=tmp_path,
        approval_manager=appr_mgr,
        audit_ledger=ledger,
    )

    # 1. Text Execution Pathway (via AgentOrchestrator)
    test_file = tmp_path / "parity_test.txt"
    test_file.write_text("secure content", encoding="utf-8")

    # Tier 1 (Read-Only) allowed autonomously
    res_text_t1 = await firewall.execute_tool("read_file", {"path": str(test_file)})
    assert res_text_t1 == "secure content"

    # Tier 4 (Prohibited) hard-blocked in text
    with pytest.raises(PermissionDeniedError, match="permanently prohibited"):
        await firewall.execute_tool("format_disk", {})

    with pytest.raises(PermissionDeniedError, match="permanently prohibited"):
        await firewall.execute_tool("__hidden_hack", {})

    # 2. Voice Execution Pathway (via VoicePipeline connected to ExecutionFirewall)
    mock_gateway = MagicMock()
    mock_stt = MagicMock()
    mock_tts = MagicMock()
    mock_capture = MagicMock()

    pipeline = VoicePipeline(
        stt=mock_stt,
        tts=mock_tts,
        gateway=mock_gateway,
        capture=mock_capture,
        firewall=firewall,
    )

    # Verify pipeline has identical firewall instance attached
    assert pipeline.firewall is firewall
    assert pipeline.orchestrator.firewall is firewall

    # Test that when voice turns trigger tool calls via the orchestrator,
    # the firewall enforces identical policy tiers:
    import json
    # A) Tier 1 autonomous tool call in voice
    mock_gateway.stream_chat = MagicMock(side_effect=[
        _async_gen([
            ChatChunk(tool_call_delta=ToolCall(id="call_1", name="read_file", arguments=json.dumps({"path": str(test_file)}))),
        ]),
        _async_gen([
            ChatChunk(text_delta="Read completed."),
        ]),
    ])
    async def mock_synth(text):
        yield b"fake_audio"
    mock_tts.synthesize_stream = MagicMock(side_effect=mock_synth)

    tokens = [t async for t in pipeline.run_voice_turn(prompt="Read the test file")]
    assert "Read completed." in "".join(tokens)

    # B) Prohibited tool call in voice -> orchestrator catches PermissionDeniedError,
    # marks ToolExecuted as an error, and audits it as DENIED
    events_captured = []
    async def capture_event(ev):
        events_captured.append(ev)

    mock_gateway.stream_chat = MagicMock(side_effect=[
        _async_gen([
            ChatChunk(tool_call_delta=ToolCall(id="call_proh", name="format_disk", arguments="{}")),
        ]),
        _async_gen([
            ChatChunk(text_delta="I cannot format the disk because it is permanently prohibited."),
        ]),
    ])

    tokens_proh = [t async for t in pipeline.run_voice_turn(prompt="Format the disk", event_callback=capture_event)]
    reply_proh = "".join(tokens_proh)
    assert "permanently prohibited" in reply_proh

    tool_exec_events = [e for e in events_captured if isinstance(e, ToolExecuted)]
    assert len(tool_exec_events) == 1
    assert tool_exec_events[0].is_error is True
    assert "permanently prohibited" in tool_exec_events[0].result

    # C) Verify AuditLedger recorded all events faithfully
    audit_file = audit_dir / "audit.jsonl"
    content = audit_file.read_text(encoding="utf-8")
    assert "read_file" in content
    assert "format_disk" in content
    assert content.count("DENIED") >= 2


async def _async_gen(items):
    for item in items:
        yield item
