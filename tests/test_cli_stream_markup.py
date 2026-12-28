"""Regression test for unescaped Rich markup in streamed LLM deltas."""

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from caelus.cli import CaelusREPL


@pytest.mark.asyncio
async def test_execute_turn_streams_unescaped_brackets_without_markup_error() -> None:
    buf = io.StringIO()
    cli = object.__new__(CaelusREPL)
    cli.console = Console(file=buf, force_terminal=False, no_color=True)
    cli.session_id = "sess-1"
    cli.policy = None
    cli.allow_cloud_fallback = False
    cli.local_model = None
    cli.fallback_model = None
    cli.cloud_provider = None
    cli.role_id = None
    cli.companion_id = None
    cli.voice_mode = False
    cli.client = SimpleNamespace(
        stream_turn=lambda **kw: iter(["Array[0] ", "[/invalid] ", "[bold red]unclosed"])
    )

    await cli.execute_turn("hello")
    out = buf.getvalue()
    assert "Array[0]" in out
    assert "[/invalid]" in out
    assert "[bold red]unclosed" in out
