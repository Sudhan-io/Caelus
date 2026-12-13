"""Tests for Milestone C (E-03 + E-04) & Milestone D (E-05): Desktop primitives, SoM grounding, and Voice."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, Dict

import pytest
from PIL import Image

from caelus.companions.roles import SpecialistRoleId, get_specialist_role
from caelus.security.approval_manager import ApprovalManager, ApprovalResponse
from caelus.security.firewall import TIER_1_TOOLS, TIER_2_TOOLS, TIER_3_TOOLS, ExecutionFirewall
from caelus.security.permission_explainer import explain_permission_sync
from caelus.security.tool_registry import ToolRegistry
from caelus.tasks.executor import TaskExecutor
from caelus.tools.ocr import WindowsOcrEngine
from caelus.tools.som_grounding import SomGroundingEngine, verify_visual_change
from caelus.tools.uia import _resolve_vk, uia_click_element, uia_hotkey
from caelus.types import PermissionTier


def _make_png(color: tuple[int, int, int] = (20, 30, 50), size: tuple[int, int] = (320, 180)) -> bytes:
    img = Image.new("RGB", size, color)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_primitives_tier3_registry_firewall_and_roles(tmp_path: Path) -> None:
    reg = ToolRegistry()
    for t3 in ("uia_scroll", "uia_drag", "uia_hotkey", "uia_click_mark"):
        cap = reg.get(t3)
        assert cap is not None
        assert cap.tier == PermissionTier.TIER_3_HIGH_IMPACT
        assert cap.requires_double_confirmation is True
        assert t3 in TIER_3_TOOLS
        assert not get_specialist_role(SpecialistRoleId.SCHOLAR).allows_tool(t3, PermissionTier.TIER_3_HIGH_IMPACT)[0]
        assert not get_specialist_role(SpecialistRoleId.ADVISOR).allows_tool(t3, PermissionTier.TIER_3_HIGH_IMPACT)[0]
        assert not get_specialist_role(SpecialistRoleId.COMPANION).allows_tool(t3, PermissionTier.TIER_3_HIGH_IMPACT)[0]
        assert get_specialist_role(SpecialistRoleId.ARCHITECT).allows_tool(t3, PermissionTier.TIER_3_HIGH_IMPACT)[0]

    assert "clipboard_read" in TIER_1_TOOLS
    assert "screen_som_annotate" in TIER_1_TOOLS
    assert "clipboard_write" in TIER_2_TOOLS

    click_cap = reg.get("uia_click_element")
    assert click_cap is not None
    assert "double" in click_cap.parameters_schema["properties"]["button"]["enum"]

    class _DummyFW:
        workspace_root = tmp_path
        registry = reg

    ex = TaskExecutor(firewall=_DummyFW(), workspace_root=tmp_path)  # type: ignore[arg-type]
    for tool_name in ("uia_scroll", "uia_drag", "uia_hotkey", "uia_click_mark", "clipboard_write"):
        assert ex.requires_approval(tool_name) is True

    assert _resolve_vk("ctrl") == 0x11
    assert _resolve_vk("f5") == 0x74
    with pytest.raises(ValueError):
        _resolve_vk("nonexistent_key_xyz")
    with pytest.raises(ValueError):
        uia_hotkey(["ctrl", "alt", "shift", "win", "x"])
    with pytest.raises(ValueError):
        uia_click_element(10, 10, button="middle")


@pytest.mark.asyncio
async def test_som_grounding_ocr_boxes_visual_diff_and_pre_approval_resolution(tmp_path: Path) -> None:
    png_a = _make_png((20, 30, 50))
    png_b = _make_png((220, 220, 220))

    same_res = verify_visual_change(png_a, png_a)
    assert same_res["changed"] is False
    diff_res = verify_visual_change(png_a, png_b)
    assert diff_res["changed"] is True
    assert diff_res["changed_ratio"] > 0.5

    img_path = tmp_path / "frame.png"
    img_path.write_bytes(png_a)
    ocr = WindowsOcrEngine(
        ocr_boxes_backend=lambda _p: [{"text": "Submit", "left": 120, "top": 80, "width": 60, "height": 24}]
    )
    boxes = ocr.extract_boxes_from_image(img_path)
    assert len(boxes) == 1
    assert boxes[0]["text"] == "Submit"

    engine = SomGroundingEngine()
    res = engine.annotate(
        png_a,
        uia_elements=[{"name": "Settings", "rect": [20, 20, 90, 50]}],
        ocr_boxes=boxes,
    )
    payload = res.to_tool_payload()
    assert payload["_multimodal_image_url"].startswith("data:image/png;base64,")
    assert payload["mark_count"] == 2
    assert engine.resolve_mark(1)["label"] == "Settings"
    assert engine.resolve_mark(2)["x"] == 150

    seen_approval_args: Dict[str, Any] = {}

    async def _approve_handler(req: Any) -> ApprovalResponse:
        seen_approval_args.update(dict(req.arguments or {}))
        return ApprovalResponse(request_id=req.request_id, approved=True, double_confirmed=True)

    mgr = ApprovalManager()
    mgr.handler = _approve_handler
    fw = ExecutionFirewall(
        workspace_root=tmp_path,
        approval_manager=mgr,
    )
    fw.executor._som_engine = engine  # type: ignore[attr-defined]
    auth_call = await fw.authorize_tool_call(
        "uia_click_mark",
        {"mark_id": 2, "button": "left"},
        session_id="som-test",
    )
    assert seen_approval_args.get("x") == 150
    assert seen_approval_args.get("y") == 92
    assert auth_call.arguments["x"] == 150
    assert auth_call.arguments["y"] == 92

    expl = explain_permission_sync("uia_click_mark", seen_approval_args, PermissionTier.TIER_3_HIGH_IMPACT)
    assert "mark_id=2" in expl.explanation
