"""Global pytest fixtures and test environment configuration for Caelus."""

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp():
    """Canonical session-scoped QApplication fixture.

    Ensures a single QApplication instance exists for all UI and Qt tests,
    intercepts `app.quit()` calls during the test session so individual test teardowns
    do not prematurely terminate the shared session application, and performs clean
    top-level window closure and event loop draining at session teardown.
    """
    app = QApplication.instance()
    if app is None:
        app = QApplication([])

    # Prevent individual tests calling app.quit() from terminating the shared test session Qt application
    original_quit = app.quit
    app.quit = lambda: None

    yield app

    # Restore quit and cleanly close all windows and drain pending events before Python interpreter shutdown
    app.quit = original_quit
    app.closeAllWindows()
    app.processEvents()
