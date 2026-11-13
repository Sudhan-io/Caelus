import asyncio
import pytest
from PySide6.QtWidgets import QApplication
from shamu.app import ShamuApp
from shamu.security.approval_manager import ApprovalRequest
from shamu.security.tool_registry import PermissionTier


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_shamu_app_initialization(qapp, monkeypatch):
    # Prevent starting real native Windows hotkey hook during CI unit test
    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()
    assert app.window is not None
    assert app.tray is not None
    assert app.gateway is not None
    assert app.firewall is not None
    assert app.worker is not None

    # Test toggling window
    app.window.hide()
    assert not app.window.isVisible()
    app.toggle_window()
    assert app.window.isVisible()

    app.quit()


def test_voice_transcription_displays_in_window(qapp, monkeypatch):
    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()
    initial_count = app.window.chat_layout.count()

    # Emitting user_message_sent (as voice pipeline does) should add user card to window
    app.bridge.user_message_sent.emit("Hello from voice pipeline")

    assert app.window.chat_layout.count() == initial_count + 1
    card = app.window.chat_layout.itemAt(initial_count - 1).widget()
    assert card._raw_text == "Hello from voice pipeline"

    # Typing a message and sending does not duplicate
    app.window.input_field.setText("Typed input")
    app.window._on_send()
    assert app.window.chat_layout.count() == initial_count + 2
    typed_card = app.window.chat_layout.itemAt(initial_count).widget()
    assert typed_card._raw_text == "Typed input"

    app.quit()


def test_approval_modal_slot_approves(qapp, monkeypatch):
    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()

    # Mock ApprovalModal to simulate user approval
    def fake_exec(modal_self):
        modal_self.approved = True
        modal_self.double_confirmed = True
        return 1

    monkeypatch.setattr("shamu.app.ApprovalModal.exec", fake_exec)

    req = ApprovalRequest(
        request_id="test-req-1",
        tool_name="shell_execute",
        arguments={"cmd": "dir"},
        canonical_argument_hash="",
        tier=PermissionTier.TIER_3_HIGH_IMPACT,
        reason="Requires double confirmation",
        requires_double_confirmation=True,
    )

    loop = asyncio.new_event_loop()
    fut = loop.create_future()

    app.bridge.approval_requested.emit(req, fut)
    qapp.processEvents()

    assert fut.done()
    resp = fut.result()
    assert resp.approved is True
    assert resp.double_confirmed is True
    assert resp.request_id == "test-req-1"

    loop.close()
    app.quit()





def test_approval_modal_slot_handles_exception(qapp, monkeypatch):
    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()

    def fake_init(modal_self, *args, **kwargs):
        raise RuntimeError("Failed to create modal window")

    monkeypatch.setattr("shamu.app.ApprovalModal.__init__", fake_init)

    req = ApprovalRequest(
        request_id="test-req-err",
        tool_name="delete_database",
        arguments={},
        canonical_argument_hash="",
        tier=PermissionTier.TIER_3_HIGH_IMPACT,
    )

    loop = asyncio.new_event_loop()
    fut = loop.create_future()

    app.bridge.approval_requested.emit(req, fut)
    qapp.processEvents()

    assert fut.done()
    resp = fut.result()
    assert resp.approved is False
    assert "Modal display error" in resp.reason

    loop.close()
    app.quit()


def test_cross_thread_approval_deadlock_prevention(qapp, monkeypatch):
    import threading
    import time

    monkeypatch.setattr("shamu.ui.hotkey.GlobalHotkeyListener.start", lambda self: None)
    monkeypatch.setattr("shamu.app.AgentWorker.start", lambda self: None)

    app = ShamuApp()

    # Mock ApprovalModal exec
    def fake_exec(modal_self):
        modal_self.approved = True
        return 1

    monkeypatch.setattr("shamu.app.ApprovalModal.exec", fake_exec)

    result_container = []
    exc_container = []

    def background_worker():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            token = loop.run_until_complete(
                app.firewall.approval_manager.request_approval(
                    tool_name="shell_execute",
                    arguments={"cmd": "whoami"},
                    tier=PermissionTier.TIER_3_HIGH_IMPACT,
                    timeout_sec=5.0,
                )
            )
            result_container.append(token)
        except Exception as exc:
            exc_container.append(exc)
        finally:
            loop.close()

    t = threading.Thread(target=background_worker)
    t.start()

    # Main GUI thread pumps Qt events while background worker awaits
    start_time = time.time()
    while t.is_alive() and (time.time() - start_time) < 5.0:
        qapp.processEvents()
        time.sleep(0.01)

    t.join(timeout=2.0)
    assert not t.is_alive(), "Worker deadlocked on cross-thread approval modal!"
    assert not exc_container, f"Exception in worker: {exc_container}"
    assert len(result_container) == 1
    assert result_container[0].tool_name == "shell_execute"

    app.quit()






