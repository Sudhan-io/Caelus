"""Offline regression tests for Windows CI stability fixes."""

from __future__ import annotations

import ctypes
import sqlite3
import subprocess
import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from caelus.security.audit_ledger import AuditLedger
from caelus.security.process_guard import WindowsProcessGuard


def _bare_ledger(checkpoint_path: Path) -> AuditLedger:
    """Construct an AuditLedger instance without running __init__ I/O."""
    obj = AuditLedger.__new__(AuditLedger)
    obj._lock = threading.Lock()
    obj.checkpoint_path = checkpoint_path
    obj._checkpoint_conn = None
    return obj


class _RecordingConn:
    """Minimal fake sqlite3 connection recording PRAGMA order and transient WAL locks."""

    def __init__(self, fail_wal_times: int) -> None:
        self.fail_wal_times = fail_wal_times
        self.wal_attempts = 0
        self.statements: list[str] = []
        self.closed = False

    def execute(self, sql: str):
        self.statements.append(sql)
        if sql.strip().upper().startswith("PRAGMA JOURNAL_MODE=WAL"):
            self.wal_attempts += 1
            if self.wal_attempts <= self.fail_wal_times:
                raise sqlite3.OperationalError("database is locked")
        return None

    def close(self) -> None:
        self.closed = True


def test_checkpoint_conn_sets_busy_timeout_before_wal_and_retries_locked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PRAGMA busy_timeout must precede WAL, connect must set timeout=30.0, and transient locks retry."""
    fake_conn = _RecordingConn(fail_wal_times=2)
    connect_calls: list[tuple[tuple, dict]] = []
    sleeps: list[float] = []

    def fake_connect(*args, **kwargs):
        connect_calls.append((args, kwargs))
        return fake_conn

    monkeypatch.setattr(sqlite3, "connect", fake_connect)
    monkeypatch.setattr("caelus.security.audit_ledger.time.sleep", lambda s: sleeps.append(s))

    obj = _bare_ledger(tmp_path / "checkpoints" / "checkpoints.db")
    conn = obj._get_checkpoint_conn()
    assert conn is fake_conn
    assert connect_calls == [((obj.checkpoint_path,), {"timeout": 30.0, "check_same_thread": False})]
    assert fake_conn.wal_attempts == 3
    assert sleeps == [0.05, 0.10]

    busy_idx = fake_conn.statements.index("PRAGMA busy_timeout=30000;")
    wal_idx = fake_conn.statements.index("PRAGMA journal_mode=WAL;")
    sync_idx = fake_conn.statements.index("PRAGMA synchronous=NORMAL;")
    assert busy_idx < wal_idx < sync_idx
    assert fake_conn.closed is False
    obj.close()
    assert fake_conn.closed is True


def test_checkpoint_conn_closes_on_exhausted_wal_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exhausting WAL lock retries must close the temp connection and fail loudly."""
    fake_conn = _RecordingConn(fail_wal_times=5)
    monkeypatch.setattr(sqlite3, "connect", lambda *args, **kwargs: fake_conn)
    monkeypatch.setattr("caelus.security.audit_ledger.time.sleep", lambda _s: None)

    obj = _bare_ledger(tmp_path / "checkpoints" / "checkpoints.db")

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        obj._get_checkpoint_conn()

    assert fake_conn.wal_attempts == 5
    assert fake_conn.closed is True
    assert obj._checkpoint_conn is None


def test_two_concurrent_audit_ledger_inits_on_fresh_db(tmp_path: Path) -> None:
    """Two OS processes initializing AuditLedger on a brand-new checkpoint DB must both succeed."""
    log_path = tmp_path / "audit" / "audit.jsonl"
    cp_path = tmp_path / "checkpoints" / "checkpoints.db"
    key_hex = (b"\x04" * 32).hex()

    worker = (
        "import sys; from pathlib import Path; "
        "from caelus.security.audit_ledger import AuditLedger; "
        "log_p, cp_p, key_hex = sys.argv[1:4]; "
        "ledger = AuditLedger(log_path=Path(log_p), checkpoint_path=Path(cp_p), "
        "master_key=bytes.fromhex(key_hex), auto_verify=True); "
        "ledger.close()"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", worker, str(log_path), str(cp_path), key_hex],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for _ in range(2)
    ]
    for idx, proc in enumerate(procs, start=1):
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, f"proc{idx} failed: stdout={out!r} stderr={err!r}"

    with sqlite3.connect(cp_path) as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0].lower()
    assert mode == "wal"


def test_fake_job_handle_closed_before_unpatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing a mocked WindowsProcessGuard before unpatching must keep fake handles off real kernel32."""
    closed_handles: list[int] = []
    mock_kernel32 = MagicMock()
    mock_kernel32.CreateJobObjectW.return_value = 2999
    mock_kernel32.SetHandleInformation.return_value = 1
    mock_kernel32.SetInformationJobObject.return_value = 1
    mock_kernel32.CloseHandle.side_effect = lambda h: closed_handles.append(h) or 1

    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **kwargs: mock_kernel32)
    monkeypatch.setattr(sys, "platform", "win32")

    guard = WindowsProcessGuard(workspace_root=tmp_path)
    try:
        assert guard.init_job_object() == 2999
    finally:
        guard.close()

    assert closed_handles == [2999]
    assert guard._job_handle is None
