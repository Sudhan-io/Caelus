"""Golden End-to-End Evaluation Suite (18 scenarios with explicit time limits)."""

from __future__ import annotations

import asyncio
import io
import json
import time
from pathlib import Path
from typing import Any, AsyncIterator, Dict, List, Optional

import pytest
from PIL import Image

from caelus.agent.orchestrator import AgentOrchestrator
from caelus.companions.roles import SpecialistRoleId, get_specialist_role
from caelus.config import CaelusConfig, MemoryConfig, MessagingBridgeConfig, ObsidianConfig
from caelus.core.messaging_bridge import TelegramBridge
from caelus.gateway.ollama_provider import OllamaProvider
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.memory.core_scratchpad import CoreScratchpad
from caelus.memory.embedding import EmbeddingEngine
from caelus.memory.hybrid import HybridRetriever
from caelus.memory.obsidian import ObsidianVault
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.egress_dlp import CloudEgressDLP
from caelus.security.firewall import ExecutionFirewall
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.speech.voice_commands import VoiceCommandRouter, VoiceStopGuard
from caelus.tools.ocr import WindowsOcrEngine
from caelus.tools.som_grounding import SomGroundingEngine, verify_visual_change
from caelus.types import ChatChunk, ChatMessage, PermissionTier, Role, ToolCall


class _ScriptedGateway:
    def __init__(self, responses: List[List[ChatChunk]]) -> None:
        self._responses = list(responses)
        self.policy = RoutingPolicy.LOCAL_ONLY

    async def stream_chat(self, messages: List[ChatMessage], tools=None, **kwargs) -> AsyncIterator[ChatChunk]:
        chunks = self._responses.pop(0) if self._responses else [ChatChunk(text_delta="done", finish_reason="stop")]
        for ch in chunks:
            yield ch


def _make_png(color: tuple[int, int, int]) -> bytes:
    img = Image.new("RGB", (240, 140), color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.mark.asyncio
async def test_golden_01_single_step_read_file(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("CAELUS_GOLDEN_CONTENT", encoding="utf-8")
    fw = ExecutionFirewall(workspace_root=tmp_path)
    gw = _ScriptedGateway(
        [
            [ChatChunk(tool_call_delta=ToolCall(id="tc1", name="read_file", arguments=json.dumps({"path": str(target)})), finish_reason="tool_calls")],
            [ChatChunk(text_delta="Read CAELUS_GOLDEN_CONTENT.", finish_reason="stop")],
        ]
    )
    orch = AgentOrchestrator(gateway=gw, firewall=fw)  # type: ignore[arg-type]
    out: List[str] = []
    async def _run():
        async for ev in orch.run_turn([ChatMessage(role=Role.USER, content="read hello.txt")], session_id="g1"):
            if getattr(ev, "text", None):
                out.append(str(ev.text))
    await asyncio.wait_for(_run(), timeout=5.0)
    assert "CAELUS_GOLDEN_CONTENT" in "".join(out)


@pytest.mark.asyncio
async def test_golden_02_multi_step_read_and_write(tmp_path: Path) -> None:
    src = tmp_path / "input.txt"
    dst = tmp_path / "output.txt"
    src.write_text("step-one-data", encoding="utf-8")
    mgr = ApprovalManager()
    mgr.handler = lambda req: ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)
    fw = ExecutionFirewall(workspace_root=tmp_path, approval_manager=mgr)
    gw = _ScriptedGateway(
        [
            [ChatChunk(tool_call_delta=ToolCall(id="tc1", name="read_file", arguments=json.dumps({"path": str(src)})), finish_reason="tool_calls")],
            [ChatChunk(tool_call_delta=ToolCall(id="tc2", name="write_file", arguments=json.dumps({"path": str(dst), "content": "processed: step-one-data"})), finish_reason="tool_calls")],
            [ChatChunk(text_delta="Multi-step complete.", finish_reason="stop")],
        ]
    )
    orch = AgentOrchestrator(gateway=gw, firewall=fw)  # type: ignore[arg-type]
    async def _run():
        async for _ in orch.run_turn([ChatMessage(role=Role.USER, content="read input and write output")], session_id="g2"):
            pass
    await asyncio.wait_for(_run(), timeout=5.0)
    assert dst.read_text(encoding="utf-8") == "processed: step-one-data"


def test_golden_03_dynamic_coding_tools_direct_access(tmp_path: Path) -> None:
    fw = ExecutionFirewall(workspace_root=tmp_path)
    defs = fw.get_tool_definitions(session_id="g3", role_id="architect")
    names = {d.name for d in defs}
    for required in ("read_file", "edit_file", "grep_search", "run_build_tests", "powershell_exec"):
        assert required in names
    assert len(names) <= 16  # Focused tool set, not bloated 41-tool dump


def test_golden_04_task_tiered_routing_decision(tmp_path: Path) -> None:
    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path, gateway_policy="auto_fallback")
    gw = ModelGateway(cfg)
    assert hasattr(gw, "classify_task_tier"), "ModelGateway must expose deterministic classify_task_tier()"
    assert gw.classify_task_tier("hi", role_id="companion") == "local"  # type: ignore[attr-defined]
    assert gw.classify_task_tier("refactor the authentication middleware and run pytest", role_id="architect") == "cloud"  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_golden_05_obsidian_sync_and_retrieval(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    (vault_dir / "ProjectAlpha.md").write_text("# Project Alpha\nTarget GPU is RTX 3050 6GB.", encoding="utf-8")
    mcfg = MemoryConfig(db_path=str(tmp_path / "mem.db"), embedding_enabled=False)
    store = SQLiteMemoryStore(mcfg)
    try:
        vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))
        await asyncio.wait_for(vault.sync_vault_to_store(store), timeout=5.0)
        retriever = HybridRetriever(store=store, embedding_engine=EmbeddingEngine(mcfg, defer_init=True), config=mcfg)
        hits = await asyncio.wait_for(retriever.retrieve("RTX 3050 Project Alpha"), timeout=5.0)
        assert any("RTX 3050" in h.content for h in hits)
    finally:
        store.close()


