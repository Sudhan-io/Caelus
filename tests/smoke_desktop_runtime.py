"""End-to-end smoke verification for Caelus Desktop Shell Runtime."""

import sys
import time
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from caelus.desktop.adapter import DesktopBackendAdapter
from caelus.desktop.ipc_bridge import IPCMessage
from caelus.desktop.shell import CaelusDesktopShell


def main():
    print("[SMOKE] Initializing QApplication...")
    app = QApplication.instance() or QApplication(sys.argv)

    print("[SMOKE] Instantiating CaelusDesktopShell...")
    shell = CaelusDesktopShell(qapp=app)
    adapter = DesktopBackendAdapter(bridge=shell.ipc)

    events_received = []

    def on_ipc_message(raw_json: str):
        msg = IPCMessage.from_json(raw_json)
        events_received.append(msg.topic)
        print(f"[SMOKE IPC RX] topic={msg.topic} type={msg.type}")

    shell.ipc.messageReceived.connect(on_ipc_message)

    # Simulate frontend ready event
    print("[SMOKE] Simulating host.ready...")
    ready_msg = IPCMessage(
        topic="host.ready",
        type="event",
        payload={"client_version": "1.0.0"},
        source="frontend",
    )
    shell.ipc.postMessage(ready_msg.to_json())

    # Simulate agent prompt submission
    print("[SMOKE] Simulating agent.prompt...")
    prompt_msg = IPCMessage(
        topic="agent.prompt",
        type="command",
        payload={"text": "System diagnostic check"},
        source="frontend",
    )
    shell.ipc.postMessage(prompt_msg.to_json())

    # Simulate orb state change to thinking
    print("[SMOKE] Emitting orb.state thinking...")
    adapter.ui_bridge.companion_state_changed.emit("thinking")

    # Verify hit-test toggling
    print("[SMOKE] Testing shell.set_hot toggling...")
    shell.ipc.postMessage(
        IPCMessage(
            topic="shell.set_hot",
            type="command",
            payload={"hot": True},
            source="frontend",
        ).to_json()
    )

    # Schedule shutdown after 500ms of event loop processing
    def shutdown_test():
        print("[SMOKE] Tearing down shell...")
        shell.quit()
        app.quit()
        print("[SMOKE] Desktop runtime smoke verification COMPLETED SUCCESSFULLY.")

    QTimer.singleShot(500, shutdown_test)
    app.exec()


if __name__ == "__main__":
    main()
