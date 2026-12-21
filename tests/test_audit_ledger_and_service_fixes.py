"""Regression tests for PermissionDeniedError, AuditVerificationResult.violation_reason,
AuditLedger test isolation, and cross-instance/stale-cache append safety."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService
from caelus.protocols import PermissionDeniedError
from caelus.security.audit_ledger import AuditLedger, AuditVerificationResult


@pytest.mark.asyncio
async def test_service_quarantine_raises_permission_denied_not_nameerror(tmp_path: Path) -> None:
    """Undefined PermissionDeniedError in core/service.py raised NameError in quarantine mode."""
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    ledger = AuditLedger(
        log_path=tmp_path / "audit" / "audit.jsonl",
        checkpoint_path=tmp_path / "checkpoints" / "checkpoints.db",
        master_key=b"\x01" * 32,
    )
    try:
        svc = CaelusCoreService(cfg=cfg, audit_ledger=ledger, enforce_mutex=False)
        svc.quarantine_mode = True

        with pytest.raises(PermissionDeniedError):
            await svc.capture_screen_context()

        with pytest.raises(PermissionDeniedError):
            await svc.connect_mcp_server({"name": "dummy", "command": "echo"})

        with pytest.raises(PermissionDeniedError):
            await svc.replay_procedural_skill("skill-1")
    finally:
        ledger.close()


def test_set_quarantine_mode_exit_reports_violation_reason(tmp_path: Path) -> None:
    """Invalid-audit branch referenced nonexistent verif.error_message instead of verif.violation_reason."""
    cfg = CaelusConfig(data_dir=tmp_path, workspace_root=tmp_path)
    bad_ledger = MagicMock()
    bad_ledger.is_locked = True
    bad_ledger.verify_integrity.return_value = AuditVerificationResult(
        is_valid=False,
        verified_records=10,
        violation_reason="Sequence continuity broken at line 11",
        tampered_sequence_id=11,
    )
    svc = CaelusCoreService(cfg=cfg, audit_ledger=bad_ledger, enforce_mutex=False)
    svc.memory_store = MagicMock()
    svc.tombstone_ledger = MagicMock()

    with pytest.raises(RuntimeError, match="Sequence continuity broken at line 11"):
        svc.set_quarantine_mode(False)


def test_default_audit_ledger_is_isolated_from_real_home_ledger() -> None:
    """Tests must never read or write ~/.caelus/audit/audit.jsonl when calling AuditLedger()."""
    real_ledger = Path.home() / ".caelus" / "audit" / "audit.jsonl"
    ledger = AuditLedger()
    try:
        assert ledger.log_path.resolve() != real_ledger.resolve(), (
            f"Default AuditLedger in pytest points to real user ledger: {ledger.log_path}"
        )
    finally:
        ledger.close()


def test_two_ledger_instances_maintain_monotonic_sequence_and_hash_chain(tmp_path: Path) -> None:
    """Two AuditLedger instances sharing the same file must not reuse stale _last_record_cache."""
    log_path = tmp_path / "audit" / "audit.jsonl"
    cp_path = tmp_path / "checkpoints" / "checkpoints.db"
    key = b"\x02" * 32

    ledger_a = AuditLedger(log_path=log_path, checkpoint_path=cp_path, master_key=key)
    ledger_b = AuditLedger(log_path=log_path, checkpoint_path=cp_path, master_key=key)
    try:
        r1 = ledger_a.append_event("s1", "t1", "tool_a", {}, "TIER_1", "ALLOW")
        # ledger_b appends, advancing the file beyond ledger_a's cached tail (1)
        r2 = ledger_b.append_event("s2", "t2", "tool_b", {}, "TIER_1", "ALLOW")
        r3 = ledger_b.append_event("s2", "t3", "tool_b", {}, "TIER_1", "ALLOW")
        # ledger_a wakes up later with stale cache (1) — must see seq 3 and emit seq 4
        r4 = ledger_a.append_event("autodream", "t4", "autoDream", {}, "TIER_1", "ALLOW")

        assert [r1.sequence_id, r2.sequence_id, r3.sequence_id, r4.sequence_id] == [1, 2, 3, 4]
        assert r4.prev_hash == r3.current_hash

        verif = ledger_a.verify_integrity()
        assert verif.is_valid, f"Integrity check failed: {verif.violation_reason}"
        assert verif.verified_records == 4
    finally:
        ledger_a.close()
        ledger_b.close()


def test_two_separate_processes_append_concurrently_without_sequence_break(tmp_path: Path) -> None:
    """Two separate OS processes appending concurrently must preserve sequence continuity and hash chain."""
    import json
    import subprocess
    import sys

    log_path = tmp_path / "audit" / "audit.jsonl"
    cp_path = tmp_path / "checkpoints" / "checkpoints.db"
    key_hex = (b"\x03" * 32).hex()
    n_each = 20

    worker_code = (
        "import sys; from pathlib import Path; "
        "from caelus.security.audit_ledger import AuditLedger; "
        "log_p, cp_p, key_hex, tag, count = sys.argv[1:6]; "
        "ledger = AuditLedger(log_path=Path(log_p), checkpoint_path=Path(cp_p), "
        "master_key=bytes.fromhex(key_hex), auto_verify=False); "
        "[ledger.append_event(tag, f'{tag}-{i}', 'test_tool', {'i': i}, 'TIER_1', 'ALLOW') "
        "for i in range(int(count))]; "
        "ledger.close()"
    )

    p1 = subprocess.Popen(
        [sys.executable, "-c", worker_code, str(log_path), str(cp_path), key_hex, "proc1", str(n_each)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    p2 = subprocess.Popen(
        [sys.executable, "-c", worker_code, str(log_path), str(cp_path), key_hex, "proc2", str(n_each)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out1, err1 = p1.communicate(timeout=30)
    out2, err2 = p2.communicate(timeout=30)

    assert p1.returncode == 0, f"proc1 failed: stdout={out1!r} stderr={err1!r}"
    assert p2.returncode == 0, f"proc2 failed: stdout={out2!r} stderr={err2!r}"

    lines = [ln for ln in log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 2 * n_each
    seqs = [json.loads(ln)["sequence_id"] for ln in lines]
    assert seqs == list(range(1, 2 * n_each + 1))

    checker = AuditLedger(
        log_path=log_path,
        checkpoint_path=cp_path,
        master_key=bytes.fromhex(key_hex),
        auto_verify=False,
    )
    try:
        verif = checker.verify_integrity()
        assert verif.is_valid, f"Integrity check failed: {verif.violation_reason}"
        assert verif.verified_records == 2 * n_each
    finally:
        checker.close()
