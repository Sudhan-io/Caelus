"""Tests for Phase 5 Screen Vision, Multimodal Safety, Tier 3 UIA & Double Confirmation."""

import os
import time
from typing import AsyncIterator, List

import pytest

from caelus.config import MemoryConfig
from caelus.core.service import _ScopedGatewayProxy
from caelus.gateway.router import ModelGateway, RoutingPolicy
from caelus.memory.context_compactor import ContextCompactor, estimate_message_tokens
from caelus.memory.hybrid import extract_user_query, sanitize_memory_content
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.protocols import CaelusError, PermissionDeniedError
from caelus.security.audit_ledger import sanitize_audit_arguments
from caelus.tools.uia import (
    is_abort_signaled,
    open_or_create_abort_event,
    reset_abort_event,
    signal_abort_event,
    verify_target_not_self_or_protected,
)
from caelus.tools.vision_capture import DisplayCoordinateTransform, encode_bgra_to_png
from caelus.types import ChatChunk, ChatMessage, Role


def test_display_coordinate_transform_and_png_encoder():
    xf = DisplayCoordinateTransform(
        origin_x=1920,
        origin_y=0,
        width_phys=2560,
        height_phys=1440,
        scale_factor=1.25,
    )
    lx, ly = xf.physical_to_logical(3200, 720)
    assert lx == 1024.0
    assert ly == 576.0
    assert xf.logical_to_physical(lx, ly) == (3200, 720)

    nx, ny = xf.physical_to_vlm_normalized(3200, 720)
    assert (nx, ny) == (500, 500)
    assert xf.vlm_normalized_to_physical(500, 500) == (3200, 720)

    # 2x2 BGRA PNG
    png = encode_bgra_to_png(b"\x00\x00\xff\xff" * 4, 2, 2)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert b"IHDR" in png and b"IEND" in png


@pytest.mark.asyncio
async def test_cloud_vision_blocked_without_consent_and_proxy_isolated():
    class _FailingLocal:
        async def stream_chat(self, _messages, **_kwargs) -> AsyncIterator[ChatChunk]:
            raise CaelusError("model does not support vision")
            yield ChatChunk()

    class _Cloud:
        async def stream_chat(self, _messages, _tools=None, _temperature=0.7, _max_tokens=None, **_kwargs) -> AsyncIterator[ChatChunk]:
            yield ChatChunk(text_delta="cloud-ok", finish_reason="stop")

    gw = ModelGateway(
        ollama_provider=_FailingLocal(),  # type: ignore[arg-type]
        openrouter_provider=_Cloud(),  # type: ignore[arg-type]
        policy=RoutingPolicy.LOCAL_ONLY,
    )
    proxy = _ScopedGatewayProxy(gw, RoutingPolicy.AUTO_FALLBACK, allow_cloud_vision=False)
    img_msgs = [
        ChatMessage(
            role=Role.USER,
            content=[
                {"type": "text", "text": "What is on screen?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
            ],
        )
    ]

    with pytest.raises(CaelusError, match="allow_cloud_vision"):
        async for _ in proxy.stream_chat(img_msgs):
            pass

    # Shared gateway policy was NOT mutated
    assert gw.policy == RoutingPolicy.LOCAL_ONLY

    # Explicit consent allows cloud vision
    consent_proxy = _ScopedGatewayProxy(gw, RoutingPolicy.AUTO_FALLBACK, allow_cloud_vision=True)
    chunks = [c.text_delta async for c in consent_proxy.stream_chat(img_msgs) if c.text_delta]
    assert any("cloud-ok" in c for c in chunks)


@pytest.mark.asyncio
async def test_multimodal_compactor_hybrid_and_sqlite_safety(tmp_path):
    mm_msg = ChatMessage(
        role=Role.USER,
        content=[
            {"type": "text", "text": "Inspect this"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + "A" * 5000}},
        ],
    )
    toks = estimate_message_tokens(mm_msg)
    assert 1500 < toks < 1600  # image cost ~1536 + small text, NOT raw base64 length

    assert extract_user_query(mm_msg.content).startswith("Inspect this")
    assert sanitize_memory_content(mm_msg.content).startswith("Inspect this")

    mem_cfg = MemoryConfig(db_path=str(tmp_path / "mem.db"))
    store = SQLiteMemoryStore(mem_cfg)
    compactor = ContextCompactor(store=store, config=mem_cfg)
    res_micro = compactor.micro_compact([mm_msg])
    assert len(res_micro) == 1

    await store.save_session("s1", [mm_msg])
    loaded = await store.load_session("s1")
    assert len(loaded) == 1
    assert isinstance(loaded[0].content, str)
    assert "[Image]" in loaded[0].content
    assert "AAAA" not in loaded[0].content
    store.close()


def test_uia_anti_clickjacking_abort_and_audit_redaction():
    # Self-PID / blocked-HWND guard
    with pytest.raises(PermissionDeniedError):
        verify_target_not_self_or_protected(12345, blocked_hwnds=[12345])

    # <10ms hardware abort event
    sid = f"test-{os.getpid()}"
    reset_abort_event(sid)
    h = open_or_create_abort_event(sid)
    try:
        assert is_abort_signaled(h) is False
        t0 = time.perf_counter()
        assert signal_abort_event(sid) is True
        assert is_abort_signaled(h) is True
        assert (time.perf_counter() - t0) < 0.01
    finally:
        reset_abort_event(sid)
        if h:
            import ctypes
            ctypes.WinDLL("kernel32", use_last_error=True).CloseHandle(h)

    # uia_type_field text redaction
    scrubbed = sanitize_audit_arguments(
        {"x": 100, "y": 200, "text": "my-secret-password"},
        tool_name="uia_type_field",
    )
    assert scrubbed["x"] == 100
    assert scrubbed["text"] == "[REDACTED]"