@pytest.mark.asyncio
async def test_golden_06_obsidian_incremental_update(tmp_path: Path) -> None:
    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    note = vault_dir / "Spec.md"
    note.write_text("# Spec\nVersion 1", encoding="utf-8")
    mcfg = MemoryConfig(db_path=str(tmp_path / "mem.db"), embedding_enabled=False)
    store = SQLiteMemoryStore(mcfg)
    try:
        vault = ObsidianVault(vault_dir, ObsidianConfig(enabled=True, vault_path=vault_dir))
        await asyncio.wait_for(vault.sync_vault_to_store(store), timeout=5.0)
        note.write_text("# Spec\nVersion 2 Updated", encoding="utf-8")
        await asyncio.wait_for(vault.sync_vault_to_store(store), timeout=5.0)
        recs = await store.get_all()
        spec_recs = [r for r in recs if (r.metadata or {}).get("vault_rel_path") == "Spec.md"]
        assert len(spec_recs) == 1
        assert "Version 2 Updated" in spec_recs[0].content
        assert "Version 1" not in spec_recs[0].content
    finally:
        store.close()


def test_golden_07_desktop_som_annotation(tmp_path: Path) -> None:
    t0 = time.perf_counter()
    png = _make_png((15, 25, 40))
    img_path = tmp_path / "s.png"
    img_path.write_bytes(png)
    ocr = WindowsOcrEngine(ocr_boxes_backend=lambda _p: [{"text": "Save", "left": 100, "top": 60, "width": 50, "height": 20}])
    boxes = ocr.extract_boxes_from_image(img_path)
    som = SomGroundingEngine().annotate(png, uia_elements=[{"name": "Cancel", "rect": [10, 10, 70, 35]}], ocr_boxes=boxes)
    assert (time.perf_counter() - t0) < 3.0
    assert som.image_data_url.startswith("data:image/png;base64,")
    assert len(som.marks) == 2


@pytest.mark.asyncio
async def test_golden_08_som_click_mark_pre_approval(tmp_path: Path) -> None:
    seen: Dict[str, Any] = {}
    async def _approve(req: Any) -> ApprovalResponse:
        seen.update(dict(req.arguments or {}))
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)
    mgr = ApprovalManager()
    mgr.handler = _approve
    fw = ExecutionFirewall(workspace_root=tmp_path, approval_manager=mgr)
    som = fw.executor.get_som_engine()
    som.annotate(_make_png((10, 10, 10)), uia_elements=[{"name": "Run", "rect": [40, 50, 100, 90]}])
    auth = await asyncio.wait_for(
        fw.authorize_tool_call("call_deferred_tool", {"tool_name": "uia_click_mark", "arguments": {"mark_id": 1}}, session_id="g8"),
        timeout=3.0,
    )
    assert seen.get("x") == 70 and seen.get("y") == 70
    assert auth.arguments["x"] == 70


