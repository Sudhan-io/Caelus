"""Phase 11 tests: Safe-mode recovery startup, secret-scrubbed diagnostics export, and version sync."""

from __future__ import annotations

import json
from pathlib import Path
import zipfile

import pytest

from caelus.config import CaelusConfig
from caelus.core.service import CaelusCoreService


@pytest.mark.asyncio
async def test_phase11_safe_mode_initializes_tombstone_and_blocks_memory(tmp_path: Path) -> None:
    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path / "data")
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False, safe_mode=True)
    await svc.start()
    try:
        assert svc.is_running is True
        assert svc.safe_mode is True
        assert svc.quarantine_mode is True
        assert svc.tombstone_ledger is not None
        assert svc.memory_store is None
        assert svc.health_check()["safe_mode"] is True
    finally:
        await svc.stop()


def test_phase11_diagnostics_export_scrubs_secrets(tmp_path: Path) -> None:
    cfg = CaelusConfig(workspace_root=tmp_path, data_dir=tmp_path / "data")
    logs_dir = cfg.data_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    (logs_dir / "caelus.log").write_text(
        "INFO ok\nAuthorization: Bearer sk-or-v1-supersecret12345678901234567890\n",
        encoding="utf-8",
    )
    svc = CaelusCoreService(cfg=cfg, enforce_mutex=False, safe_mode=True)
    out_zip = tmp_path / "diag.zip"
    res = svc.export_diagnostics(output_path=str(out_zip))
    assert out_zip.is_file()
    assert res["size_bytes"] > 0

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert {"manifest.json", "health.json", "security.json", "logs/caelus.log"}.issubset(names)
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest["schema_version"] == "1.0"
        log_txt = zf.read("logs/caelus.log").decode("utf-8")
        assert "supersecret1234567890" not in log_txt
