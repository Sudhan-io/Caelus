"""Fail-first regression tests for the 4 verified CAELUS fixes."""

from __future__ import annotations

import asyncio
import contextvars
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pytest

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService
from caelus.ipc.protocol import Frame, FrameType
from caelus.ipc.server import NamedPipeServer
from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.audit_ledger import AuditLedger
from caelus.security.denial_tracker import DenialTracker
from caelus.security.firewall import ExecutionFirewall
from caelus.security.path_guard import WindowsPathGuard
from caelus.speech.lexicon import DEFAULT_CORE_TERMS, DynamicLexicon
from caelus.speech.stt import FasterWhisperSTT


# ---------------------------------------------------------------------------
# 1. Permission Circuit Breaker
# ---------------------------------------------------------------------------


def test_denial_tracker_auto_expires_after_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    now = [1000.0]
    monkeypatch.setattr("caelus.security.denial_tracker.time.monotonic", lambda: now[0])

    tracker = DenialTracker(max_consecutive=3, max_total=20, cooldown_seconds=600.0)
    tracker.record_denial("s1", "powershell_exec", "user denied")
    tracker.record_denial("s1", "powershell_exec", "user denied")
    status = tracker.record_denial("s1", "powershell_exec", "user denied")
    assert status.tripped is True
    assert tracker.is_tripped("s1") is True

    # Before cooldown expires, still tripped
    now[0] += 599.0
    assert tracker.is_tripped("s1") is True

    # After cooldown expires, auto-resets
    now[0] += 2.0
    assert tracker.is_tripped("s1") is False
    st_after = tracker.get_status("s1")
    assert st_after.consecutive_denials == 0
    assert st_after.total_denials == 0


@pytest.mark.asyncio
async def test_only_explicit_user_denials_increment_circuit_breaker(tmp_path: Path) -> None:
    audit = AuditLedger(tmp_path / "audit.jsonl")
    pg = WindowsPathGuard(workspace_root=tmp_path)
    am = ApprovalManager(default_timeout=0.05)
    fw = ExecutionFirewall(audit_ledger=audit, path_guard=pg, approval_manager=am)
    auth = fw.authorizer

    # A) Invalid call_deferred_tool target should NOT count as a user denial
    with pytest.raises(PermissionDeniedError):
        await auth.authorize_tool_call(
            "call_deferred_tool",
            {"tool_name": "__bad__", "arguments": {}},
            session_id="s-non-user",
        )
    assert auth.denial_tracker.get_status("s-non-user").total_denials == 0

    # B) Dangerous command block should NOT count as a user denial
    with pytest.raises(PermissionDeniedError):
        await auth.authorize_tool_call(
            "powershell_exec",
            {"command": "Remove-Item -Recurse -Force C:\\Windows\\System32"},
            session_id="s-non-user",
        )
    assert auth.denial_tracker.get_status("s-non-user").total_denials == 0

    # C) Approval timeout should NOT count as a user denial
    async def _timeout_handler(req):
        await asyncio.sleep(0.5)
        return ApprovalResponse(request_id=req.request_id, approved=True)

    am.register_handler(_timeout_handler)
    with pytest.raises(PermissionDeniedError, match="timed out"):
        await auth.authorize_tool_call(
            "write_file",
            {"path": str(tmp_path / "a.txt"), "content": "hi"},
            session_id="s-non-user",
        )
    assert auth.denial_tracker.get_status("s-non-user").total_denials == 0

    # D) Handler failure should NOT count as a user denial
    async def _crash_handler(req):
        raise RuntimeError("pipe closed")

    am.register_handler(_crash_handler)
    with pytest.raises(PermissionDeniedError, match="handler failed"):
        await auth.authorize_tool_call(
            "write_file",
            {"path": str(tmp_path / "a.txt"), "content": "hi"},
            session_id="s-non-user",
        )
    assert auth.denial_tracker.get_status("s-non-user").total_denials == 0

    # E) RBAC block should NOT count as a user denial
    with patch.object(auth, "check_role_policy", return_value=(False, "role denied")):
        with pytest.raises(PermissionDeniedError, match="role denied"):
            await auth.authorize_tool_call(
                "read_file",
                {"path": str(tmp_path / "a.txt")},
                session_id="s-non-user",
            )
    assert auth.denial_tracker.get_status("s-non-user").total_denials == 0

    # F) Explicit user denial DOES count and trips at 3 consecutive
    async def _deny_handler(req):
        return ApprovalResponse(request_id=req.request_id, approved=False, reason="No thanks")

    am.register_handler(_deny_handler)
    for expected in (1, 2, 3):
        with pytest.raises(PermissionDeniedError):
            await auth.authorize_tool_call(
                "write_file",
                {"path": str(tmp_path / "a.txt"), "content": "hi"},
                session_id="s-user-deny",
            )
        assert auth.denial_tracker.get_status("s-user-deny").consecutive_denials == expected

    assert auth.denial_tracker.is_tripped("s-user-deny") is True

    # G) Tripped message explains pause and reset
    with pytest.raises(PermissionDeniedError) as exc_info:
        await auth.authorize_tool_call(
            "read_file",
            {"path": str(tmp_path / "a.txt")},
            session_id="s-user-deny",
        )
    msg = str(exc_info.value).lower()
    assert "paused" in msg
    assert "reset" in msg


