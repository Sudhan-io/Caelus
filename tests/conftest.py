"""Global pytest fixtures and test environment configuration for Caelus."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest

from caelus.security.audit_ledger import AuditLedger

_REAL_AUDIT_LEDGER_INIT = AuditLedger.__init__


@pytest.fixture(autouse=True)
def _isolate_default_audit_ledger(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect default AuditLedger() paths to a per-test temp dir so tests never touch ~/.caelus/audit."""
    iso_root = tmp_path / "caelus_test_audit"

    def _isolated_init(
        self: AuditLedger,
        log_path: Optional[Path] = None,
        checkpoint_path: Optional[Path] = None,
        master_key: Optional[bytes] = None,
        auto_verify: bool = True,
        key_path: Optional[Path] = None,
    ) -> None:
        if log_path is None:
            log_path = iso_root / "audit" / "audit.jsonl"
        if checkpoint_path is None and log_path == iso_root / "audit" / "audit.jsonl":
            checkpoint_path = iso_root / "checkpoints" / "checkpoints.db"
        if key_path is None and master_key is None and log_path == iso_root / "audit" / "audit.jsonl":
            key_path = iso_root / "master.key"
            master_key = b"\x00" * 32
        _REAL_AUDIT_LEDGER_INIT(
            self,
            log_path=log_path,
            checkpoint_path=checkpoint_path,
            master_key=master_key,
            auto_verify=auto_verify,
            key_path=key_path,
        )

    monkeypatch.setattr(AuditLedger, "__init__", _isolated_init)
