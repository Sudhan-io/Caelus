import json
from pathlib import Path
import pytest
from shamu.security.tool_registry import PermissionTier
from shamu.security.audit_ledger import (
    AuditLedger,
    AuditRecord,
    AuditVerificationResult,
    AuditIntegrityError,
)


def test_sequential_append_and_hash_calculation(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    key = b"A" * 32

    ledger = AuditLedger(log_path=log_file, checkpoint_path=cp_file, master_key=key)

    r1 = ledger.append_event(
        session_id="sess-1",
        turn_id="turn-1",
        tool_name="read_file",
        arguments={"path": "a.txt"},
        tier=PermissionTier.TIER_1_READ_ONLY,
        decision="ALLOW",
    )

    assert r1.sequence_id == 1
    assert r1.prev_hash == "0" * 64
    assert len(r1.current_hash) == 64

    r2 = ledger.append_event(
        session_id="sess-1",
        turn_id="turn-2",
        tool_name="write_file",
        arguments={"path": "b.txt", "content": "hello"},
        tier=PermissionTier.TIER_2_MUTATION,
        decision="REQUIRE_APPROVAL",
        approval_id="appr-123",
    )

    assert r2.sequence_id == 2
    assert r2.prev_hash == r1.current_hash

    r3 = ledger.append_event(
        session_id="sess-1",
        turn_id="turn-3",
        tool_name="powershell_exec",
        arguments={"command": "dir"},
        tier=PermissionTier.TIER_3_HIGH_IMPACT,
        decision="REQUIRE_APPROVAL",
        approval_id="appr-456",
    )

    assert r3.sequence_id == 3
    assert r3.prev_hash == r2.current_hash

    # Verify entire log is valid
    res = ledger.verify_integrity()
    assert res.is_valid is True
    assert res.verified_records == 3
    assert res.violation_reason is None


def test_detect_line_mutation_and_lock(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    key = b"K" * 32

    ledger = AuditLedger(log_path=log_file, checkpoint_path=cp_file, master_key=key)

    for i in range(1, 4):
        ledger.append_event(
            session_id="sess-1",
            turn_id=f"turn-{i}",
            tool_name="read_file",
            arguments={"path": f"file_{i}.txt"},
            tier=PermissionTier.TIER_1_READ_ONLY,
            decision="ALLOW",
        )

    # Tamper with record 2 by changing the arguments
    lines = log_file.read_text(encoding="utf-8").splitlines()
    rec2 = json.loads(lines[1])
    rec2["sanitized_arguments"]["path"] = "tampered_file.txt"
    lines[1] = json.dumps(rec2)
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = ledger.verify_integrity()
    assert res.is_valid is False
    assert res.tampered_sequence_id == 2
    assert "mutation" in res.violation_reason.lower() or "hmac" in res.violation_reason.lower()

    # Fail-closed lock: subsequent append raises AuditIntegrityError
    with pytest.raises(AuditIntegrityError, match="locked"):
        ledger.append_event(
            session_id="sess-1",
            turn_id="turn-4",
            tool_name="read_file",
            arguments={"path": "file_4.txt"},
            tier=PermissionTier.TIER_1_READ_ONLY,
            decision="ALLOW",
        )


def test_detect_line_deletion(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    key = b"D" * 32

    ledger = AuditLedger(log_path=log_file, checkpoint_path=cp_file, master_key=key)

    for i in range(1, 4):
        ledger.append_event(
            session_id="sess-1",
            turn_id=f"turn-{i}",
            tool_name="read_file",
            arguments={"path": f"file_{i}.txt"},
            tier=PermissionTier.TIER_1_READ_ONLY,
            decision="ALLOW",
        )

    # Delete line 2 (seq 2)
    lines = log_file.read_text(encoding="utf-8").splitlines()
    del lines[1]
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = ledger.verify_integrity()
    assert res.is_valid is False
    assert res.tampered_sequence_id == 3 or "sequence" in res.violation_reason.lower() or "hash" in res.violation_reason.lower()


def test_detect_line_insertion(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    key = b"I" * 32

    ledger = AuditLedger(log_path=log_file, checkpoint_path=cp_file, master_key=key)

    for i in range(1, 3):
        ledger.append_event(
            session_id="sess-1",
            turn_id=f"turn-{i}",
            tool_name="read_file",
            arguments={"path": f"file_{i}.txt"},
            tier=PermissionTier.TIER_1_READ_ONLY,
            decision="ALLOW",
        )

    # Insert a rogue forged record
    lines = log_file.read_text(encoding="utf-8").splitlines()
    forged = {
        "sequence_id": 99,
        "timestamp": "2026-10-30T00:00:00Z",
        "session_id": "sess-1",
        "turn_id": "turn-fake",
        "tool_name": "cmd_exec",
        "action_type": "shell_execution",
        "sanitized_arguments": {"command": "whoami"},
        "tier": "TIER_3_HIGH_IMPACT",
        "decision": "ALLOW",
        "approval_id": None,
        "outcome": "SUCCESS",
        "duration_ms": 1.0,
        "error_category": None,
        "prev_hash": "0" * 64,
        "current_hash": "deadbeef" * 8,
    }
    lines.insert(1, json.dumps(forged))
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = ledger.verify_integrity()
    assert res.is_valid is False


def test_detect_tail_truncation_via_checkpoint(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    key = b"T" * 32

    ledger = AuditLedger(log_path=log_file, checkpoint_path=cp_file, master_key=key)

    for i in range(1, 6):
        ledger.append_event(
            session_id="sess-1",
            turn_id=f"turn-{i}",
            tool_name="read_file",
            arguments={"path": f"file_{i}.txt"},
            tier=PermissionTier.TIER_1_READ_ONLY,
            decision="ALLOW",
        )

    # Checkpoint has sequence 5. Now truncate records 4 and 5 from audit.jsonl
    lines = log_file.read_text(encoding="utf-8").splitlines()
    lines = lines[:3]
    log_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    res = ledger.verify_integrity()
    assert res.is_valid is False
    assert "truncat" in res.violation_reason.lower()


def test_detect_empty_log_with_active_checkpoint(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    key = b"E" * 32

    ledger = AuditLedger(log_path=log_file, checkpoint_path=cp_file, master_key=key)

    ledger.append_event(
        session_id="sess-1",
        turn_id="turn-1",
        tool_name="read_file",
        arguments={"path": "file.txt"},
        tier=PermissionTier.TIER_1_READ_ONLY,
        decision="ALLOW",
    )

    # Completely wipe log file
    log_file.write_text("", encoding="utf-8")

    res = ledger.verify_integrity()
    assert res.is_valid is False
    assert "truncat" in res.violation_reason.lower() or "empty" in res.violation_reason.lower()


def test_canonical_json_key_order_deterministic(tmp_path: Path):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"
    key = b"C" * 32

    ledger = AuditLedger(log_path=log_file, checkpoint_path=cp_file, master_key=key)

    # Different key insertion orders in arguments
    r1 = ledger.append_event(
        session_id="sess-1",
        turn_id="turn-1",
        tool_name="write_file",
        arguments={"z": 1, "a": 2, "m": 3},
        tier=PermissionTier.TIER_2_MUTATION,
        decision="ALLOW",
    )

    assert ledger.verify_integrity().is_valid is True


def test_dpapi_master_key_retrieval(tmp_path: Path, monkeypatch):
    log_file = tmp_path / "audit.jsonl"
    cp_file = tmp_path / "checkpoints.db"

    fake_vault = {}

    def mock_get_password(service, username):
        return fake_vault.get(f"{service}:{username}")

    def mock_set_password(service, username, password):
        fake_vault[f"{service}:{username}"] = password

    import keyring
    monkeypatch.setattr(keyring, "get_password", mock_get_password)
    monkeypatch.setattr(keyring, "set_password", mock_set_password)

    # First instance creates key
    ledger1 = AuditLedger(log_path=log_file, checkpoint_path=cp_file)
    key1 = ledger1.master_key

    assert len(key1) == 32

    # Second instance retrieves existing key
    ledger2 = AuditLedger(log_path=log_file, checkpoint_path=cp_file)
    key2 = ledger2.master_key

    assert key1 == key2