def test_ipc_reset_session_tools_handler(tmp_path: Path) -> None:
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)
    audit = AuditLedger(tmp_path / "audit.jsonl")
    fw = ExecutionFirewall(audit_ledger=audit, path_guard=WindowsPathGuard(workspace_root=tmp_path))
    svc.firewall = fw

    for _ in range(3):
        fw.denial_tracker.record_denial("chat_123", "write_file", "denied")
    assert fw.denial_tracker.is_tripped("chat_123") is True

    server = NamedPipeServer(core_service=svc, pipe_name=r"\\.\pipe\caelus-test-noop")
    written: list[Frame] = []
    server._write_frame = lambda stream, frame: written.append(frame)  # type: ignore[method-assign]

    req = Frame(
        frame_type=FrameType.REQUEST,
        request_id=7,
        payload={
            "jsonrpc": "2.0",
            "id": 7,
            "method": "caelus.reset_session_tools",
            "params": {"session_id": "chat_123"},
        },
    )
    server._dispatch_rpc_request(stream=None, frame=req)

    assert len(written) == 1
    body = json.loads(written[0].payload_bytes.decode("utf-8"))
    assert body.get("result", {}).get("reset") is True
    assert fw.denial_tracker.is_tripped("chat_123") is False


# ---------------------------------------------------------------------------
# 2. Voice PTT ContextVar crash
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dispatch_turn_inner_close_in_different_context_no_value_error(tmp_path: Path) -> None:
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False)

    async def _fake_body(**kwargs):
        from caelus.agent.orchestrator import TokenChunk
        yield TokenChunk(text="first")
        yield TokenChunk(text="second")

    with patch.object(svc, "_dispatch_turn_body", side_effect=_fake_body):
        gen = svc._dispatch_turn_inner(prompt="hi", session_id="voice-ptt:thena")
        first = await gen.__anext__()
        assert first.text == "first"

        # Close generator from a brand-new contextvars.Context (reproduces ValueError)
        other_ctx = contextvars.copy_context()
        task = other_ctx.run(asyncio.create_task, gen.aclose())
        await task  # Must NOT raise ValueError


# ---------------------------------------------------------------------------
# 4. STT Companion Name Biasing
# ---------------------------------------------------------------------------


def test_lexicon_contains_all_companions_and_removes_disha() -> None:
    for name in ("Satura", "Thena", "Luna", "Orbita"):
        assert name in DEFAULT_CORE_TERMS, f"{name} missing from DEFAULT_CORE_TERMS"
    assert "Disha" not in DEFAULT_CORE_TERMS

    repo_lex = Path(__file__).resolve().parent.parent / "data" / "lexicon.json"
    data = json.loads(repo_lex.read_text(encoding="utf-8"))
    terms = data["terms"]
    for name in ("Satura", "Thena", "Luna", "Orbita"):
        assert name in terms, f"{name} missing from data/lexicon.json"
    assert "Disha" not in terms


def test_build_initial_prompt_introduces_companions_early(tmp_path: Path) -> None:
    lex = DynamicLexicon(custom_lexicon_path=tmp_path / "lexicon.json")
    prompt = lex.build_initial_prompt(max_words=120)
    head_words = " ".join(prompt.split()[:35])
    for name in ("Caelus", "Satura", "Thena", "Luna", "Orbita"):
        assert name in head_words, f"{name} not introduced early in prompt: {head_words}"


@pytest.mark.asyncio
async def test_stt_passes_hotwords_and_falls_back_on_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    class MockSeg:
        text = "Hey Thena"

    captured: dict = {}

    class HotwordsModel:
        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, audio_array, hotwords=None, **kwargs):
            captured["hotwords"] = hotwords
            return [MockSeg()], None

    monkeypatch.setattr("caelus.speech.stt.WhisperModel", HotwordsModel)
    stt = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")
    pcm = np.zeros(16000, dtype=np.int16).tobytes()
    out = await stt.transcribe(pcm)
    assert out == "Hey Thena"
    hw = captured.get("hotwords") or ""
    for name in ("Caelus", "Satura", "Thena", "Luna", "Orbita"):
        assert name in hw

    # Now simulate an older/mock transcribe() that rejects hotwords
    class NoHotwordsModel:
        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, audio_array, beam_size=1, vad_filter=True, language="en", initial_prompt=None):
            return [MockSeg()], None

    monkeypatch.setattr("caelus.speech.stt.WhisperModel", NoHotwordsModel)
    stt2 = FasterWhisperSTT(model_size="base", device="cpu", compute_type="int8")
    out2 = await stt2.transcribe(pcm)
    assert out2 == "Hey Thena"
