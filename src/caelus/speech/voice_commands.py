"""Voice Stop Guard, fast-path OS command router, and spoken confirmation helper."""

from __future__ import annotations

import asyncio
import re
from typing import Any, Callable, Dict, Optional, Tuple

from caelus.tools.uia import signal_abort_event

_STOP_PHRASE_RE = re.compile(
    r"^\s*(?:please\s+)?(?:stop\s+caelus|caelus\s+stop|cancel\s+action|abort\s+action|abort|stop\s+listening)\s*[.!?]*\s*$",
    re.IGNORECASE,
)

_AFFIRMATIVE_RE = re.compile(r"\b(?:yes|confirm|proceed|approved?|do\s+it|go\s+ahead)\b", re.IGNORECASE)
_NEGATIVE_RE = re.compile(r"\b(?:no|cancel|stop|deny|abort|don'?t)\b", re.IGNORECASE)


class VoiceStopGuard:
    """Detects exact/anchored abort voice commands without false-positives on normal phrases."""

    @staticmethod
    def is_stop_phrase(transcript: str) -> bool:
        return bool(_STOP_PHRASE_RE.match((transcript or "").strip()))

    @staticmethod
    def trigger_abort(
        user_sid: Optional[str] = None,
        voice_pipeline: Optional[Any] = None,
    ) -> bool:
        """Signals Win32 UIA abort event (<10ms) and interrupts active voice playback."""
        try:
            signal_abort_event(user_sid)
        except Exception:
            pass
        if voice_pipeline is not None and hasattr(voice_pipeline, "interrupt"):
            try:
                res = voice_pipeline.interrupt()
                if asyncio.iscoroutine(res):
                    try:
                        loop = asyncio.get_running_loop()
                        loop.create_task(res)
                    except RuntimeError:
                        pass
            except Exception:
                pass
        return True


class VoiceCommandRouter:
    """Maps direct OS/desktop voice phrases into ExecutionFirewall-gated tool calls."""

    _OPEN_FOCUS_RE = re.compile(r"^\s*(?:open|focus|switch\s+to)\s+([a-zA-Z0-9 _.-]{2,40})\s*$", re.IGNORECASE)
    _SCROLL_RE = re.compile(r"^\s*scroll\s+(up|down|left|right)\s*$", re.IGNORECASE)
    _SCREEN_RE = re.compile(r"^\s*(?:look\s+at\s+(?:my\s+)?screen|take\s+(?:a\s+)?screenshot)\s*$", re.IGNORECASE)
    _CLIP_READ_RE = re.compile(r"^\s*read\s+(?:my\s+)?clipboard\s*$", re.IGNORECASE)

    @classmethod
    def match(cls, transcript: str) -> Optional[Tuple[str, Dict[str, Any]]]:
        text = (transcript or "").strip()
        if not text:
            return None
        m_focus = cls._OPEN_FOCUS_RE.match(text)
        if m_focus:
            return ("focus_application", {"window_title": m_focus.group(1).strip()})
        m_scroll = cls._SCROLL_RE.match(text)
        if m_scroll:
            return ("uia_scroll", {"x": 500, "y": 500, "direction": m_scroll.group(1).lower(), "clicks": 3})
        if cls._SCREEN_RE.match(text):
            return ("screen_som_annotate", {"monitor_index": 0, "max_marks": 30})
        if cls._CLIP_READ_RE.match(text):
            return ("clipboard_read", {"max_chars": 2000})
        return None

    @classmethod
    async def try_execute(
        cls,
        transcript: str,
        *,
        firewall: Any,
        session_id: str = "voice-ptt",
        role_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        matched = cls.match(transcript)
        if matched is None:
            return None
        tool_name, arguments = matched
        output = await firewall.execute_tool(
            tool_name=tool_name,
            arguments=arguments,
            session_id=session_id,
            role_id=role_id,
        )
        return {"tool_name": tool_name, "arguments": arguments, "output": output}


async def spoken_confirm_action(
    prompt_text: str,
    *,
    speak_fn: Callable[[str], Any],
    listen_fn: Callable[[], Any],
    pause_mic_fn: Optional[Callable[[bool], Any]] = None,
) -> bool:
    """Speaks a confirmation prompt with mic paused (preventing speaker echo self-approval), then listens."""
    if pause_mic_fn is not None:
        res = pause_mic_fn(True)
        if asyncio.iscoroutine(res):
            await res
    try:
        sp = speak_fn(prompt_text)
        if asyncio.iscoroutine(sp):
            await sp
    finally:
        if pause_mic_fn is not None:
            res = pause_mic_fn(False)
            if asyncio.iscoroutine(res):
                await res

    reply = listen_fn()
    if asyncio.iscoroutine(reply):
        reply = await reply
    text = str(reply or "").strip()
    if not text or _NEGATIVE_RE.search(text):
        return False
    return bool(_AFFIRMATIVE_RE.search(text))
