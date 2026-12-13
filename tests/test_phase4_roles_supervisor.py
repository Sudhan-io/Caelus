"""Phase 4 tests: SpecialistRole RBAC decoupling, SubagentSupervisor bounded delegation, IPC & CLI."""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import MagicMock

import pytest

from caelus.agent.orchestrator import CancellationToken, TokenChunk, TurnCompleted
from caelus.agent.supervisor import (
    MAX_DELEGATION_DEPTH,
    SubagentSupervisor,
    SubagentTaskSpec,
)
from caelus.cli import CaelusREPL, create_parser
from caelus.companions import (
    DEFAULT_SPECIALIST_ROLE_ID,
    compose_system_prompt,
    get_companion,
    get_specialist_role,
)
from caelus.config import CaelusConfig, CompanionConfig, MemoryConfig, ObsidianConfig
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.ipc.client import NamedPipeClient
from caelus.ipc.server import NamedPipeServer
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.protocols import ModelProvider, PermissionDeniedError
from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.tasks.storage import TaskStorage
from caelus.types import ChatChunk, ChatMessage, PermissionTier, ToolCall


class _RecordingProvider(ModelProvider):
    """Test provider recording messages, tools, model kwargs, and optional simulated tool calls."""

    def __init__(self, reply: str = "Verified output.", tool_calls_once: List[ToolCall] | None = None, delay_s: float = 0.0) -> None:
        self.reply = reply
        self.tool_calls_once = list(tool_calls_once or [])
        self.delay_s = delay_s
        self.calls: List[Dict[str, Any]] = []
        self.active_count = 0
        self.peak_active_count = 0

    @property
    def provider_name(self) -> str:
        return "recording-fake"

    async def is_available(self) -> bool:
        return True

    async def stream_chat(self, messages, tools=None, temperature=0.7, max_tokens=None, **kwargs):
        self.active_count += 1
        self.peak_active_count = max(self.peak_active_count, self.active_count)
        try:
            self.calls.append({
                "messages": list(messages),
                "tool_names": [getattr(t, "name", str(t)) for t in (tools or [])],
                "model": kwargs.get("model_override") or kwargs.get("model"),
            })
            if self.delay_s > 0:
                await asyncio.sleep(self.delay_s)
            if self.tool_calls_once:
                tc = self.tool_calls_once.pop(0)
                yield ChatChunk(tool_call_delta=tc)
                yield ChatChunk(is_final=True)
                return
            yield ChatChunk(text_delta=self.reply, is_final=True)
        finally:
            self.active_count -= 1


