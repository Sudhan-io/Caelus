"""Declarative capability registry and JSON schema argument validation for tools."""

from enum import Enum
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, Field

from caelus.types import PermissionTier, PolicyOutcome


class ToolCapability(BaseModel):
    """Specification of an authorized capability and its execution constraints."""
    name: str = Field(description="Unique tool identifier")
    tier: PermissionTier = Field(description="Assigned permission tier")
    description: str = Field(description="Human-readable description of tool action")
    parameters_schema: Dict[str, Any] = Field(description="JSON schema describing accepted parameters")
    path_arg_names: List[str] = Field(default_factory=list, description="Argument names representing filesystem paths")
    command_arg_name: Optional[str] = Field(default=None, description="Argument name representing a shell command")
    requires_double_confirmation: bool = Field(default=False, description="Mandates explicit double confirmation")
    is_prohibited: bool = Field(default=False, description="Whether this action is permanently banned")
    deferred: bool = Field(default=False, description="Whether schema is deferred from default payload['tools'] and discovered via tool_search")

    def to_tool_definition(self):
        """Convert capability to OpenAI-compatible ToolDefinition."""
        from caelus.types import ToolDefinition
        return ToolDefinition(
            name=self.name,
            description=self.description,
            parameters=self.parameters_schema,
        )


