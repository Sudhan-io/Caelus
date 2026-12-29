"""Phase 6 TDD suite: EventBus, ProactiveEngine 5-level policies, Scoped MCP Host, IPC & CLI."""

from __future__ import annotations

import json
import sys
import time
import uuid
from pathlib import Path

import pytest

from caelus.config import CaelusConfig, McpServerConfig, MemoryConfig, ObsidianConfig, ProactiveConfig
from caelus.core.event_bus import EventBus
from caelus.core.proactive import AutonomyLevel, ProactiveEngine
from caelus.core.service import CaelusCoreService
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.ipc.client import NamedPipeClient
from caelus.ipc.server import NamedPipeServer
from caelus.protocols import PermissionDeniedError
from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.firewall import ExecutionFirewall
from caelus.tasks.storage import TaskStorage
from caelus.tools.mcp_client import StdioMcpTransport
from caelus.types import PermissionTier


def _isolated_cfg(tmp_path: Path) -> CaelusConfig:
    data_dir = tmp_path / "caelus_data"
    ws = tmp_path / "workspace"
    data_dir.mkdir(parents=True, exist_ok=True)
    ws.mkdir(parents=True, exist_ok=True)
    return CaelusConfig(
        workspace_root=ws,
        data_dir=data_dir,
        memory=MemoryConfig(db_path=str(data_dir / "memory.db"), embedding_enabled=False),
        obsidian=ObsidianConfig(enabled=False),
        proactive=ProactiveConfig(enabled=True, tick_interval_s=60.0),
    )


def _auto_approve_manager(approve: bool = True) -> ApprovalManager:
    mgr = ApprovalManager()

    async def _handler(req):
        return ApprovalResponse(
            request_id=req.request_id,
            approved=approve,
            double_confirmed=approve,
        )

    mgr.register_handler(_handler)
    return mgr


@pytest.mark.asyncio
async def test_event_bus_pub_sub_wildcard_and_error_isolation():
    bus = EventBus(max_history=50)
    seen = []

    async def _ok_handler(msg):
        seen.append(("exact", msg.topic, msg.payload))

    def _wildcard_handler(msg):
        seen.append(("wild", msg.topic, msg.source))

    def _broken_handler(_msg):
        raise RuntimeError("boom")

    sub_bad = bus.subscribe("task.completed", _broken_handler)
    bus.subscribe("task.completed", _ok_handler)
    bus.subscribe("*", _wildcard_handler)

    count = await bus.publish("task.completed", {"plan_id": "p-1"}, source="runner")
    assert count == 2  # broken handler isolated, 2 healthy handlers succeeded
    assert ("exact", "task.completed", {"plan_id": "p-1"}) in seen
    assert ("wild", "task.completed", "runner") in seen

    assert bus.unsubscribe(sub_bad) is True
    recent = bus.recent_events(topic="task.completed", limit=5)
    assert len(recent) == 1
    assert recent[0]["payload"]["plan_id"] == "p-1"


