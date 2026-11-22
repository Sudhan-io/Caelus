import os
import sys
import pytest
from pathlib import Path
from caelus.security.path_guard import WindowsPathGuard, PathSecurityViolationError

# Real WinAPI junction support
try:
    import _winapi
    HAS_WINAPI = hasattr(_winapi, "CreateJunction")
except ImportError:
    HAS_WINAPI = False


@pytest.fixture
def workspace_dirs(tmp_path: Path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    return ws, outside


def test_allowed_path_within_workspace(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    test_file = ws / "subdir" / "file.txt"
    test_file.parent.mkdir()
    test_file.write_text("safe content")

    canon = guard.authorize_path(str(test_file), mode="read")
    assert canon == test_file.resolve()
    assert guard.is_safe_path(str(test_file), mode="read") is True


def test_path_traversal_double_dot(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    traversal_path = str(ws / "subdir" / ".." / ".." / "outside" / "secret.txt")
    with pytest.raises(PathSecurityViolationError, match="outside approved workspace"):
        guard.authorize_path(traversal_path, mode="read")

    assert guard.is_safe_path(traversal_path, mode="read") is False


def test_mixed_case_and_separators(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    test_file = ws / "data.txt"
    test_file.write_text("hello")

    # Change case and separators
    path_str = str(test_file).replace("\\", "/").lower()
    canon = guard.authorize_path(path_str, mode="read")
    assert os.path.normcase(str(canon)) == os.path.normcase(str(test_file.resolve()))


def test_reject_dos_device_names(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    dos_devices = ["CON", "PRN", "AUX", "NUL", "COM1", "COM9", "LPT1", "LPT9", "NUL.txt", "con.dat", "aux.json"]
    for dev in dos_devices:
        target = str(ws / dev)
        with pytest.raises(PathSecurityViolationError, match="reserved DOS device"):
            guard.authorize_path(target, mode="write")
        assert guard.is_safe_path(target, mode="write") is False


def test_reject_alternate_data_streams(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    ads_paths = [
        str(ws / "file.txt:hidden.exe"),
        str(ws / "notes.txt:$DATA"),
        str(ws / "test.txt:stream"),
    ]
    for p in ads_paths:
        with pytest.raises(PathSecurityViolationError, match="Alternate Data Stream"):
            guard.authorize_path(p, mode="write")
        assert guard.is_safe_path(p, mode="write") is False


def test_reject_null_byte_injection(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    null_path = str(ws / "safe.txt") + "\x00.exe"
    with pytest.raises(PathSecurityViolationError, match="null byte"):
        guard.authorize_path(null_path, mode="read")
    assert guard.is_safe_path(null_path, mode="read") is False


def test_reject_unc_and_device_namespaces(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    bad_paths = [
        r"\\remote_server\share\file.txt",
        r"\\?\Volume{b75e2c83-0000-0000-0000-100000000000}\secret.txt",
        r"\\.\PhysicalDrive0",
    ]
    for p in bad_paths:
        with pytest.raises(PathSecurityViolationError, match="UNC or raw device namespace"):
            guard.authorize_path(p, mode="read")
        assert guard.is_safe_path(p, mode="read") is False


@pytest.mark.skipif(not (sys.platform == "win32" and HAS_WINAPI), reason="Real Windows NTFS junction test")
def test_real_ntfs_junction_escape(workspace_dirs):
    ws, outside = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    secret_file = outside / "secret.env"
    secret_file.write_text("TOP_SECRET=true")

    junction_point = ws / "junction_link"
    try:
        # Create a real NTFS junction inside workspace pointing to outside
        _winapi.CreateJunction(str(outside), str(junction_point))
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"Junction creation not supported on filesystem: {e}")

    # Now attempt to read secret.env through the in-workspace junction path
    escaped_path = str(junction_point / "secret.env")

    with pytest.raises(PathSecurityViolationError, match="outside approved workspace"):
        guard.authorize_path(escaped_path, mode="read")

    assert guard.is_safe_path(escaped_path, mode="read") is False


def test_nonexistent_target_within_workspace(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    # File and subfolder do not exist yet
    future_file = ws / "nested" / "future_output.txt"
    canon = guard.authorize_path(str(future_file), mode="write")
    assert canon == (ws.resolve() / "nested" / "future_output.txt")
    assert guard.is_safe_path(str(future_file), mode="write") is True


def test_nonexistent_target_beneath_escaping_ancestor(workspace_dirs):
    ws, outside = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    future_outside = str(ws / ".." / "outside" / "nested" / "new_file.txt")
    with pytest.raises(PathSecurityViolationError, match="outside approved workspace"):
        guard.authorize_path(future_outside, mode="write")


def test_empty_and_whitespace_paths(workspace_dirs):
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    for invalid in ["", "   ", "\t\n"]:
        with pytest.raises(PathSecurityViolationError, match="empty or whitespace"):
            guard.authorize_path(invalid, mode="read")
        assert guard.is_safe_path(invalid, mode="read") is False


def test_reject_extended_dos_devices(workspace_dirs):
    """SEC-09: CONIN$, CONOUT$, COM0, LPT0 must be strictly blocked as reserved devices."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    extended_devices = [
        "CONIN$", "CONOUT$", "conin$", "conout$",
        "COM0", "LPT0", "com0", "lpt0",
        "conin$.txt", "CONOUT$.dat", "COM0.log"
    ]
    for dev in extended_devices:
        target = str(ws / dev)
        with pytest.raises(PathSecurityViolationError, match="reserved DOS device"):
            guard.authorize_path(target, mode="read")
        assert guard.is_safe_path(target, mode="read") is False


def test_reject_trailing_dots_and_spaces(workspace_dirs):
    """NEW-SEC-04: Paths with trailing dots or spaces in components must be rejected to prevent NTFS evasion."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    evasion_paths = [
        str(ws / "file.txt."),
        str(ws / "secret.doc "),
        str(ws / "folder." / "file.txt"),
        str(ws / "dir " / "file.txt"),
    ]
    for p in evasion_paths:
        with pytest.raises(PathSecurityViolationError, match="trailing dot or space"):
            guard.authorize_path(p, mode="write")
        assert guard.is_safe_path(p, mode="write") is False


def test_reject_clock_dos_device(workspace_dirs):
    """Regression test: CLOCK$ reserved DOS device must be strictly blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    clock_devices = [
        "CLOCK$", "clock$", "Clock$",
        "CLOCK$.txt", "clock$.dat", "CLOCK$.log"
    ]
    for dev in clock_devices:
        target = str(ws / dev)
        with pytest.raises(PathSecurityViolationError, match="reserved DOS device"):
            guard.authorize_path(target, mode="read")
        assert guard.is_safe_path(target, mode="read") is False


# ==============================================================================
# CANON-P0-02 Secret Protection & Protected Directory Tests
# ==============================================================================

def test_reject_dot_caelus_directory_and_contents(workspace_dirs):
    """CANON-P0-02: .caelus application state and all nested files must be blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    caelus_dir = ws / ".caelus"
    caelus_dir.mkdir()
    (caelus_dir / "master.key").write_bytes(b"SUPER_SECRET_KEY")
    (caelus_dir / "audit.db").write_text("sqlite format")
    nested_dir = caelus_dir / "checkpoints"
    nested_dir.mkdir()
    (nested_dir / "state.json").write_text("{}")

    caelus_targets = [
        str(caelus_dir),
        str(caelus_dir / "master.key"),
        str(caelus_dir / "audit.db"),
        str(nested_dir / "state.json"),
        ".caelus",
        r".caelus\master.key",
        ".caelus/audit.db",
        r"subdir\..\.caelus\master.key",
    ]
    for target in caelus_targets:
        with pytest.raises(PathSecurityViolationError, match="protected"):
            guard.authorize_path(target, mode="read")
        assert guard.is_safe_path(target, mode="read") is False
        assert guard.is_safe_path(target, mode="write") is False


def test_reject_dot_git_directory_and_contents(workspace_dirs):
    """CANON-P0-02: .git repository state, objects, and hooks must be blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    git_dir = ws / ".git"
    git_dir.mkdir()
    (git_dir / "config").write_text("[core]\nrepositoryformatversion = 0\n")
    (git_dir / "HEAD").write_text("ref: refs/heads/main\n")
    hooks_dir = git_dir / "hooks"
    hooks_dir.mkdir()
    (hooks_dir / "pre-commit").write_text("#!/bin/sh\n")

    git_targets = [
        str(git_dir),
        str(git_dir / "config"),
        str(git_dir / "HEAD"),
        str(hooks_dir / "pre-commit"),
        ".git",
        r".git\config",
        ".git/HEAD",
        r"foo\..\.git\config",
    ]
    for target in git_targets:
        with pytest.raises(PathSecurityViolationError, match="protected"):
            guard.authorize_path(target, mode="read")
        assert guard.is_safe_path(target, mode="read") is False
        assert guard.is_safe_path(target, mode="write") is False


def test_reject_dotenv_variants(workspace_dirs):
    """CANON-P0-02: .env and all variations must be blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    env_files = [
        ".env",
        ".env.local",
        ".env.production",
        ".env.staging",
        ".env.development",
        ".env.vault",
        ".env.backup",
        "secrets.env",
        "app.env",
    ]
    for name in env_files:
        target_file = ws / name
        target_file.write_text("API_SECRET=12345")

        with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
            guard.authorize_path(str(target_file), mode="read")
        with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
            guard.authorize_path(name, mode="read")
        assert guard.is_safe_path(str(target_file), mode="read") is False


def test_reject_private_keys_and_certificates(workspace_dirs):
    """CANON-P0-02: Private keys, certificates, and keyfiles must be blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    key_names = [
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "master.key",
        "deploy.key",
        "server.pem",
        "client.p12",
        "tls.pkcs12",
        "backup.kdbx",
        "identity.pfx",
    ]
    for name in key_names:
        key_file = ws / name
        key_file.write_bytes(b"-----BEGIN PRIVATE KEY-----")

        with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
            guard.authorize_path(str(key_file), mode="read")
        with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
            guard.authorize_path(name, mode="read")
        assert guard.is_safe_path(str(key_file), mode="read") is False


def test_reject_credentials_and_secrets_files(workspace_dirs):
    """CANON-P0-02: Credential config files and secrets must be blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    cred_names = [
        "credentials",
        "credentials.json",
        "credentials.ini",
        "credentials.xml",
        "aws_credentials.ini",
        "service_account.json",
        "service-account.json",
        "secrets.json",
        "secrets.yaml",
        "audit.db",
        "audit.key",
        "audit_secrets.json",
    ]
    for name in cred_names:
        cred_file = ws / name
        cred_file.write_text('{"token": "xyz"}')

        with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
            guard.authorize_path(str(cred_file), mode="read")
        assert guard.is_safe_path(str(cred_file), mode="read") is False


def test_case_variance_defense_in_depth(workspace_dirs):
    """CANON-P0-02: Mixed-case variants of protected paths must be blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    case_variants = [
        ".ENV",
        ".Env",
        ".eNv.LoCaL",
        ".GIT/config",
        ".Git/HEAD",
        ".CAELUS/MASTER.KEY",
        ".CaElUs/audit.db",
        "ID_RSA",
        "Id_Ed25519",
        "MASTER.KEY",
        "CrEdEnTiAlS.jSoN",
    ]
    for cv in case_variants:
        with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
            guard.authorize_path(cv, mode="read")
        assert guard.is_safe_path(cv, mode="read") is False


def test_nonexistent_sensitive_targets_rejected_fail_closed(workspace_dirs):
    """CANON-P0-02: Writing nonexistent sensitive files must be blocked before creation."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    future_secrets = [
        ws / ".env",
        ws / ".caelus" / "future.key",
        ws / ".git" / "hooks" / "evil.ps1",
        ws / "stolen_id_rsa",
        ws / "new_master.key",
    ]
    for target in future_secrets:
        assert not target.exists()
        with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
            guard.authorize_path(str(target), mode="write")
        assert guard.is_safe_path(str(target), mode="write") is False


@pytest.mark.skipif(not (sys.platform == "win32" and HAS_WINAPI), reason="Real Windows NTFS junction test")
def test_junction_to_protected_directory_blocked(workspace_dirs):
    """CANON-P0-02: NTFS junction to .caelus or .git must resolve physically and be blocked."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    real_caelus = ws / ".caelus"
    real_caelus.mkdir()
    secret_key = real_caelus / "master.key"
    secret_key.write_bytes(b"SECRET_KEY_123")

    junction_alias = ws / "innocent_folder"
    try:
        _winapi.CreateJunction(str(real_caelus), str(junction_alias))
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"Junction creation not supported: {e}")

    # Accessing master.key through the innocent_folder junction
    target = str(junction_alias / "master.key")
    with pytest.raises(PathSecurityViolationError, match="protected|sensitive"):
        guard.authorize_path(target, mode="read")
    assert guard.is_safe_path(target, mode="read") is False


def test_legitimate_workspace_files_remain_accessible(workspace_dirs):
    """CANON-P0-02: Legitimate source code, docs, and configs must remain accessible."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    safe_files = [
        ws / "main.py",
        ws / "doc.txt",
        ws / "config.json",
        ws / "README.md",
        ws / ".gitignore",
        ws / "keyboard.py",
        ws / "src" / "utils" / "helper.py",
    ]
    for sf in safe_files:
        sf.parent.mkdir(parents=True, exist_ok=True)
        sf.write_text("legitimate content")

        canon = guard.authorize_path(str(sf), mode="read")
        assert canon == sf.resolve()
        assert guard.is_safe_path(str(sf), mode="read") is True
        assert guard.is_safe_path(str(sf), mode="write") is True


# ==============================================================================
# WP-M1-04: Handle-First File Verification Protocol & Boundary Unit Tests
# ==============================================================================


def test_component_aware_boundary_matching_rejects_prefix_collision(workspace_dirs):
    """Component-aware matching must prevent C:\\workspace_evil from matching C:\\workspace."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    # Legitimate subfolder
    sub_child = ws / "subfolder" / "file.txt"
    assert guard.is_contained_within(sub_child, ws) is True

    # Sibling directory whose name starts with workspace directory name
    sibling_evil = ws.parent / f"{ws.name}_evil" / "exploit.txt"
    assert guard.is_contained_within(sibling_evil, ws) is False

    # Direct sibling
    sibling_innocent = ws.parent / "other_dir" / "file.txt"
    assert guard.is_contained_within(sibling_innocent, ws) is False


def test_create_sandboxed_file_handle_write_and_read(workspace_dirs):
    """create_sandboxed_file_handle should create and open valid OS file handles inside workspace."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    target_file = ws / "test_data.txt"
    assert not target_file.exists()

    # Create file for write
    h_write = guard.create_sandboxed_file_handle(str(target_file), access_mode="w")
    assert h_write > 0
    assert target_file.exists()
    guard.close_handle(h_write)

    # Write data using standard python file
    target_file.write_text("secure content verified")

    # Open file for read
    h_read = guard.create_sandboxed_file_handle(str(target_file), access_mode="r")
    assert h_read > 0
    guard.close_handle(h_read)


def test_create_sandboxed_file_handle_rejects_parent_outside_workspace(workspace_dirs):
    """create_sandboxed_file_handle must reject paths whose parent directory escapes workspace."""
    ws, outside = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    escaped_target = outside / "outside_file.txt"
    with pytest.raises(PathSecurityViolationError, match="outside authorized workspace"):
        guard.create_sandboxed_file_handle(str(escaped_target), access_mode="w")


def test_create_sandboxed_file_handle_rejects_prefix_collision_sibling(workspace_dirs):
    """create_sandboxed_file_handle must reject parent prefix collision (workspace_evil)."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    sibling_evil = ws.parent / f"{ws.name}_evil" / "leak.txt"
    with pytest.raises(PathSecurityViolationError, match="outside authorized workspace"):
        guard.create_sandboxed_file_handle(str(sibling_evil), access_mode="w")


def test_create_sandboxed_file_handle_rejects_sensitive_files(workspace_dirs):
    """create_sandboxed_file_handle must reject sensitive files and secrets."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    for secret in [".env", "id_rsa", "master.key", "audit.db", "service_account.json"]:
        target = ws / secret
        with pytest.raises(PathSecurityViolationError, match="strictly prohibited"):
            guard.create_sandboxed_file_handle(str(target), access_mode="w")


def test_create_sandboxed_file_handle_invalid_mode(workspace_dirs):
    """create_sandboxed_file_handle raises ValueError for unsupported access modes."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    target = ws / "dummy.txt"
    with pytest.raises(ValueError, match="Unsupported access mode"):
        guard.create_sandboxed_file_handle(str(target), access_mode="invalid_mode_xyz")


def test_create_sandboxed_file_handle_read_nonexistent_raises_oserror(workspace_dirs):
    """create_sandboxed_file_handle raises OSError (ERROR_FILE_NOT_FOUND) when reading nonexistent file."""
    ws, _ = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    nonexistent = ws / "does_not_exist_xyz.txt"
    with pytest.raises(OSError):
        guard.create_sandboxed_file_handle(str(nonexistent), access_mode="r")


def test_create_sandboxed_file_handle_fail_closed_post_open_deletes_uncommitted_file(workspace_dirs, monkeypatch):
    """If GetFinalPathNameByHandleW reveals escape, handle is closed and uncommitted file deleted."""
    ws, outside = workspace_dirs
    guard = WindowsPathGuard(workspace_root=ws)

    target_file = ws / "uncommitted_toctou.txt"
    assert not target_file.exists()

    # Mock GetFinalPathNameByHandleW to simulate post-open redirect to outside
    from caelus.security.path_guard import kernel32
    import ctypes

    def mock_get_final_path(h, buf, buflen, flags):
        fake_path = str(outside / "uncommitted_toctou.txt")
        ctypes.memmove(buf, ctypes.create_unicode_buffer(fake_path), (len(fake_path) + 1) * 2)
        return len(fake_path)

    monkeypatch.setattr(kernel32, "GetFinalPathNameByHandleW", mock_get_final_path)

    with pytest.raises(PathSecurityViolationError, match="failed handle-first post-open verification"):
        guard.create_sandboxed_file_handle(str(target_file), access_mode="w")

    # Verify uncommitted file was cleaned up (deleted)
    assert not target_file.exists()





