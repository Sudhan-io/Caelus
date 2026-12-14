from pathlib import Path

from caelus.security.firewall import ExecutionFirewall, _INTENT_TOOL_SETS


def test_vault_and_grep_descriptions_and_tool_sets():
    fw = ExecutionFirewall(workspace_root=Path.cwd())
    obs_cap = fw.registry.get("search_obsidian_vault")
    grep_cap = fw.registry.get("grep_search")
    assert obs_cap is not None
    assert grep_cap is not None
    assert obs_cap.description == "notes and knowledge in the user's Obsidian vault"
    assert grep_cap.description == "text search in workspace code files, NOT for notes or knowledge"
    assert "search_obsidian_vault" in _INTENT_TOOL_SETS["research"]
    assert "search_obsidian_vault" in _INTENT_TOOL_SETS["default"]
