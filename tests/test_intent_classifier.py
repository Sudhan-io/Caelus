from caelus.security.firewall import _INTENT_TOOL_SETS, classify_tool_intent


def test_intent_classifier_word_boundary_filename_and_placeholders():
    # Filename token -> coding (never hijacked by 'note' in 'notes.txt')
    intent_notes = classify_tool_intent("make notes.txt that says hi", role_id="architect")
    assert intent_notes == "coding"
    assert "write_file" in _INTENT_TOOL_SETS[intent_notes]

    # Pronouns/placeholders after open/launch/start/close must NOT unlock desktop
    for ph in ("open it", "launch this", "start that", "close them", "open one", "launch something"):
        assert classify_tool_intent(ph, role_id="companion") != "desktop"

    # Real app names still unlock desktop
    assert classify_tool_intent("open notepad", role_id="architect") == "desktop"
    assert classify_tool_intent("launch calc", role_id="architect") == "desktop"


def test_all_tool_sets_are_additive():
    required = {"read_file", "write_file", "list_directory", "glob_files", "request_tools"}
    for name, tool_set in _INTENT_TOOL_SETS.items():
        assert required.issubset(tool_set), f"Tool set '{name}' missing additive base tools"
