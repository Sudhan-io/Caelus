"""Regression tests for CaelusConfig.load_from_file on non-object JSON."""

import pytest

from caelus.config import CaelusConfig


@pytest.mark.parametrize("raw", ["[]", '"hello"', "123", "true", "null"])
def test_load_from_file_recovers_on_non_object_json(tmp_path, raw: str) -> None:
    cfg_path = tmp_path / "config.json"
    cfg_path.write_text(raw, encoding="utf-8")

    cfg = CaelusConfig.load_from_file(cfg_path)
    assert isinstance(cfg, CaelusConfig)
    assert (tmp_path / "config.json.corrupted").exists()
