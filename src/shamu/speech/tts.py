"""Text-to-Speech Engine supporting Piper neural synthesis and Windows SAPI5 fallback."""

import asyncio
from pathlib import Path
from typing import AsyncIterator, Optional
from shamu.protocols import TextToSpeechEngine, SpeechProcessingError


class TextToSpeech(TextToSpeechEngine):
    """Synthesizes text to speech using Piper (primary) or Windows SAPI5 (fallback)."""

    def __init__(
        self,
        piper_binary_path: Optional[str] = None,
        model_path: Optional[str] = None,
    ):
        self.piper_path = piper_binary_path or "piper.exe"
        self.model_path = model_path
        self._active_process: Optional[asyncio.subprocess.Process] = None
        self._stopped = False

    async def _synthesize_piper(self, text: str) -> bytes:
        """Executes Piper as a clean OS subprocess over standard I/O pipes."""
        cmd = [self.piper_path]
        if self.model_path:
            cmd.extend(["--model", self.model_path])
        cmd.append("--output-raw")

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._active_process = process
            stdout, _ = await process.communicate(input=text.encode("utf-8"))
            self._active_process = None
            return stdout
        except Exception as e:
            self._active_process = None
            raise SpeechProcessingError(f"Piper TTS synthesis failed: {e}") from e

    async def _speak_windows_sapi(self, text: str) -> bytes:
        """Fallback synthesis using native Windows System.Speech synthesizer."""
        # Sanitize single quotes for powershell execution
        clean_text = text.replace("'", "''")
        ps_cmd = (
            f"Add-Type -AssemblyName System.Speech; "
            f"$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$synth.Speak('{clean_text}')"
        )
        try:
            process = await asyncio.create_subprocess_exec(
                "powershell.exe",
                "-NoProfile",
                "-Command",
                ps_cmd,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            self._active_process = process
            await process.wait()
            self._active_process = None
            return b""
        except Exception:
            self._active_process = None
            return b""

    async def synthesize_stream(self, text: str) -> AsyncIterator[bytes]:
        """Synthesizes text and yields audio bytes."""
        if not text.strip():
            return

        self._stopped = False
        # If piper binary is available, synthesize raw PCM/WAV
        if Path(self.piper_path).exists() or self.piper_path.endswith(".exe"):
            try:
                audio_bytes = await self._synthesize_piper(text)
                if not self._stopped and audio_bytes:
                    yield audio_bytes
                return
            except Exception:
                pass

        # Fallback to Windows SAPI5
        await self._speak_windows_sapi(text)

    async def stop(self) -> None:
        """Cancels active speech output immediately (Barge-In)."""
        self._stopped = True
        if self._active_process is not None:
            try:
                self._active_process.terminate()
            except Exception:
                pass
            self._active_process = None
