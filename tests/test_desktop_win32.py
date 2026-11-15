"""Unit Tests for S.H.A.M.U. Desktop Win32 Native Integration."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from shamu.desktop.win32 import (
    get_cursor_pos,
    is_window_clickthrough,
    set_display_affinity_exclude,
    set_window_clickthrough,
)


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_win32_clickthrough_toggling(qapp):
    widget = QWidget()
    widget.setWindowFlags(Qt.FramelessWindowHint)
    widget.show()
    qapp.processEvents()

    hwnd = int(widget.winId())

    # Initially not clickthrough
    set_window_clickthrough(hwnd, False)
    assert is_window_clickthrough(hwnd) is False

    # Enable clickthrough
    res = set_window_clickthrough(hwnd, True)
    assert res is True
    assert is_window_clickthrough(hwnd) is True

    # Disable clickthrough
    res2 = set_window_clickthrough(hwnd, False)
    assert res2 is True
    assert is_window_clickthrough(hwnd) is False

    widget.close()


def test_win32_display_affinity(qapp):
    widget = QWidget()
    widget.show()
    qapp.processEvents()

    hwnd = int(widget.winId())
    res = set_display_affinity_exclude(hwnd)
    # On Windows 10/11, SetWindowDisplayAffinity returns True
    assert isinstance(res, bool)
    widget.close()


def test_win32_get_cursor_pos():
    x, y = get_cursor_pos()
    assert isinstance(x, int)
    assert isinstance(y, int)
