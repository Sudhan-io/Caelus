"""Unit tests for classify_tool_intent and dynamic tool sets in firewall.py."""

from __future__ import annotations

from caelus.security.firewall import (
    ExecutionFirewall,
    ToolRegistry,
    classify_tool_intent,
)


def test_research_intent_omits_glob_and_list_directory_without_path() -> None:
    intent = classify_tool_intent("Search my Obsidian vault for Project Apollo and tell me what it says.")
    assert intent == "research"
    fw = ExecutionFirewall(registry=ToolRegistry.create_default())
    names = {d.name for d in fw.get_tool_definitions(task_intent=intent)}
    assert "search_obsidian_vault" in names
    assert "read_file" in names
    assert "write_file" in names
    assert "request_tools" in names
    assert "glob_files" not in names
    assert "list_directory" not in names


def test_research_intent_includes_glob_and_list_directory_with_folder_or_path() -> None:
    intent = classify_tool_intent("Search the notes folder in my Obsidian vault for Apollo")
    assert intent == "research_files"
    fw = ExecutionFirewall(registry=ToolRegistry.create_default())
    names = {d.name for d in fw.get_tool_definitions(task_intent=intent)}
    assert "glob_files" in names
    assert "list_directory" in names
    assert "search_obsidian_vault" in names
    assert "read_file" in names
    assert "write_file" in names


def test_filename_message_keeps_write_file_available() -> None:
    intent = classify_tool_intent("make notes.txt that says hi")
    assert intent == "coding"
    fw = ExecutionFirewall(registry=ToolRegistry.create_default())
    names = {d.name for d in fw.get_tool_definitions(task_intent=intent)}
    assert "write_file" in names
    assert "read_file" in names


def test_open_pronoun_does_not_unlock_desktop() -> None:
    assert classify_tool_intent("open it") == "default"
    assert classify_tool_intent("open notepad") == "desktop"