def _isolated_cfg(tmp_path: Path, **extra) -> CaelusConfig:
    return CaelusConfig(
        workspace_root=tmp_path,
        data_dir=tmp_path / "data",
        memory=MemoryConfig(db_path=str(tmp_path / "data" / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
        **extra,
    )


def _auto_approve_manager() -> ApprovalManager:
    mgr = ApprovalManager()

    async def _approve(req):
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    mgr.register_handler(_approve)
    return mgr


@pytest.mark.asyncio
async def test_role_rbac_blocks_scholar_shell_and_filters_tools(tmp_path: Path):
    """SCHOLAR blocks powershell_exec & write_file, filters tool defs, and ARCHITECT unlocks engineering tools."""
    fw = ExecutionFirewall(
        workspace_root=tmp_path,
        approval_manager=_auto_approve_manager(),
        config=_isolated_cfg(tmp_path),
    )

    fw.set_session_role("sess-scholar", "scholar")
    scholar_tools = {d.name for d in fw.get_tool_definitions(session_id="sess-scholar")}
    assert "read_file" in scholar_tools
    assert "search_obsidian_vault" in scholar_tools
    assert "powershell_exec" not in scholar_tools
    assert "write_file" not in scholar_tools

    # Direct evaluate_tool_call & async authorize_tool_call both fail closed for SCHOLAR
    ev_ps = fw.evaluate_tool_call("powershell_exec", {"command": "Write-Host hi"}, session_id="sess-scholar")
    assert ev_ps.allowed is False
    assert "scholar" in ev_ps.reason.lower()

    with pytest.raises(PermissionDeniedError, match="scholar"):
        await fw.authorize_tool_call("powershell_exec", {"command": "Write-Host hi"}, session_id="sess-scholar")

    # Deferred wrapper cannot bypass SCHOLAR RBAC either
    with pytest.raises(PermissionDeniedError, match="scholar"):
        await fw.authorize_tool_call(
            "call_deferred_tool",
            {"tool_name": "powershell_exec", "arguments": {"command": "Write-Host hi"}},
            session_id="sess-scholar",
        )

    # Read-only inspection succeeds for SCHOLAR
    auth_list = await fw.authorize_tool_call("list_directory", {"path": str(tmp_path)}, session_id="sess-scholar")
    assert auth_list.tool_name == "list_directory"

    # ARCHITECT sees full engineering suite & passes authorization for write_file
    fw.set_session_role("sess-arch", "architect")
    arch_tools = {d.name for d in fw.get_tool_definitions(session_id="sess-arch")}
    assert "powershell_exec" in arch_tools
    assert "write_file" in arch_tools
    assert "run_build_tests" in arch_tools
    auth_write = await fw.authorize_tool_call(
        "write_file",
        {"path": str(tmp_path / "hello.txt"), "content": "ok"},
        session_id="sess-arch",
    )
    assert auth_write.tool_name == "write_file"


def test_identity_vs_role_decoupling_and_prompt_composition():
    """Companion identity handles voice/tone while SpecialistRole handles capabilities & instructions."""
    satura = get_companion("satura")
    thena = get_companion("thena")
    scholar = get_specialist_role("scholar")
    architect = get_specialist_role("architect")

    assert satura.voice_id != thena.voice_id
    p1 = compose_system_prompt(thena, scholar, user_name="Sudhan")
    p2 = compose_system_prompt(thena, architect, user_name="Sudhan")

    assert "Thena" in p1 and "Thena" in p2
    assert "[SPECIALIST ROLE — SCHOLAR]" in p1
    assert "[SPECIALIST ROLE — ARCHITECT]" in p2
    assert p1 != p2


@pytest.mark.asyncio
async def test_core_service_role_switching_routing_and_sqlite_persistence(tmp_path: Path):
    """Switching role updates tool definitions, role_models routing, and active_sessions.role_id without altering companion voice."""
    cfg = _isolated_cfg(
        tmp_path,
        local_model="llama3.2:3b",
        companion=CompanionConfig(
            active_companion="thena",
            active_role=DEFAULT_SPECIALIST_ROLE_ID,
            role_models={"architect": "qwen2.5-coder:7b", "scholar": "deepseek-r1:7b"},
        ),
    )
    provider = _RecordingProvider("Role routed.")
    gateway = ModelGateway(ollama_provider=provider, policy=RoutingPolicy.LOCAL_ONLY)
    svc = CaelusCoreService(cfg=cfg, gateway=gateway, user_sid="S-1-5-21-test-role-001", enforce_mutex=False)
    await svc.start()
    try:
        # Switching specialist role keeps active companion identity/voice intact
        svc.set_active_role("architect", session_id="s-code")
        assert svc.get_active_companion().id == "thena"
        assert svc.get_active_voice_id() == "af_sky"

        events = [e async for e in svc.dispatch_turn("Analyze code", session_id="s-code")]
        assert any(isinstance(e, TurnCompleted) for e in events)
        assert provider.calls[-1]["model"] == "qwen2.5-coder:7b"
        assert "powershell_exec" in provider.calls[-1]["tool_names"]

        # Switch to SCHOLAR on separate session
        events2 = [e async for e in svc.dispatch_turn("Research paper", session_id="s-res", role_id="scholar")]
        assert any(isinstance(e, TurnCompleted) for e in events2)
        assert provider.calls[-1]["model"] == "deepseek-r1:7b"
        assert "powershell_exec" not in provider.calls[-1]["tool_names"]

        # Persisted in active_sessions.role_id & session_roles
        assert await svc.memory_store.get_session_role("s-code") == "architect"
        assert await svc.memory_store.get_session_role("s-res") == "scholar"
    finally:
        await svc.stop()


@pytest.mark.asyncio
async def test_subagent_supervisor_delegation_limits_ceilings_and_isolation(tmp_path: Path):
    """Verifies ADVISOR delegation to SCHOLAR+ARCHITECT, depth cap, ceiling <= parent, denial isolation, and cancel cascade."""
    storage = TaskStorage(db_path=tmp_path / "tasks.db")
    fw = ExecutionFirewall(
        workspace_root=tmp_path,
        approval_manager=_auto_approve_manager(),
        config=_isolated_cfg(tmp_path),
    )
    provider = _RecordingProvider(reply='{"status": "verified"}', delay_s=0.05)
    gateway = ModelGateway(ollama_provider=provider, policy=RoutingPolicy.LOCAL_ONLY)
    sup = SubagentSupervisor(
        gateway=gateway,
        firewall=fw,
        storage=storage,
        max_depth=MAX_DELEGATION_DEPTH,
        local_concurrency=1,
        cloud_concurrency=3,
    )

    try:
        # 1. ADVISOR delegates parallel SCHOLAR + ARCHITECT under LOCAL_ONLY -> sequentialized (peak == 1)
        batch = await sup.delegate_batch(
            [
                SubagentTaskSpec(target_role="scholar", objective="Verify sources", expected_format="json"),
                SubagentTaskSpec(target_role="architect", objective="Check architecture", expected_format="json"),
            ],
            parent_session_id="parent-adv",
            parent_role_id="advisor",
        )
        assert batch["all_validated"] is True
        assert len(batch["results"]) == 2
        assert provider.peak_active_count == 1  # RTX 3050 local cap == 1

        # Verify persisted subagent_runs audit rows
        persisted = storage.list_subagent_runs(limit=10, parent_session_id="parent-adv")
        assert len(persisted) == 2
        assert {r["target_role"] for r in persisted} == {"scholar", "architect"}

        # 2. Non-delegating role (SCHOLAR) cannot delegate
        with pytest.raises(PermissionDeniedError, match="delegation privilege"):
            await sup.delegate_subtask(
                SubagentTaskSpec(target_role="architect", objective="Sneak edit"),
                parent_session_id="parent-sch",
                parent_role_id="scholar",
            )

        # 3. Depth > MAX_DELEGATION_DEPTH (2) is rejected
        with pytest.raises(PermissionDeniedError, match="depth"):
            await sup.delegate_subtask(
                SubagentTaskSpec(target_role="scholar", objective="Too deep"),
                parent_session_id="parent-adv",
                parent_role_id="advisor",
                depth=3,
            )

        # 4. Child inherits <= parent tier ceiling & isolated DenialTracker
        # ADVISOR max is TIER_2_MUTATION; even if delegating to ARCHITECT, child MUST NOT run TIER_3 powershell_exec!
        ps_call = ToolCall(id="tc-tier3", name="powershell_exec", arguments='{"command": "echo hi"}')
        tier_provider = _RecordingProvider(reply="Handled denial cleanly.", tool_calls_once=[ps_call])
        tier_gw = ModelGateway(ollama_provider=tier_provider, policy=RoutingPolicy.LOCAL_ONLY)
        sup_tier = SubagentSupervisor(gateway=tier_gw, firewall=fw, storage=storage)
        res_tier = await sup_tier.delegate_subtask(
            SubagentTaskSpec(target_role="architect", objective="Try Tier 3"),
            parent_session_id="parent-adv-2",
            parent_role_id="advisor",
        )
        assert res_tier.status == "completed", f"Unexpected error: {res_tier.error}"
        # First call exposed tools without TIER_3 powershell_exec because inherited ceiling capped at TIER_2
        assert "powershell_exec" not in tier_provider.calls[0]["tool_names"]
        assert not fw.authorizer.denial_tracker.is_tripped("parent-adv-2")

        # 5. Parent cancellation cascades immediately to running child subagent
        slow_provider = _RecordingProvider(reply="Should not finish.", delay_s=2.0)
        slow_gw = ModelGateway(ollama_provider=slow_provider, policy=RoutingPolicy.LOCAL_ONLY)
        sup_cancel = SubagentSupervisor(gateway=slow_gw, firewall=fw, storage=storage)
        parent_tok = CancellationToken()

        async def _cancel_soon():
            await asyncio.sleep(0.08)
            parent_tok.cancel("Operator pressed Ctrl+Alt+Esc")

        asyncio.create_task(_cancel_soon())
        t0 = time.perf_counter()
        res_cancel = await sup_cancel.delegate_subtask(
            SubagentTaskSpec(target_role="scholar", objective="Slow research", timeout_seconds=10.0),
            parent_session_id="parent-cancel",
            parent_role_id="advisor",
            parent_cancel_token=parent_tok,
        )
        elapsed = time.perf_counter() - t0
        assert res_cancel.status == "cancelled"
        assert elapsed < 1.0
    finally:
        storage.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Named Pipe IPC requires Windows")
def test_ipc_role_and_delegation_roundtrip(tmp_path: Path):
    """NamedPipeServer exposes caelus.list_roles, set_role, get_role, delegate_subtasks, and list_subagent_runs."""
    cfg = _isolated_cfg(tmp_path)
    provider = _RecordingProvider(reply="IPC specialist verified.")
    gw = ModelGateway(ollama_provider=provider, policy=RoutingPolicy.LOCAL_ONLY)
    core = CaelusCoreService(cfg=cfg, gateway=gw, user_sid="test-sid-p4-ipc", enforce_mutex=False)
    asyncio.run(core.start())

    pipe_name = r"\\.\pipe\test-caelus-phase4-roles"
    server = NamedPipeServer(core_service=core, pipe_name=pipe_name)
    server.start()
    try:
        with NamedPipeClient(pipe_name=pipe_name, timeout=5.0) as client:
            roles_res = client.call("caelus.list_roles", {})
            assert [r["id"] for r in roles_res["roles"]] == ["companion", "scholar", "architect", "advisor"]

            set_res = client.call("caelus.set_role", {"role_id": "advisor", "session_id": "s-ipc"})
            assert set_res["id"] == "advisor"
            assert set_res["can_delegate"] is True

            get_res = client.call("caelus.get_role", {"session_id": "s-ipc"})
            assert get_res["id"] == "advisor"

            del_res = client.call(
                "caelus.delegate_subtasks",
                {
                    "parent_session_id": "s-ipc",
                    "parent_role_id": "advisor",
                    "specs": [{"target_role": "scholar", "objective": "Summarize findings"}],
                },
                timeout=30.0,
            )
            assert del_res["all_validated"] is True
            assert len(del_res["results"]) == 1

            runs_res = client.call("caelus.list_subagent_runs", {"parent_session_id": "s-ipc"})
            assert len(runs_res["runs"]) >= 1
    finally:
        server.stop()
        asyncio.run(core.stop())


def test_cli_role_and_companion_parsing_and_slash_commands(tmp_path: Path):
    """CLI parser accepts --role & --companion and CaelusREPL supports /role and /companion switches."""
    parser = create_parser()
    parsed = parser.parse_args(["--standalone", "--role", "scholar", "--companion", "luna", "-p", "hi"])
    assert parsed.role == "scholar"
    assert parsed.companion == "luna"

    fw = ExecutionFirewall(workspace_root=tmp_path, config=_isolated_cfg(tmp_path))
    repl = CaelusREPL(gateway=None, firewall=fw, role_id="companion", companion_id="satura")

    assert repl.handle_slash_command("/role architect") is False
    assert repl.role_id == "architect"
    assert fw.get_session_role(repl.session_id) == "architect"

    assert repl.handle_slash_command("/companion orbita") is False
    assert repl.companion_id == "orbita"


@pytest.mark.skipif(sys.platform != "win32", reason="Named Pipe IPC requires Windows")
def test_ipc_ui_wiring_rpcs(tmp_path: Path):
    """NamedPipeServer exposes usage, resource, obsidian status/sync_mode, role_model, and consolidation RPCs for UI."""
    cfg = _isolated_cfg(tmp_path)
    provider = _RecordingProvider(reply="UI RPCs verified.")
    gw = ModelGateway(ollama_provider=provider, policy=RoutingPolicy.LOCAL_ONLY)
    core = CaelusCoreService(cfg=cfg, gateway=gw, user_sid="test-sid-p4-ui-rpc", enforce_mutex=False)
    asyncio.run(core.start())

    pipe_name = r"\\.\pipe\test-caelus-phase4-ui-rpcs"
    server = NamedPipeServer(core_service=core, pipe_name=pipe_name)
    server.start()
    try:
        with NamedPipeClient(pipe_name=pipe_name, timeout=5.0) as client:
            usg = client.call("caelus.get_usage_summary", {})
            assert "calls" in usg and "estimated_cost_usd" in usg

            res_stat = client.call("caelus.get_resource_status", {})
            assert "ram_used_percent" in res_stat and "pressure_level" in res_stat

            obs_stat = client.call("caelus.get_obsidian_status", {})
            assert obs_stat["sync_mode"] in ("auto_watch", "manual_only", "paused")

            sm_res = client.call("caelus.set_obsidian_sync_mode", {"sync_mode": "manual_only"})
            assert sm_res["sync_mode"] == "manual_only"

            rm_res = client.call("caelus.set_role_model", {"role_id": "architect", "model": "qwen2.5-coder:7b"})
            assert rm_res["role_models"]["architect"] == "qwen2.5-coder:7b"

            inf_res = client.call("caelus.update_inference_config", {"allow_cloud_vault": True})
            assert inf_res["allow_cloud_vault"] is True

            cons_res = client.call("caelus.run_consolidation", {}, timeout=30.0)
            assert "autodream_cycles" in cons_res
    finally:
        server.stop()
        asyncio.run(core.stop())