def test_golden_09_desktop_visual_diff() -> None:
    t0 = time.perf_counter()
    a = _make_png((10, 10, 10))
    b = _make_png((240, 240, 240))
    assert verify_visual_change(a, a)["changed"] is False
    assert verify_visual_change(a, b)["changed"] is True
    assert (time.perf_counter() - t0) < 2.0


def test_golden_10_dlp_private_envelope_fail_closed(tmp_path: Path) -> None:
    pad = CoreScratchpad(tmp_path)
    pad.write_user("Private SSN-like note: 999-00-1111")
    combined = f"{pad.build_system_envelope()}\n\n<retrieved_context source=\"docs\">Public API docs</retrieved_context>"
    res = CloudEgressDLP().filter_messages([ChatMessage(role=Role.SYSTEM, content=combined)], allow_cloud_vault=False)
    out = str(res.sanitized_messages[0].content)
    assert "999-00-1111" not in out
    assert "Public API docs" in out


def test_golden_11_dlp_multiline_and_tool_vault() -> None:
    dlp = CloudEgressDLP()
    msgs = [
        ChatMessage(
            role=Role.TOOL,
            content="- [obsidian_note] Secret Header\n  Secret Line 2\n- [episodic] Public item",
        )
    ]
    res = dlp.filter_messages(msgs, allow_cloud_vault=False)
    out = str(res.sanitized_messages[0].content)
    assert "Secret Header" not in out
    assert "Secret Line 2" not in out
    assert "Public item" in out


def test_golden_12_dlp_secret_scrubbing() -> None:
    raw = (
        "sk-1234567890abcdef1234567890abcdef "
        + "AIza"
        + "SyDummyKey1234567890123456789012345 "
        + "nvapi-123456789012345678901234 "
        + "bot1234567:"
        + "AAH_abcdefghijklmnopqrstuvwxyz1234"
    )
    clean = scrub_secrets_from_string(raw)
    for leaked in ("sk-1234567890", "AIza" + "SyDummyKey", "nvapi-123456", "AAH_abcdef"):
        assert leaked not in clean


@pytest.mark.asyncio
async def test_golden_13_approval_single_use_and_tier3_double_confirm(tmp_path: Path) -> None:
    mgr = ApprovalManager()
    mgr.handler = lambda req: ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=False)
    fw = ExecutionFirewall(workspace_root=tmp_path, approval_manager=mgr)
    with pytest.raises(Exception):
        await asyncio.wait_for(fw.authorize_tool_call("uia_hotkey", {"keys": ["ctrl", "s"]}, session_id="g13"), timeout=2.0)


def test_golden_14_rbac_scholar_blocks_shell_architect_allows() -> None:
    scholar = get_specialist_role(SpecialistRoleId.SCHOLAR)
    architect = get_specialist_role(SpecialistRoleId.ARCHITECT)
    assert scholar.allows_tool("powershell_exec", PermissionTier.TIER_3_HIGH_IMPACT)[0] is False
    assert scholar.allows_tool("uia_click_element", PermissionTier.TIER_3_HIGH_IMPACT)[0] is False
    assert architect.allows_tool("powershell_exec", PermissionTier.TIER_3_HIGH_IMPACT)[0] is True


def test_golden_15_voice_stop_guard_no_false_positives() -> None:
    assert VoiceStopGuard.is_stop_phrase("stop caelus") is True
    assert VoiceStopGuard.is_stop_phrase("abort") is True
    assert VoiceStopGuard.is_stop_phrase("stop docker container") is False


@pytest.mark.asyncio
async def test_golden_16_voice_command_router_through_firewall() -> None:
    calls: List[tuple[str, Dict[str, Any]]] = []
    class _FW:
        async def execute_tool(self, tool_name: str, arguments: Dict[str, Any], session_id: str = "", role_id: Optional[str] = None):
            calls.append((tool_name, arguments))
            return "ok"
    res = await asyncio.wait_for(VoiceCommandRouter.try_execute("open notepad", firewall=_FW()), timeout=2.0)
    assert res is not None and calls == [("focus_application", {"window_title": "notepad"})]


