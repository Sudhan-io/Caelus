"""Scoped MCP (Model Context Protocol) stdio Host Manager sandboxed in Profile A."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Protocol

from caelus import __version__
from caelus.config import McpServerConfig
from caelus.protocols import PermissionDeniedError
from caelus.security.injection_guard import InjectionClassifier
from caelus.security.process_guard import WindowsProcessGuard
from caelus.security.tool_registry import ToolCapability, ToolRegistry
from caelus.types import JobProfile, PermissionTier

logger = logging.getLogger(__name__)

# Allow large tool results while bounding each line like a Caelus IPC frame.
_MAX_RESPONSE_LINE_BYTES = 16 * 1024 * 1024


class McpTransport(Protocol):
    """Abstract JSON-RPC 2.0 transport for MCP stdio servers."""

    async def send_request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        ...

    async def send_notification(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        ...

    async def close(self) -> None:
        ...


@dataclass(slots=True)
class McpToolSpec:
    """Discovered tool exposed by a connected MCP server."""

    server_name: str
    tool_name: str
    namespaced_name: str
    description: str
    input_schema: Dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}, "additionalProperties": True})
    permission_tier: PermissionTier = PermissionTier.TIER_2_MUTATION

    def to_dict(self) -> Dict[str, Any]:
        return {
            "server_name": self.server_name,
            "tool_name": self.tool_name,
            "namespaced_name": self.namespaced_name,
            "description": self.description,
            "input_schema": dict(self.input_schema),
            "permission_tier": self.permission_tier.canonical().value,
        }


class StdioMcpTransport:
    """Newline-delimited JSON-RPC 2.0 stdio transport running inside a Profile A Win32 Job Object."""

    def __init__(
        self,
        *,
        server_cfg: McpServerConfig,
        workspace_root: Path,
        timeout_s: float = 30.0,
    ) -> None:
        self.server_cfg = server_cfg
        self.workspace_root = Path(workspace_root).resolve()
        self.timeout_s = max(1.0, float(timeout_s))
        self._guard = WindowsProcessGuard(
            profile=JobProfile.PROFILE_A_TOOL,
            workspace_root=self.workspace_root,
        )
        self._job_handle: Optional[int] = None
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._next_id = 1
        self._io_lock = asyncio.Lock()

    async def start(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return

        resolved_exe = self._guard.resolve_and_validate_executable(self.server_cfg.command)
        sanitized_env = self._guard.build_sanitized_env(self.server_cfg.env)

        creationflags = 0
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

        cwd_path = Path(self.workspace_root).resolve()
        if not cwd_path.is_dir():
            raise FileNotFoundError(f"MCP server '{self.server_cfg.name}' workspace directory does not exist: '{cwd_path}'")

        self._proc = await asyncio.create_subprocess_exec(
            str(resolved_exe),
            *[str(a) for a in self.server_cfg.args],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=_MAX_RESPONSE_LINE_BYTES,
            cwd=str(cwd_path),
            env=sanitized_env,
            creationflags=creationflags,
        )

        if sys.platform == "win32" and self._proc.pid:
            try:
                self._job_handle = self._guard.init_job_object(JobProfile.PROFILE_A_TOOL)
                assigned = self._guard._assign_process_to_job(self._job_handle, self._proc.pid)
                if not assigned:
                    await self.close()
                    raise PermissionDeniedError(
                        f"Failed to assign MCP server '{self.server_cfg.name}' (PID {self._proc.pid}) to Profile A Job Object."
                    )
            except PermissionDeniedError:
                raise
            except Exception as exc:
                await self.close()
                raise PermissionDeniedError(
                    f"Failed to enforce Profile A sandbox for MCP server '{self.server_cfg.name}': {exc}"
                ) from exc

    async def send_notification(self, method: str, params: Optional[Dict[str, Any]] = None) -> None:
        await self.start()
        assert self._proc is not None and self._proc.stdin is not None
        payload = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            payload["params"] = params
        line = (json.dumps(payload) + "\n").encode("utf-8")
        async with self._io_lock:
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

    async def send_request(self, method: str, params: Optional[Dict[str, Any]] = None) -> Any:
        await self.start()
        assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
        async with self._io_lock:
            req_id = self._next_id
            self._next_id += 1
            payload: Dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
            if params is not None:
                payload["params"] = params
            line = (json.dumps(payload) + "\n").encode("utf-8")
            self._proc.stdin.write(line)
            await self._proc.stdin.drain()

            deadline = asyncio.get_running_loop().time() + self.timeout_s
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(f"MCP server '{self.server_cfg.name}' timed out on '{method}'.")
                try:
                    raw = await asyncio.wait_for(self._proc.stdout.readline(), timeout=remaining)
                except ValueError as exc:
                    # readline may have discarded only part of the oversized line.
                    await self.close()
                    raise RuntimeError(
                        f"MCP server '{self.server_cfg.name}' exceeded the {_MAX_RESPONSE_LINE_BYTES}-byte line limit."
                    ) from exc
                if not raw:
                    raise RuntimeError(f"MCP server '{self.server_cfg.name}' closed stdout unexpectedly.")
                text = raw.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if not isinstance(msg, dict) or msg.get("id") != req_id:
                    continue
                if "error" in msg and msg["error"] is not None:
                    raise RuntimeError(f"MCP error on '{method}': {msg['error']}")
                if "result" in msg:
                    return msg["result"]

    async def close(self) -> None:
        if self._proc is not None:
            if self._proc.returncode is None:
                try:
                    self._proc.terminate()
                    await asyncio.wait_for(self._proc.wait(), timeout=2.0)
                except Exception:
                    try:
                        self._proc.kill()
                    except Exception:
                        pass
            self._proc = None
        if self._guard is not None:
            try:
                self._guard.close()
            except Exception:
                pass
        self._job_handle = None


class McpServerConnection:
    """Manages lifecycle, capability discovery, and tool calls for one MCP server."""

    def __init__(
        self,
        *,
        config: McpServerConfig,
        workspace_root: Path,
        transport: Optional[McpTransport] = None,
        timeout_s: float = 30.0,
    ) -> None:
        self.config = config
        self.workspace_root = Path(workspace_root).resolve()
        self.transport: McpTransport = transport or StdioMcpTransport(
            server_cfg=config,
            workspace_root=self.workspace_root,
            timeout_s=timeout_s,
        )
        self.connected = False
        self.tools: List[McpToolSpec] = []
        self.server_info: Dict[str, Any] = {}

    async def connect(self) -> List[McpToolSpec]:
        init_result = await self.transport.send_request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "caelus", "version": __version__},
            },
        )
        self.server_info = dict(init_result or {}) if isinstance(init_result, dict) else {}
        await self.transport.send_notification("notifications/initialized", {})

        list_result = await self.transport.send_request("tools/list", {})
        raw_tools = (list_result or {}).get("tools", []) if isinstance(list_result, dict) else []

        tier_val = max(2, min(4, int(self.config.default_tier)))
        tier_map = {
            2: PermissionTier.TIER_2_MUTATION,
            3: PermissionTier.TIER_3_HIGH_IMPACT,
            4: PermissionTier.PROHIBITED,
        }
        tier = tier_map.get(tier_val, PermissionTier.TIER_2_MUTATION)
        allowed_set = set(self.config.allowed_tools) if self.config.allowed_tools is not None else None

        discovered: List[McpToolSpec] = []
        for item in raw_tools:
            if not isinstance(item, dict):
                continue
            tname = str(item.get("name") or "").strip()
            if not tname:
                continue
            if allowed_set is not None and tname not in allowed_set:
                continue
            schema = item.get("inputSchema") or {"type": "object", "properties": {}, "additionalProperties": True}
            if not isinstance(schema, dict):
                schema = {"type": "object", "properties": {}, "additionalProperties": True}
            discovered.append(
                McpToolSpec(
                    server_name=self.config.name,
                    tool_name=tname,
                    namespaced_name=f"mcp.{self.config.name}.{tname}",
                    description=str(item.get("description") or f"MCP tool {tname} on {self.config.name}"),
                    input_schema=schema,
                    permission_tier=tier,
                )
            )

        self.tools = discovered
        self.connected = True
        return list(self.tools)

    async def call_tool(self, tool_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if not self.connected:
            raise RuntimeError(f"MCP server '{self.config.name}' is not connected.")
        res = await self.transport.send_request(
            "tools/call",
            {"name": tool_name, "arguments": dict(arguments or {})},
        )
        return dict(res) if isinstance(res, dict) else {"result": res}

    async def close(self) -> None:
        self.connected = False
        await self.transport.close()


class McpHostManager:
    """Scoped MCP Host coordinating sandboxed stdio servers and ToolRegistry registration."""

    def __init__(
        self,
        *,
        workspace_root: Path,
        tool_registry: Optional[ToolRegistry] = None,
        transport_factory: Optional[Callable[[McpServerConfig], McpTransport]] = None,
        injection_classifier: Optional[InjectionClassifier] = None,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.tool_registry = tool_registry
        self.transport_factory = transport_factory
        self.injection_classifier = injection_classifier or InjectionClassifier()
        self._connections: Dict[str, McpServerConnection] = {}
        self._tool_index: Dict[str, McpToolSpec] = {}

    async def connect_server(self, server_cfg: McpServerConfig) -> List[McpToolSpec]:
        if server_cfg.name in self._connections:
            await self.disconnect_server(server_cfg.name)

        transport = self.transport_factory(server_cfg) if self.transport_factory is not None else None
        conn = McpServerConnection(
            config=server_cfg,
            workspace_root=self.workspace_root,
            transport=transport,
        )
        specs = await conn.connect()
        self._connections[server_cfg.name] = conn
        for spec in specs:
            self._tool_index[spec.namespaced_name] = spec

        if self.tool_registry is not None:
            self.register_server_tools(server_cfg.name, self.tool_registry)
        return specs

    def register_server_tools(self, server_name: str, registry: ToolRegistry) -> int:
        prefix = f"mcp.{server_name}."
        registry.unregister_prefix(prefix)
        count = 0
        for spec in self._tool_index.values():
            if spec.server_name != server_name:
                continue
            registry.register(
                ToolCapability(
                    name=spec.namespaced_name,
                    tier=spec.permission_tier,
                    description=f"[MCP:{spec.server_name}] {spec.description}",
                    parameters_schema=spec.input_schema,
                    requires_double_confirmation=(
                        spec.permission_tier in (PermissionTier.TIER_3_HIGH_IMPACT, PermissionTier.PROHIBITED)
                    ),
                )
            )
            count += 1
        return count

    async def disconnect_server(self, server_name: str) -> bool:
        conn = self._connections.pop(server_name, None)
        prefix = f"mcp.{server_name}."
        for k in [key for key in self._tool_index if key.startswith(prefix)]:
            del self._tool_index[k]
        if self.tool_registry is not None:
            self.tool_registry.unregister_prefix(prefix)
        if conn is not None:
            await conn.close()
            return True
        return False

    async def call_tool(self, namespaced_name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        spec = self._tool_index.get(namespaced_name)
        if spec is None:
            raise PermissionDeniedError(f"Unknown or disconnected MCP tool: '{namespaced_name}'.")
        conn = self._connections.get(spec.server_name)
        if conn is None or not conn.connected:
            raise PermissionDeniedError(f"MCP server '{spec.server_name}' is not connected.")

        raw = await conn.call_tool(spec.tool_name, arguments)
        # Wrap text content through InjectionClassifier untrusted isolation
        text_parts: List[str] = []
        content = raw.get("content")
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text_parts.append(str(item.get("text") or ""))
        if not text_parts and "result" in raw:
            text_parts.append(str(raw["result"]))

        joined = "\n".join(p for p in text_parts if p)
        scan = self.injection_classifier.scan(joined) if joined else None
        wrapped = (
            self.injection_classifier.wrap_untrusted_content(joined, source=namespaced_name)
            if joined
            else ""
        )
        return {
            "server": spec.server_name,
            "tool": spec.tool_name,
            "namespaced_name": namespaced_name,
            "is_error": bool(raw.get("isError", False)),
            "wrapped_text": wrapped,
            "injection_risk": scan.risk_level.value if scan else "none",
            "raw": raw,
        }

    def list_servers(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for name, conn in self._connections.items():
            out.append({
                "name": name,
                "command": conn.config.command,
                "args": list(conn.config.args),
                "connected": conn.connected,
                "default_tier": conn.config.default_tier,
                "tool_count": len(conn.tools),
                "tools": [t.namespaced_name for t in conn.tools],
            })
        return out

    def list_tools(self) -> List[Dict[str, Any]]:
        return [spec.to_dict() for spec in self._tool_index.values()]

    async def close(self) -> None:
        for name in list(self._connections.keys()):
            await self.disconnect_server(name)
