import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest

from caelus.agent.orchestrator import AgentOrchestrator, TurnCompleted
from caelus.config import CaelusConfig
from caelus.gateway.openai_compatible_provider import OpenAICompatibleProvider
from caelus.gateway.router import build_cloud_provider_from_config
from caelus.security.firewall import ExecutionFirewall
from caelus.types import ChatMessage, Role


class _GatewayAdapter:
    def __init__(self, provider):
        self._prov = provider

    async def stream_chat(self, messages, tools=None, temperature=None, max_tokens=None):
        async for ch in self._prov.stream_chat(messages, tools=tools, temperature=temperature or 0.7, max_tokens=max_tokens):
            yield ch


def test_two_tool_call_loop_preserves_thought_signature_and_extra_content(tmp_path):
    (tmp_path / "a.txt").write_text("alpha", encoding="utf-8")
    (tmp_path / "b.txt").write_text("beta", encoding="utf-8")

    captured_requests = []

    sse_turn_1 = (
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1","type":"function","extra_content":{"google":{"thought_signature":"sig_turn1_abc"}},"function":{"name":"read_file","arguments":"{\\"path\\": \\"a.txt\\"}"}}]}}]}\n\n'
        'data: [DONE]\n\n'
    ).encode("utf-8")
    sse_turn_2 = (
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_2","type":"function","thought_signature":"sig_turn2_xyz","function":{"name":"read_file","arguments":"{\\"path\\": \\"b.txt\\"}"}}]}}]}\n\n'
        'data: [DONE]\n\n'
    ).encode("utf-8")
    sse_turn_3 = (
        'data: {"choices":[{"delta":{"content":"Read alpha and beta."}}]}\n\n'
        'data: [DONE]\n\n'
    ).encode("utf-8")

    call_idx = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_requests.append(body)
        idx = call_idx["n"]
        call_idx["n"] += 1
        content = (sse_turn_1, sse_turn_2, sse_turn_3)[idx]
        return httpx.Response(200, content=content, headers={"content-type": "text/event-stream"})

    transport = httpx.MockTransport(_handler)
    client = httpx.AsyncClient(transport=transport)
    prov = OpenAICompatibleProvider(
        provider_id="gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        api_key="sk-test-fixture",
        model="gemini-2.5-flash",
        client=client,
    )
    fw = ExecutionFirewall(workspace_root=tmp_path)
    orch = AgentOrchestrator(gateway=_GatewayAdapter(prov), firewall=fw)

    async def _run():
        try:
            return [
                e
                async for e in orch.run_turn(
                    history=[ChatMessage(role=Role.USER, content="Read a.txt then b.txt")],
                    tools=fw.get_tool_definitions(),
                )
            ]
        finally:
            await client.aclose()

    events = asyncio.run(_run())
    done = [e for e in events if isinstance(e, TurnCompleted)][-1]
    assert "alpha and beta" in done.final_text
    assert len(captured_requests) == 3

    # Request 2 must send back call_1's extra_content.google.thought_signature unchanged
    req2_asst = [m for m in captured_requests[1]["messages"] if m["role"] == "assistant" and m.get("tool_calls")]
    assert len(req2_asst) == 1
    assert req2_asst[0]["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "sig_turn1_abc"}}

    # Request 3 must send back both call_1 extra_content and call_2 thought_signature unchanged
    req3_asst = [m for m in captured_requests[2]["messages"] if m["role"] == "assistant" and m.get("tool_calls")]
    assert len(req3_asst) == 2
    assert req3_asst[0]["tool_calls"][0]["extra_content"] == {"google": {"thought_signature": "sig_turn1_abc"}}
    assert req3_asst[1]["tool_calls"][0]["thought_signature"] == "sig_turn2_xyz"


@pytest.mark.asyncio
async def test_live_gemini_tool_call_round_trip(tmp_path):
    cfg_path = Path.home() / ".caelus" / "config.json"
    if not cfg_path.exists():
        pytest.skip("No ~/.caelus/config.json")
    cfg = CaelusConfig.load_from_file(cfg_path)
    prov = build_cloud_provider_from_config(cfg, provider_id="gemini")
    if not getattr(prov, "api_key", None):
        pytest.skip("No Gemini API key configured")

    (tmp_path / "live_check.txt").write_text("GEMINI_SIG_OK", encoding="utf-8")
    fw = ExecutionFirewall(workspace_root=tmp_path)
    orch = AgentOrchestrator(gateway=_GatewayAdapter(prov), firewall=fw)
    try:
        events = [
            e
            async for e in orch.run_turn(
                history=[ChatMessage(role=Role.USER, content="Read live_check.txt and reply with its exact text.")],
                tools=fw.get_tool_definitions(),
            )
        ]
        done = [e for e in events if isinstance(e, TurnCompleted)][-1]
        assert "GEMINI_SIG_OK" in done.final_text
    finally:
        await prov.aclose()
