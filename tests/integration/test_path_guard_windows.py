"""Windows integration tests for WindowsPathGuard handle-first verification protocol.

Verifies real NTFS junction rejection, Win32 handle creation, post-open physical path
verification, and cleanup under real Windows filesystem semantics.
"""

import os
import sys
import tempfile
import pytest
from pathlib import Path

from caelus.security.path_guard import (
    WindowsPathGuard,
    PathSecurityViolationError,
    kernel32,
)

# Real WinAPI junction support
try:
    import _winapi
    HAS_WINAPI = hasattr(_winapi, "CreateJunction")
except ImportError:
    HAS_WINAPI = False


@pytest.fixture
def windows_workspace_env():
    """Provides an isolated real disk workspace and outside directory for NTFS tests."""
    with tempfile.TemporaryDirectory() as base_temp:
        base_path = Path(base_temp).resolve()
        workspace = base_path / "sandbox_workspace"
        workspace.mkdir()
        outside = base_path / "outside_private"
        outside.mkdir()
        yield workspace, outside


@pytest.mark.skipif(not (sys.platform == "win32" and HAS_WINAPI), reason="Requires Windows NTFS junction support")
def test_windows_real_junction_parent_rejected(windows_workspace_env):
    """Parent directory being an NTFS junction pointing outside must be rejected fail-closed."""
    workspace, outside = windows_workspace_env
    guard = WindowsPathGuard(workspace_root=workspace)

    junction_dir = workspace / "junction_to_outside"
    try:
        _winapi.CreateJunction(str(outside), str(junction_dir))

        # Attempt to create file through the junction
        target_path = junction_dir / "target.txt"

        with pytest.raises(PathSecurityViolationError, match="untrusted reparse point|outside authorized workspace"):
            guard.create_sandboxed_file_handle(str(target_path), access_mode="w")

    finally:
        if junction_dir.exists():
            try:
                os.rmdir(str(junction_dir))
            except Exception:
                pass


@pytest.mark.skipif(not (sys.platform == "win32" and HAS_WINAPI), reason="Requires Windows NTFS junction support")
def test_windows_real_junction_target_read_rejected(windows_workspace_env):
    """Attempting to read existing outside file through a junction fails closed."""
    workspace, outside = windows_workspace_env
    guard = WindowsPathGuard(workspace_root=workspace)

    secret_file = outside / "secret_data.txt"
    secret_file.write_text("SUPER_SECRET_PAYLOAD")

    junction_dir = workspace / "read_junction"
    try:
        _winapi.CreateJunction(str(outside), str(junction_dir))

        target_path = junction_dir / "secret_data.txt"

        with pytest.raises(PathSecurityViolationError, match="untrusted reparse point|outside authorized workspace"):
            guard.create_sandboxed_file_handle(str(target_path), access_mode="r")

    finally:
        if junction_dir.exists():
            try:
                os.rmdir(str(junction_dir))
            except Exception:
                pass


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows Win32 API")
def test_windows_real_handle_lifecycle_write_and_read(windows_workspace_env):
    """create_sandboxed_file_handle creates real Win32 handle, allows I/O, and closes safely."""
    workspace, _ = windows_workspace_env
    guard = WindowsPathGuard(workspace_root=workspace)

    target_file = workspace / "integration_output.txt"
    assert not target_file.exists()

    # 1. Create file handle for write
    h_write = guard.create_sandboxed_file_handle(str(target_file), access_mode="w")
    assert h_write > 0
    assert target_file.exists()

    # Close handle
    closed = guard.close_handle(h_write)
    assert closed is True

    # Write content via python
    target_file.write_text("Hello from Windows handle-first integration test")

    # 2. Open file handle for read
    h_read = guard.create_sandboxed_file_handle(str(target_file), access_mode="r")
    assert h_read > 0
    closed = guard.close_handle(h_read)
    assert closed is True

    # Verify content preserved
    assert target_file.read_text() == "Hello from Windows handle-first integration test"


@pytest.mark.skipif(sys.platform != "win32", reason="Requires Windows Win32 API")
def test_windows_prefix_collision_sibling_directory_rejected(windows_workspace_env):
    """Directories sharing prefix with workspace root (e.g. workspace_evil) are rejected."""
    workspace, _ = windows_workspace_env
    guard = WindowsPathGuard(workspace_root=workspace)

    sibling_evil = workspace.parent / f"{workspace.name}_evil"
    sibling_evil.mkdir(exist_ok=True)
    try:
        target = sibling_evil / "malicious.txt"
        with pytest.raises(PathSecurityViolationError, match="outside authorized workspace"):
            guard.create_sandboxed_file_handle(str(target), access_mode="w")
    finally:
        if sibling_evil.exists():
            try:
                os.rmdir(str(sibling_evil))
            except Exception:
                pass