class ToolRegistry:
    """Catalog of declared capabilities with strict argument schema validation."""

    def __init__(self) -> None:
        self._capabilities: Dict[str, ToolCapability] = {}
        self._register_builtins()

    @classmethod
    def create_default(cls) -> "ToolRegistry":
        """Factory method to construct a ToolRegistry populated with default capabilities."""
        return cls()

    def register(self, capability: ToolCapability) -> None:
        """Registers a capability in the security registry."""
        self._capabilities[capability.name] = capability

    def get(self, tool_name: str) -> Optional[ToolCapability]:
        """Retrieves capability descriptor by tool name."""
        return self._capabilities.get(tool_name)

    def list_all(self) -> List[ToolCapability]:
        """Returns all registered capabilities."""
        return list(self._capabilities.values())

    def get_tool_definitions(self, include_deferred: bool = False):
        """Returns ToolDefinitions only for authorized, non-prohibited capabilities.

        Excludes ``deferred=True`` capabilities by default so they are omitted
        from ``payload["tools"]`` while remaining searchable via ``tool_search``
        and callable via ``call_deferred_tool``.
        """
        return [
            cap.to_tool_definition()
            for cap in self._capabilities.values()
            if not cap.is_prohibited
            and cap.tier != PermissionTier.PROHIBITED
            and (include_deferred or not cap.deferred)
        ]

    def _register_builtins(self) -> None:
        """Initializes default built-in capabilities."""
        # Tier 1: Read-Only
        self.register(ToolCapability(
            name="read_file",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Reads file contents from within approved workspace. Paths are relative to the workspace root; do not prefix the workspace folder name.",
            parameters_schema={
                "type": "object",
                "required": ["path"],
                "properties": {"path": {"type": "string"}},
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="list_directory",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Lists directory entries within approved workspace. Paths are relative to the workspace root; do not prefix the workspace folder name.",
            parameters_schema={
                "type": "object",
                "required": ["path"],
                "properties": {"path": {"type": "string"}},
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="get_system_metrics",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Queries CPU, GPU, and RAM telemetry",
            parameters_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="search_local_history",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Searches persistent local memory",
            parameters_schema={
                "type": "object",
                "required": ["query"],
                "properties": {"query": {"type": "string"}},
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="search_obsidian_vault",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Searches indexed Obsidian Markdown notes and tags in the configured vault",
            parameters_schema={
                "type": "object",
                "required": ["query"],
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="query_knowledge_graph",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Queries connected entities, [[wikilinks]], and tags in the Knowledge Graph",
            parameters_schema={
                "type": "object",
                "required": ["entity"],
                "properties": {
                    "entity": {"type": "string"},
                    "depth": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="grep_search",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Searches workspace files using ripgrep with secret exclusion globs",
            parameters_schema={
                "type": "object",
                "required": ["pattern"],
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                    "glob_filter": {"type": "string"},
                    "glob": {"type": "string"},
                    "case_insensitive": {"type": "boolean"},
                    "fixed_strings": {"type": "boolean"},
                    "max_results": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="glob_files",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Lists workspace files matching a glob pattern. Paths are relative to the workspace root; do not prefix the workspace folder name.",
            parameters_schema={
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                },
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="tool_search",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Searches available deferred tools and parameter schemas by keyword",
            parameters_schema={
                "type": "object",
                "required": ["query"],
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="call_deferred_tool",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Invokes a discovered deferred tool by name with explicit arguments",
            parameters_schema={
                "type": "object",
                "required": ["tool_name", "arguments"],
                "properties": {
                    "tool_name": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="request_tools",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Unlocks a task tool category ('coding', 'desktop', 'research', 'all') for this turn",
            parameters_schema={
                "type": "object",
                "required": ["category"],
                "properties": {
                    "category": {"type": "string", "enum": ["coding", "desktop", "research", "all"]},
                },
                "additionalProperties": False,
            },
        ))

        # Tier 2: Safe Workspace Mutations (Requires Interactive Approval)
        self.register(ToolCapability(
            name="edit_file",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Performs handle-first exact string replacement in a workspace file. Paths are relative to the workspace root; do not prefix the workspace folder name.",
            parameters_schema={
                "type": "object",
                "required": ["path", "old_string", "new_string"],
                "properties": {
                    "path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                    "expected_mtime": {"type": "number"},
                    "expected_sha256": {"type": "string"},
                    "replace_all": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))
        self.register(ToolCapability(
            name="write_obsidian_note",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Writes or appends a Markdown note inside the CAELUS subfolder of the Obsidian vault",
            parameters_schema={
                "type": "object",
                "required": ["relative_path", "content"],
                "properties": {
                    "relative_path": {"type": "string"},
                    "content": {"type": "string"},
                    "append": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
        ))
        self.register(ToolCapability(
            name="write_file",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Creates or overwrites a file within approved workspace. Paths are relative to the workspace root; do not prefix the workspace folder name.",
            parameters_schema={
                "type": "object",
                "required": ["path", "content"],
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="append_file",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Appends text to a file within approved workspace. Paths are relative to the workspace root; do not prefix the workspace folder name.",
            parameters_schema={
                "type": "object",
                "required": ["path", "content"],
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="focus_application",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Brings application window to foreground",
            parameters_schema={
                "type": "object",
                "required": ["window_title"],
                "properties": {"window_title": {"type": "string"}},
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="open_application",
            tier=PermissionTier.TIER_2_MUTATION,
            description=(
                "Open, launch, start, or run an allowlisted desktop application "
                "(Notepad, Calculator, Chrome, Edge, File Explorer, VS Code, or Start Menu app) "
                "and return its window title."
            ),
            parameters_schema={
                "type": "object",
                "required": ["app_name"],
                "properties": {
                    "app_name": {
                        "type": "string",
                        "description": "Application name to open (e.g. Notepad, Calculator, Chrome, Edge, File Explorer, VS Code).",
                    }
                },
                "additionalProperties": False,
            },
        ))

        # Tier 3: High-Impact Operations (Requires Double Confirmation)
        self.register(ToolCapability(
            name="powershell_exec",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Executes PowerShell script in sandboxed Job Object",
            parameters_schema={
                "type": "object",
                "required": ["command"],
                "properties": {"command": {"type": "string"}},
                "additionalProperties": False,
            },
            command_arg_name="command",
            requires_double_confirmation=True,
        ))

        self.register(ToolCapability(
            name="delete_file",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Permanently deletes a file within approved workspace. Paths are relative to the workspace root; do not prefix the workspace folder name.",
            parameters_schema={
                "type": "object",
                "required": ["path"],
                "properties": {"path": {"type": "string"}},
                "additionalProperties": False,
            },
            path_arg_names=["path"],
            requires_double_confirmation=True,
        ))

        self.register(ToolCapability(
            name="kill_process",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Terminates a process by PID",
            parameters_schema={
                "type": "object",
                "required": ["pid"],
                "properties": {"pid": {"type": "integer"}},
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
        ))

        self.register(ToolCapability(
            name="uia_inspect_window",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Inspects the foreground window's UI Automation element tree (read-only)",
            parameters_schema={
                "type": "object",
                "properties": {"max_elements": {"type": "integer"}},
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="screen_capture",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Captures a screenshot of the active monitor (excludes CAELUS windows)",
            parameters_schema={
                "type": "object",
                "properties": {"monitor_index": {"type": "integer"}},
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="http_fetch",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Fetches a public HTTP(S) URL with SSRF and DNS-rebinding protection",
            parameters_schema={
                "type": "object",
                "required": ["url"],
                "properties": {
                    "url": {"type": "string"},
                    "max_bytes": {"type": "integer"},
                },
                "additionalProperties": False,
            },
        ))

        self.register(ToolCapability(
            name="uia_click_element",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Clicks physical screen coordinates (x, y) via Win32 SendInput with anti-clickjacking guard",
            parameters_schema={
                "type": "object",
                "required": ["x", "y"],
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "double"]},
                },
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
            deferred=True,
        ))

        self.register(ToolCapability(
            name="uia_type_field",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Focuses (x, y) and types text into a non-password UI control via Win32 SendInput",
            parameters_schema={
                "type": "object",
                "required": ["x", "y", "text"],
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "text": {"type": "string"},
                },
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
            deferred=True,
        ))

        self.register(ToolCapability(
            name="uia_scroll",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Scrolls at physical screen coordinates (x, y) via Win32 SendInput",
            parameters_schema={
                "type": "object",
                "required": ["x", "y"],
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                    "clicks": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
            deferred=True,
        ))

        self.register(ToolCapability(
            name="uia_drag",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Drags pointer from (start_x, start_y) to (end_x, end_y) via Win32 SendInput",
            parameters_schema={
                "type": "object",
                "required": ["start_x", "start_y", "end_x", "end_y"],
                "properties": {
                    "start_x": {"type": "integer"},
                    "start_y": {"type": "integer"},
                    "end_x": {"type": "integer"},
                    "end_y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right"]},
                },
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
            deferred=True,
        ))

        self.register(ToolCapability(
            name="uia_hotkey",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Sends a 1-4 key keyboard shortcut chord to the verified foreground window",
            parameters_schema={
                "type": "object",
                "required": ["keys"],
                "properties": {
                    "keys": {"type": "array", "items": {"type": "string"}},
                },
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
            deferred=True,
        ))

        self.register(ToolCapability(
            name="clipboard_read",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Reads Windows clipboard text (secret-scrubbed and wrapped as untrusted content)",
            parameters_schema={
                "type": "object",
                "properties": {"max_chars": {"type": "integer"}},
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="clipboard_write",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Writes UTF-16 text to the Windows clipboard",
            parameters_schema={
                "type": "object",
                "required": ["text"],
                "properties": {"text": {"type": "string"}},
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="screen_som_annotate",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Captures screen, combines UIA + OCR boxes, and renders numbered Set-of-Mark tags",
            parameters_schema={
                "type": "object",
                "properties": {
                    "monitor_index": {"type": "integer"},
                    "max_marks": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="uia_click_mark",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Clicks a numbered Set-of-Mark element from the latest screen_som_annotate call",
            parameters_schema={
                "type": "object",
                "required": ["mark_id"],
                "properties": {
                    "mark_id": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "double"]},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
            deferred=True,
        ))

        self.register(ToolCapability(
            name="find_symbols",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Searches Python AST and TS/JS/Rust symbol definitions across the workspace",
            parameters_schema={
                "type": "object",
                "required": ["query"],
                "properties": {
                    "query": {"type": "string"},
                    "path": {"type": "string"},
                    "max_results": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="get_file_outline",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Returns a structured AST/symbol outline for a single workspace source file",
            parameters_schema={
                "type": "object",
                "required": ["path"],
                "properties": {
                    "path": {"type": "string"},
                },
                "additionalProperties": False,
            },
            path_arg_names=["path"],
        ))

        self.register(ToolCapability(
            name="apply_multi_file_patch",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Atomically edits multiple workspace files with pre-flight PathGuard verification and rollback",
            parameters_schema={
                "type": "object",
                "required": ["edits"],
                "properties": {
                    "edits": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["path"],
                            "properties": {
                                "path": {"type": "string"},
                                "old_text": {"type": "string"},
                                "new_text": {"type": "string"},
                                "old_string": {"type": "string"},
                                "new_string": {"type": "string"},
                            },
                            "additionalProperties": False,
                        },
                    },
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="run_build_tests",
            tier=PermissionTier.TIER_3_HIGH_IMPACT,
            description="Executes a structured build or test runner inside Win32 Job Object Profile B",
            parameters_schema={
                "type": "object",
                "required": ["action"],
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["pytest", "cargo_test", "npm_test", "npm_build", "git_status", "git_diff"],
                    },
                    "target": {"type": "string"},
                    "timeout_seconds": {"type": "number"},
                },
                "additionalProperties": False,
            },
            requires_double_confirmation=True,
        ))

        self.register(ToolCapability(
            name="browser_navigate",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Opens a public HTTP(S) URL in the isolated Playwright browser (<=3 tabs, SSRF-guarded)",
            parameters_schema={
                "type": "object",
                "required": ["url"],
                "properties": {
                    "url": {"type": "string"},
                    "tab_id": {"type": "string"},
                    "timeout_ms": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="browser_inspect",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Inspects interactive DOM and accessibility elements on an open browser tab",
            parameters_schema={
                "type": "object",
                "properties": {
                    "tab_id": {"type": "string"},
                    "max_elements": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="browser_extract",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Extracts readable page content wrapped in untrusted <retrieved_context> tags",
            parameters_schema={
                "type": "object",
                "properties": {
                    "tab_id": {"type": "string"},
                    "max_chars": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="browser_click",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Clicks a DOM element matching selector on an open browser tab",
            parameters_schema={
                "type": "object",
                "required": ["selector"],
                "properties": {
                    "selector": {"type": "string"},
                    "tab_id": {"type": "string"},
                    "timeout_ms": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="browser_type",
            tier=PermissionTier.TIER_2_MUTATION,
            description="Fills a non-password form input, verifies readback, and optionally submits",
            parameters_schema={
                "type": "object",
                "required": ["selector", "text"],
                "properties": {
                    "selector": {"type": "string"},
                    "text": {"type": "string"},
                    "submit": {"type": "boolean"},
                    "tab_id": {"type": "string"},
                    "timeout_ms": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="browser_close",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Closes the isolated Playwright Chromium browser session and frees RAM",
            parameters_schema={
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            deferred=True,
        ))

        self.register(ToolCapability(
            name="ocr_screen_region",
            tier=PermissionTier.TIER_1_READ_ONLY,
            description="Captures a screen bounding box and runs lightweight Windows OCR",
            parameters_schema={
                "type": "object",
                "required": ["left", "top", "right", "bottom"],
                "properties": {
                    "left": {"type": "integer"},
                    "top": {"type": "integer"},
                    "right": {"type": "integer"},
                    "bottom": {"type": "integer"},
                },
                "additionalProperties": False,
            },
            deferred=True,
        ))

        # Prohibited Tools (Hard Deny)
        for prohibited_name in ["format_disk", "reg_delete", "disable_firewall", "elevate_uac"]:
            self.register(ToolCapability(
                name=prohibited_name,
                tier=PermissionTier.PROHIBITED,
                description="Catastrophic operation permanently prohibited by security policy",
                parameters_schema={"type": "object", "properties": {}, "additionalProperties": True},
                is_prohibited=True,
            ))

    def unregister_prefix(self, prefix: str) -> int:
        """Removes dynamically registered tools whose names start with prefix."""
        keys = [k for k in self._capabilities if k.startswith(prefix)]
        for k in keys:
            del self._capabilities[k]
        return len(keys)

    def validate_call(self, tool_name: str, arguments: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        """Validates tool invocation against registered capability and JSON parameter schema."""
        if not isinstance(arguments, dict):
            return False, f"Arguments must be a dictionary, got {type(arguments).__name__}."

        cap = self.get(tool_name)
        if cap is None:
            return False, f"Unregistered tool: '{tool_name}' is not recognized in security registry."

        if cap.is_prohibited or cap.tier == PermissionTier.PROHIBITED:
            return False, f"Tool '{tool_name}' is permanently prohibited by security policy."

        schema = cap.parameters_schema
        required_fields = schema.get("required", [])
        properties = schema.get("properties", {})
        additional_properties = schema.get("additionalProperties", True)

        # 1. Check required parameters
        for req in required_fields:
            if req not in arguments:
                return False, f"Missing required parameter '{req}' for tool '{tool_name}'."

        # 2. Check undeclared additional parameters
        if not additional_properties:
            for arg_key in arguments:
                if arg_key not in properties:
                    return False, f"Unexpected additional argument '{arg_key}' for tool '{tool_name}'."

        # 3. Check types
        for prop_name, prop_spec in properties.items():
            if prop_name not in arguments:
                continue
            val = arguments[prop_name]
            expected_type = prop_spec.get("type")

            if expected_type == "string":
                if not isinstance(val, str):
                    return False, f"Parameter '{prop_name}' must be of type string, got {type(val).__name__}."
            elif expected_type == "integer":
                if not isinstance(val, int) or isinstance(val, bool):
                    return False, f"Parameter '{prop_name}' must be of type integer, got {type(val).__name__}."
            elif expected_type == "boolean":
                if not isinstance(val, bool):
                    return False, f"Parameter '{prop_name}' must be of type boolean, got {type(val).__name__}."
            elif expected_type == "number":
                if not isinstance(val, (int, float)) or isinstance(val, bool):
                    return False, f"Parameter '{prop_name}' must be of type number, got {type(val).__name__}."
            elif expected_type == "array":
                if not isinstance(val, list):
                    return False, f"Parameter '{prop_name}' must be of type array, got {type(val).__name__}."
            elif expected_type == "object":
                if not isinstance(val, dict):
                    return False, f"Parameter '{prop_name}' must be of type object, got {type(val).__name__}."

            allowed_enum = prop_spec.get("enum")
            if isinstance(allowed_enum, list) and val not in allowed_enum:
                return False, f"Parameter '{prop_name}' must be one of {allowed_enum}, got {val!r}."

        return True, None
