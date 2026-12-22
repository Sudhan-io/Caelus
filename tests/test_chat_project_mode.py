"""Unit tests for Pass #6A: Chat vs. Project mode and set_workspace_root()."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService, _PROJECT_ONLY_TOOLS
from caelus.gateway.router import RoutingPolicy
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatChunk, ChatMessage, Role


class _CapturingGateway:
    policy = RoutingPolicy.LOCAL_ONLY

    def __init__(self) -> None:
        self.calls: List[Dict[str, Any]] = []
        self.ollama = None
        self.openrouter = None
        self.last_cloud_fallback_reason = None

    def classify_task_tier(self, prompt: str, role_id: str | None = None) -> str:
        return "local"

    async def stream_chat(self, messages: List[ChatMessage], tools: Any = None, **kwargs: Any):
        self.calls.append({"messages": list(messages), "tools": list(tools or [])})
        yield ChatChunk(text_delta="ok", model="mock-local", finish_reason="stop")


def _build_service(tmp_path: Path) -> tuple[CaelusCoreService, _CapturingGateway, Path]:
    init_ws = tmp_path / "initial_ws"
    init_ws.mkdir(parents=True, exist_ok=True)
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    cfg = CaelusConfig(
        data_dir=data_dir,
        workspace_root=init_ws,
        gateway_policy="local_only",
        enable_tools_in_chat=True,
    )
    fw = ExecutionFirewall(workspace_root=init_ws)
    gw = _CapturingGateway()
    svc = CaelusCoreService(
        cfg=cfg,
        gateway=gw,
        firewall=fw,
        audit_ledger=fw.audit_ledger,
        memory_store=None,
        enforce_mutex=False,
        safe_mode=True,
    )
    svc._running = True
    return svc, gw, init_ws


def _tool_names(tools: List[Any]) -> set[str]:
    names: set[str] = set()
    for t in tools:
        if isinstance(t, dict):
            fn = t.get("function") if isinstance(t.get("function"), dict) else {}
            n = t.get("name") or fn.get("name") or ""
        else:
            n = getattr(t, "name", "")
        if n:
            names.add(str(n))
    return names


def _system_prompt(messages: List[ChatMessage]) -> str:
    for m in messages:
        if m.role == Role.SYSTEM:
            return str(m.content or "")
    return ""


def test_set_workspace_root_updates_config_and_guards(tmp_path: Path) -> None:
    svc, _gw, _init_ws = _build_service(tmp_path)
    proj_dir = tmp_path / "my_project"
    proj_dir.mkdir()

    res = svc.set_workspace_root(str(proj_dir))

    assert res["workspace_root"] == str(proj_dir.resolve())
    assert svc.cfg.workspace_root == proj_dir.resolve()
    assert svc.firewall.workspace_root == proj_dir.resolve()
    assert svc.firewall.path_guard.is_safe_path(str(proj_dir / "a.txt")) is True

    with pytest.raises(ValueError):
        svc.set_workspace_root(str(tmp_path / "does_not_exist"))


@pytest.mark.asyncio
async def test_dispatch_turn_general_chat_mode_strips_project_tools(tmp_path: Path) -> None:
    svc, gw, _init_ws = _build_service(tmp_path)

    _events = [
        ev
        async for ev in svc.dispatch_turn(
            prompt="create a file hello.py",
            session_id="s-chat",
            role_id="architect",
            chat_mode="chat",
        )
    ]

    assert len(gw.calls) == 1
    names = _tool_names(gw.calls[0]["tools"])
    assert names.isdisjoint(_PROJECT_ONLY_TOOLS), f"Unexpected project tools leaked: {names & _PROJECT_ONLY_TOOLS}"
    assert "General Conversation Chat" in _system_prompt(gw.calls[0]["messages"])


@pytest.mark.asyncio
async def test_dispatch_turn_project_mode_switches_workspace_and_allows_tools(tmp_path: Path) -> None:
    svc, gw, _init_ws = _build_service(tmp_path)
    proj_dir = tmp_path / "my_project"
    proj_dir.mkdir()

    _events = [
        ev
        async for ev in svc.dispatch_turn(
            prompt="list the files in this directory",
            session_id="s-proj",
            role_id="architect",
            chat_mode="project",
            workspace_root=str(proj_dir),
        )
    ]

    assert svc.cfg.workspace_root == proj_dir.resolve()
    assert len(gw.calls) == 1
    names = _tool_names(gw.calls[0]["tools"])
    assert "list_directory" in names
    assert str(proj_dir.resolve()) in _system_prompt(gw.calls[0]["messages"])