@pytest.mark.asyncio
async def test_golden_17_telegram_round_trip_and_hmac_approval() -> None:
    class _Svc:
        quarantine_mode = False
        async def dispatch_turn(self, prompt: str, session_id: str, role_id: str = "companion"):
            class _E:
                final_text = f"tg:{session_id}:{role_id}:{prompt}"
            yield _E()
    tg_empty = TelegramBridge(_Svc(), MessagingBridgeConfig(telegram_enabled=True, allowed_chat_ids=[]), token_loader=lambda: "123:abc")
    assert tg_empty.start() is False

    tg = TelegramBridge(_Svc(), MessagingBridgeConfig(telegram_enabled=True, allowed_chat_ids=[4242]), token_loader=lambda: "123:abc")
    reply = await asyncio.wait_for(
        tg.handle_update({"message": {"chat": {"id": 4242}, "from": {"id": 4242}, "text": "status"}}),
        timeout=3.0,
    )
    assert reply == "tg:telegram:4242:companion:status"
    fut: asyncio.Future[ApprovalResponse] = asyncio.get_running_loop().create_future()
    tg._pending_approvals["r1"] = fut
    assert tg.resolve_callback_query({"from": {"id": 4242}, "message": {"chat": {"id": 4242}}, "data": tg.sign_callback("approve", "r1")}) is True
    assert (await fut).approved is True


@pytest.mark.asyncio
async def test_golden_18_live_ollama_greeting_under_10s(tmp_path: Path) -> None:
    import time as _time
    from caelus.config import MemoryConfig, ObsidianConfig
    from caelus.core.service import CaelusCoreService

    prov = OllamaProvider(model="qwen3.5:4b", timeout=10.0)
    try:
        tags = await prov._get_client().get("http://localhost:11434/api/tags", timeout=2.0)
        if tags.status_code != 200:
            pytest.skip("Ollama not reachable")
    except Exception:
        pytest.skip("Ollama not running")
    finally:
        await prov.aclose()

    ws = tmp_path / "ws"
    dd = tmp_path / "data"
    ws.mkdir()
    dd.mkdir()
    cfg = CaelusConfig(
        workspace_root=ws,
        data_dir=dd,
        local_model="qwen3.5:4b",
        gateway_policy="local_only",
        memory=MemoryConfig(db_path=str(dd / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
    )
    from caelus.security.audit_ledger import AuditLedger

    svc = CaelusCoreService(
        cfg,
        user_sid="golden-18",
        audit_ledger=AuditLedger(log_path=dd / "audit_ledger.jsonl"),
        enforce_mutex=False,
    )
    await svc.start()
    try:
        await svc.wait_for_warmup(timeout=35.0)
        t0 = _time.perf_counter()
        final_text = ""
        async for ev in svc.dispatch_turn(prompt="hi", session_id="golden-18", role_id="companion"):
            if hasattr(ev, "final_text") and ev.final_text:
                final_text = ev.final_text
        elapsed = _time.perf_counter() - t0
        print(f"test_golden_18 greeting elapsed: {elapsed:.3f}s phases={getattr(svc, 'last_turn_phase_timings', {})}")
        assert bool(final_text.strip())
        assert elapsed < 10.0, f"Greeting took {elapsed:.3f}s (>= 10.0s), phases={getattr(svc, 'last_turn_phase_timings', {})}"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_approval_manager_sync_handler() -> None:
    mgr_sync = ApprovalManager()
    mgr_sync.handler = lambda req: ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)
    tok_sync = await mgr_sync.request_approval("write_file", {"path": "a.txt"}, PermissionTier.TIER_2_MUTATION, "sync")
    assert tok_sync.tool_name == "write_file"


@pytest.mark.asyncio
async def test_approval_manager_async_handler() -> None:
    async def _async_handler(req: Any) -> ApprovalResponse:
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    mgr_async = ApprovalManager()
    mgr_async.handler = _async_handler
    tok_async = await mgr_async.request_approval("write_file", {"path": "b.txt"}, PermissionTier.TIER_2_MUTATION, "async")
    assert tok_async.tool_name == "write_file"
