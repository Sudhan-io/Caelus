"""Offline validation tests for .github/workflows/ci.yml."""

from __future__ import annotations

from pathlib import Path
from typing import Any

WORKFLOW_PATH = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"


def _parse_scalar(raw: str) -> Any:
    val = raw.strip()
    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
        return val[1:-1]
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        return [_parse_scalar(item) for item in inner.split(",")] if inner else []
    return val


def _fallback_yaml_load(text: str) -> dict[str, Any]:
    """Minimal indentation-based YAML subset parser used when PyYAML is absent."""
    root: dict[str, Any] = {}
    stack: list[tuple[int, Any]] = [(-1, root)]
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        indent = len(line) - len(line.lstrip(" "))
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]

        if stripped.startswith("- "):
            item_text = stripped[2:].strip()
            if isinstance(parent, list):
                if ":" in item_text and not item_text.startswith(("'", '"')):
                    k, v = item_text.split(":", 1)
                    entry: dict[str, Any] = {k.strip(): _parse_scalar(v) if v.strip() else {}}
                    parent.append(entry)
                    stack.append((indent, entry))
                else:
                    parent.append(_parse_scalar(item_text))
            i += 1
            continue

        if ":" not in stripped:
            raise ValueError(f"Invalid YAML line {i + 1}: {line}")
        key, rest = stripped.split(":", 1)
        key = key.strip()
        val_str = rest.strip()

        if val_str == "|":
            block_indent = None
            block_lines: list[str] = []
            i += 1
            while i < len(lines):
                nxt = lines[i]
                if not nxt.strip():
                    block_lines.append("")
                    i += 1
                    continue
                nxt_indent = len(nxt) - len(nxt.lstrip(" "))
                if nxt_indent <= indent:
                    break
                if block_indent is None:
                    block_indent = nxt_indent
                block_lines.append(nxt[block_indent:])
                i += 1
            parent[key] = "\n".join(block_lines)
            continue

        if not val_str:
            j = i + 1
            next_is_list = False
            while j < len(lines):
                nxt = lines[j].strip()
                if nxt and not nxt.startswith("#"):
                    next_is_list = nxt.startswith("- ")
                    break
                j += 1
            container: Any = [] if next_is_list else {}
            parent[key] = container
            stack.append((indent, container))
        else:
            parent[key] = _parse_scalar(val_str)
        i += 1
    return root


def _load_workflow() -> dict[str, Any]:
    assert WORKFLOW_PATH.is_file(), f"Missing workflow file: {WORKFLOW_PATH}"
    raw = WORKFLOW_PATH.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore[import-untyped]

        data = yaml.safe_load(raw)
    except ImportError:
        data = _fallback_yaml_load(raw)
    assert isinstance(data, dict), "Workflow root must be a YAML mapping"
    return data


def _job_run_commands(job: dict[str, Any]) -> str:
    steps = job.get("steps", [])
    assert isinstance(steps, list)
    return "\n".join(str(step.get("run", "")) for step in steps if isinstance(step, dict))


def test_ci_workflow_exists_and_parses() -> None:
    data = _load_workflow()
    assert data.get("name") == "CI"
    assert isinstance(data.get("jobs"), dict)


def test_ci_workflow_triggers_are_fork_safe() -> None:
    data = _load_workflow()
    # PyYAML 1.1 loads bare `on:` as boolean True.
    triggers = data.get("on", data.get(True))
    assert isinstance(triggers, dict), "Workflow 'on' section must be a mapping"
    assert "pull_request_target" not in triggers
    for event in ("push", "pull_request"):
        assert event in triggers, f"Missing trigger: {event}"
        branches = triggers[event].get("branches", [])
        assert "main" in branches, f"{event} trigger must target main"


def test_ci_workflow_permissions_and_concurrency() -> None:
    data = _load_workflow()
    assert data.get("permissions") == {"contents": "read"}
    concurrency = data.get("concurrency")
    assert isinstance(concurrency, dict)
    assert concurrency.get("cancel-in-progress") is True
    assert concurrency.get("group")


def test_ci_workflow_jobs_and_commands() -> None:
    data = _load_workflow()
    jobs = data["jobs"]
    expected_jobs = ("desktop-frontend", "desktop-rust", "python-tests")
    for name in expected_jobs:
        assert name in jobs, f"Missing job: {name}"
        assert jobs[name].get("runs-on") == "windows-latest"

    frontend_steps = jobs["desktop-frontend"]["steps"]
    node_steps = [
        s for s in frontend_steps if isinstance(s, dict) and str(s.get("uses", "")).startswith("actions/setup-node@")
    ]
    assert len(node_steps) == 1
    assert str(node_steps[0].get("with", {}).get("node-version")) == "24"

    frontend_runs = _job_run_commands(jobs["desktop-frontend"])
    assert "npm --prefix desktop run build" in frontend_runs
    assert "npm --prefix desktop test" in frontend_runs

    rust_runs = _job_run_commands(jobs["desktop-rust"])
    assert "cargo test --manifest-path desktop/src-tauri/Cargo.toml" in rust_runs

    python_runs = _job_run_commands(jobs["python-tests"])
    assert "pytest" in python_runs
