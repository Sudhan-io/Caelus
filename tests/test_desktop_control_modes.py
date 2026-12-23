"""Offline unit tests for screen_som_annotate fix, desktop control modes, and app exclusions (Pass #12A)."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from caelus.config import CaelusConfig, DesktopControlConfig
from caelus.protocols import PermissionDeniedError
from caelus.security.firewall import ExecutionFirewall
from caelus.tools.uia import verify_target_not_self_or_protected
from caelus.tools.vision_capture import assert_foreground_not_excluded


def _make_png_b64(size=(100, 100), color=(20, 30, 40)) -> str:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode("ascii")


@pytest.mark.asyncio
async def test_screen_som_annotate_decodes_multimodal_url_and_top_level_origin(tmp_path: Path):
    b64 = _make_png_b64()
    fake_cap = {
        "summary": "Captured monitor 1",
        "monitor_index": 1,
        "width": 100,
        "height": 100,
        "origin_x": 1920,
        "origin_y": 0,
        "_multimodal_image_url": f"data:image/png;base64,{b64}",
    }
    fake_uia = json.dumps({
        "elements": [
            {"name": "OK", "control_type": "Button", "is_password": False, "rect": [1940, 20, 2000, 60]}
        ]
    })
    fake_ocr = MagicMock()
    fake_ocr.extract_boxes_from_image.return_value = []

    fw = ExecutionFirewall(workspace_root=tmp_path)
    fw.executor._ocr_engine = fake_ocr

    with (
        patch("caelus.tools.vision_capture.capture_screen", return_value=fake_cap),
        patch("caelus.tools.uia.uia_inspect_window", return_value=fake_uia),
    ):
        res = await fw.execute_tool("screen_som_annotate", {"monitor_index": 1})

    assert res["mark_count"] == 1
    assert res["marks"]["1"]["x"] == 1970
    assert res["marks"]["1"]["y"] == 40


def test_capture_screen_blocks_excluded_foreground_app():
    with patch("caelus.tools.vision_capture.get_foreground_process_name", return_value="Bitwarden.exe"):
        with pytest.raises(PermissionDeniedError, match="desktop_control.excluded_apps"):
            assert_foreground_not_excluded(["bitwarden.exe"])


def test_uia_verify_target_blocks_excluded_app():
    fake_proc = MagicMock()
    fake_proc.name.return_value = "KeePassXC.exe"
    with (
        patch("caelus.tools.uia._get_hwnd_owner_pid", return_value=(12345, 4242, 4242)),
        patch("caelus.tools.uia._is_self_or_webview_descendant", return_value=False),
        patch("caelus.tools.uia._get_window_display_affinity", return_value=0),
        patch("caelus.tools.uia.psutil.Process", return_value=fake_proc),
    ):
        with pytest.raises(PermissionDeniedError, match="desktop_control.excluded_apps"):
            verify_target_not_self_or_protected(12345, excluded_apps=["keepassxc.exe"])


@pytest.mark.asyncio
async def test_firewall_dry_run_mode_previews_without_sendinput_or_approval(tmp_path: Path):
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        desktop_control=DesktopControlConfig(mode="dry_run"),
    )
    fw = ExecutionFirewall(workspace_root=tmp_path, config=cfg)
    req_spy = AsyncMock(side_effect=AssertionError("request_approval must not be called in dry_run"))
    fw.approval_manager.request_approval = req_spy

    with patch("caelus.tools.uia.uia_click_element") as click_spy:
        raw = await fw.execute_tool("uia_click_element", {"x": 200, "y": 300})

    click_spy.assert_not_called()
    req_spy.assert_not_awaited()
    data = json.loads(raw)
    assert data["mode"] == "dry_run"
    assert data["executed"] is False
    assert data["preview"]["x"] == 200
    assert data["preview"]["y"] == 300


@pytest.mark.asyncio
async def test_firewall_guide_mode_emits_overlay_callback_without_clicking(tmp_path: Path):
    cfg = CaelusConfig(
        workspace_root=tmp_path,
        desktop_control=DesktopControlConfig(mode="guide"),
    )
    fw = ExecutionFirewall(workspace_root=tmp_path, config=cfg)
    seen_previews = []

    async def _on_guide(preview):
        seen_previews.append(preview)

    fw.on_guide_annotation = _on_guide

    with patch("caelus.tools.uia.uia_type_field") as type_spy:
        raw = await fw.execute_tool("uia_type_field", {"x": 150, "y": 250, "text": "hello"})

    type_spy.assert_not_called()
    assert len(seen_previews) == 1
    assert seen_previews[0]["mode"] == "guide"
    assert seen_previews[0]["tool"] == "uia_type_field"
    assert seen_previews[0]["x"] == 150
    assert seen_previews[0]["y"] == 250
    data = json.loads(raw)
    assert data["executed"] is False


def test_desktop_control_config_defaults_and_roundtrip(tmp_path: Path):
    cfg = CaelusConfig(workspace_root=tmp_path)
    assert cfg.desktop_control.mode == "drive"
    assert "bitwarden.exe" in cfg.desktop_control.excluded_apps

    cfg.desktop_control.mode = "guide"
    cfg_path = tmp_path / "config.json"
    cfg.save_to_file(cfg_path)

    loaded = CaelusConfig.load_from_file(cfg_path)
    assert loaded.desktop_control.mode == "guide"
    assert "bitwarden.exe" in loaded.desktop_control.excluded_apps
