import pytest
from PySide6.QtWidgets import QApplication
from shamu.ui.window import MainWindow, UIBridge, ChatCard


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_ui_bridge_signals(qapp):
    bridge = UIBridge()
    received_chunks = []
    statuses = []

    bridge.chunk_received.connect(lambda text: received_chunks.append(text))
    bridge.status_updated.connect(lambda status: statuses.append(status))

    bridge.chunk_received.emit("Hello world")
    bridge.status_updated.emit("Ready")

    assert received_chunks == ["Hello world"]
    assert statuses == ["Ready"]


def test_main_window_structure(qapp):
    bridge = UIBridge()
    window = MainWindow(bridge=bridge)

    assert "SHAMU" in window.windowTitle()
    assert window.input_field is not None
    assert window.ptt_btn is not None
    assert window.status_pill.text() == "● Ready"

    # Test adding messages
    window.add_user_message("Test user input")
    assert window.chat_layout.count() >= 2  # Stretch + card

    # Test streaming chunk to assistant card
    window._on_chunk("Hello from assistant")
    assert window.current_assistant_card is not None
    assert "Hello from assistant" in window.current_assistant_card.label.text()


def test_chat_card_markdown_rendering(qapp):
    """UX-01: ChatCard renders Markdown formatted text correctly."""
    card = ChatCard("**Bold Title**\n\n- item 1\n- item 2")
    assert card._raw_text == "**Bold Title**\n\n- item 1\n- item 2"

    card.append_text("\n\n```python\nprint(1)\n```")
    assert "print(1)" in card._raw_text
    assert "print(1)" in card.label.text()


def test_window_auto_scroll_range_changed(qapp):
    """UX-02: Auto-scroll tracks bottom on rangeChanged when auto-scroll is enabled."""
    window = MainWindow()
    vsb = window.scroll_area.verticalScrollBar()
    assert window._auto_scroll_enabled is True

    # Simulate rangeChanged with valid scrollbar range
    vsb.setRange(0, 500)
    window._on_scroll_range_changed(0, 500)
    assert vsb.value() == 500

    # User scrolls up -> auto_scroll paused
    window._on_scroll_value_changed(100)
    assert window._auto_scroll_enabled is False

    # New content arrives while user scrolled up -> does not interrupt user reading
    vsb.setRange(0, 600)
    window._on_scroll_range_changed(0, 600)
    assert vsb.value() != 600

    # User scrolls back to bottom -> auto_scroll resumed
    window._on_scroll_value_changed(590)
    assert window._auto_scroll_enabled is True