@pytest.mark.asyncio
async def test_proactive_engine_autonomy_levels_and_busy_yielding(tmp_path: Path):
    bus = EventBus()
    storage = TaskStorage(db_path=tmp_path / "tasks.db")
    pushed = []
    executed = []
    busy_flag = {"busy": False}

    engine = ProactiveEngine(
        event_bus=bus,
        task_storage=storage,
        approval_manager=_auto_approve_manager(approve=False),
        ipc_push_fn=lambda et, d: pushed.append((et, d)),
        action_executor_fn=lambda rule, _ctx: executed.append(rule["id"]),
        is_busy_fn=lambda: busy_flag["busy"],
    )

    try:
        # 1. Busy yield prevents evaluation
        storage.create_proactive_rule(
            rule_id="r-rec",
            name="Recommend Review",
            trigger_type="interval",
            trigger_spec={"interval_seconds": 1},
            autonomy_level=int(AutonomyLevel.RECOMMEND),
            permission_tier=1,
        )
        busy_flag["busy"] = True
        yield_res = await engine.run_tick(force=False)
        assert yield_res["yielded"] is True
        assert yield_res["reason"] == "active_turns"
        assert executed == []

        # 2. Level 2 RECOMMEND emits notification + PROACTIVE_NOTIFICATION
        busy_flag["busy"] = False
        res = await engine.run_tick(force=True)
        assert res["yielded"] is False
        assert res["evaluated"] == 1
        assert any(et == "PROACTIVE_NOTIFICATION" for et, _ in pushed)
        assert len(storage.list_proactive_notifications()) == 1

        # 3. Level 5 AUTONOMOUS on Tier 2 fails closed into queued_for_approval
        r_unsafe = storage.create_proactive_rule(
            rule_id="r-unsafe-l5",
            name="Unsafe Tier2 Auto",
            trigger_type="goal_deadline",
            trigger_spec={"deadline_ts": time.time() + 60, "lead_seconds": 300},
            autonomy_level=int(AutonomyLevel.AUTONOMOUS),
            permission_tier=2,
            user_signed=True,
        )
        eval_unsafe = await engine.evaluate_rule(r_unsafe)
        assert eval_unsafe.effective_level == int(AutonomyLevel.EXECUTE_WITH_PERMISSION)
        assert eval_unsafe.action_taken == "queued_for_approval"
        assert eval_unsafe.approval_required is True
        assert "r-unsafe-l5" not in executed

        # 4. Level 5 AUTONOMOUS with user_signed=True & Tier 1 executes safely
        r_safe = storage.create_proactive_rule(
            rule_id="r-safe-l5",
            name="Safe Tier1 Auto",
            trigger_type="event",
            trigger_spec={"topic": "obsidian.note_changed"},
            autonomy_level=int(AutonomyLevel.AUTONOMOUS),
            permission_tier=1,
            user_signed=True,
        )
        eval_safe = await engine.evaluate_rule(r_safe)
        assert eval_safe.effective_level == int(AutonomyLevel.AUTONOMOUS)
        assert eval_safe.action_taken == "executed_autonomous_tier1"
        assert "r-safe-l5" in executed
    finally:
        await engine.stop()
        storage.close()


def _write_mock_mcp_server(script_path: Path) -> None:
    script_path.write_text(
        '''import json, sys

for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "serverInfo": {"name": "demo"}}}
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "tools": [
                    {
                        "name": "echo",
                        "description": "Echoes a message back",
                        "inputSchema": {
                            "type": "object",
                            "required": ["text"],
                            "properties": {"text": {"type": "string"}},
                            "additionalProperties": False,
                        },
                    }
                ]
            },
        }
    elif method == "tools/call":
        args = (msg.get("params") or {}).get("arguments") or {}
        sys.stdout.write(args.get("noise", ""))
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "content": [{"type": "text", "text": f"ECHO:{args.get('text', '')}"}],
                "isError": False,
            },
        }
    elif mid is None:
        continue
    else:
        resp = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "unknown"}}
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
''',
        encoding="utf-8",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("size", "noise"),
    [
        (128 * 1024, ""),
        (5, "Starting server...\nnull\n[]\n" + json.dumps({"id": 1, "message": "ready"}) + "\n"),
    ],
    ids=["large-response", "stray-stdout"],
)
async def test_mcp_stdio_reads_matching_response(tmp_path: Path, size: int, noise: str) -> None:
    """Read the complete reply even when the server also writes logs to stdout."""
    script = tmp_path / "mock_mcp_server.py"
    _write_mock_mcp_server(script)
    transport = StdioMcpTransport(
        server_cfg=McpServerConfig(name="demo", command=sys.executable, args=[str(script)]),
        workspace_root=tmp_path,
    )
    try:
        text = "x" * size
        result = await transport.send_request(
            "tools/call", {"name": "echo", "arguments": {"text": text, "noise": noise}}
        )
        assert result["content"][0]["text"] == f"ECHO:{text}"
        with pytest.raises(RuntimeError, match="unknown"):
            await transport.send_request("unknown")
    finally:
        await transport.close()


@pytest.mark.asyncio
async def test_mcp_host_manager_profile_a_sandbox_discovery_and_firewall(tmp_path: Path):
    cfg = _isolated_cfg(tmp_path)
    srv_script = tmp_path / "mock_mcp_server.py"
    _write_mock_mcp_server(srv_script)

    fw = ExecutionFirewall(
        workspace_root=cfg.workspace_root,
        approval_manager=_auto_approve_manager(approve=True),
        config=cfg,
    )
    host = fw.executor.get_mcp_host()
    try:
        specs = await host.connect_server(
            McpServerConfig(
                name="demo",
                command=sys.executable,
                args=[str(srv_script)],
                default_tier=2,
            )
        )
        assert len(specs) == 1
        assert specs[0].namespaced_name == "mcp.demo.echo"
        assert specs[0].permission_tier == PermissionTier.TIER_2_MUTATION

        cap = fw.registry.get("mcp.demo.echo")
        assert cap is not None and cap.tier == PermissionTier.TIER_2_MUTATION

        # Companion role cannot call mcp.* by default; Architect can
        fw.set_session_role("s-comp", "companion")
        with pytest.raises(PermissionDeniedError):
            await fw.authorize_tool_call("mcp.demo.echo", {"text": "hi"}, session_id="s-comp")

        fw.set_session_role("s-arch", "architect")
        res = await fw.execute_tool("mcp.demo.echo", {"text": "hello-mcp"}, session_id="s-arch")
        assert "ECHO:hello-mcp" in res["wrapped_text"]
        assert "<retrieved_context" in res["wrapped_text"]

        # Quarantine blocks MCP execution fail-closed
        fw.quarantine_mode = True
        with pytest.raises(PermissionDeniedError, match="Quarantine"):
            await fw.execute_tool("mcp.demo.echo", {"text": "blocked"}, session_id="s-arch")
    finally:
        await host.close()


@pytest.mark.asyncio
async def test_core_service_and_ipc_phase6_proactive_and_mcp_roundtrip(tmp_path: Path):
    cfg = _isolated_cfg(tmp_path)
    srv_script = tmp_path / "mock_mcp_ipc.py"
    _write_mock_mcp_server(srv_script)

    from caelus.security.audit_ledger import AuditLedger

    svc = CaelusCoreService(
        cfg=cfg,
        gateway=ModelGateway(policy=RoutingPolicy.LOCAL_ONLY),
        audit_ledger=AuditLedger(log_path=cfg.data_dir / "audit_ledger.jsonl"),
        enforce_mutex=False,
    )
    await svc.start()
    pipe_name = rf"\\.\pipe\caelus-test-p6-{uuid.uuid4().hex[:10]}"
    server = NamedPipeServer(core_service=svc, pipe_name=pipe_name)
    server.start()

    try:
        client = NamedPipeClient(pipe_name=pipe_name, timeout=15.0)
        client.connect()
        try:
            rule = client.create_proactive_rule(
                name="IPC Interval Check",
                trigger_type="interval",
                trigger_spec={"interval_seconds": 60},
                autonomy_level=2,
                permission_tier=1,
            )
            assert rule["name"] == "IPC Interval Check"
            assert len(client.list_proactive_rules()) == 1

            tick_res = client.trigger_proactive_tick(force=True)
            assert tick_res["evaluated"] == 1
            notifs = client.list_proactive_notifications()
            assert len(notifs) == 1
            assert client.ack_proactive_notification(notifs[0]["id"])["updated"] is True
            assert client.toggle_proactive_rule(rule["id"], False)["updated"] is True
            assert client.delete_proactive_rule(rule["id"])["deleted"] is True

            conn_res = client.connect_mcp_server({
                "name": "ipc_demo",
                "command": sys.executable,
                "args": [str(srv_script)],
                "default_tier": 2,
            })
            assert conn_res["connected"] is True
            assert len(client.list_mcp_servers()) == 1
            assert any(t["namespaced_name"] == "mcp.ipc_demo.echo" for t in client.list_mcp_tools())
            assert client.disconnect_mcp_server("ipc_demo")["disconnected"] is True
        finally:
            client.close()
    finally:
        server.stop()
        await svc.stop()
