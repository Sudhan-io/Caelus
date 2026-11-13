"""Text-to-Speech Engine supporting Piper neural synthesis and Windows SAPI5 fallback."""

import asyncio
import os
import shutil
from pathlib import Path
from typing import AsyncIterator, Dict, Optional
from shamu.protocols import TextToSpeechEngine, SpeechProcessingError


def _get_safe_subprocess_env() -> Dict[str, str]:
    """Returns a scrubbed environment map omitting ambient secrets and API keys."""
    safe_keys = {
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "TEMP",
        "TMP",
        "PATH",
        "USERPROFILE",
        "LOCALAPPDATA",
        "COMSPEC",
        "PATHEXT",
    }
    return {k: v for k, v in os.environ.items() if k.upper() in safe_keys}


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

    async def _synthesize_piper(self, text: str, timeout: float = 15.0) -> bytes:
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
                env=_get_safe_subprocess_env(),
            )
            self._active_process = process
            try:
                stdout, _ = await asyncio.wait_for(
                    process.communicate(input=text.encode("utf-8")),
                    timeout=timeout,
                )
                return stdout
            except asyncio.TimeoutError:
                try:
                    process.terminate()
                except Exception:
                    pass
                raise SpeechProcessingError("Piper TTS synthesis timed out")
            finally:
                self._active_process = None
        except Exception as e:
            self._active_process = None
            if isinstance(e, SpeechProcessingError):
                raise
            raise SpeechProcessingError(f"Piper TTS synthesis failed: {e}") from e

    async def _speak_windows_sapi(self, text: str, timeout: float = 15.0) -> bytes:
        """Fallback synthesis using native Windows System.Speech synthesizer via stdin."""
        if not text.strip():
            return b""

        # Pass a fixed script that reads text from stdin to prevent PowerShell injection
        ps_cmd = (
            "$ErrorActionPreference = 'Stop'; "
            "[Console]::InputEncoding = [System.Text.Encoding]::UTF8; "
            "Add-Type -AssemblyName System.Speech; "
            "$synth = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$synthText = [Console]::In.ReadToEnd(); "
            "if ($synthText) { $synth.Speak($synthText) }"
        )
        try:
            process = await asyncio.create_subprocess_exec(
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                ps_cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                env=_get_safe_subprocess_env(),
            )
            self._active_process = process
            try:
                await asyncio.wait_for(
                    process.communicate(input=text.encode("utf-8")),
                    timeout=timeout,
                )
            except asyncio.TimeoutError:
                try:
                    process.terminate()
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(process.wait(), timeout=2.0)
                except Exception:
                    try:
                        process.kill()
                    except Exception:
                        pass
            finally:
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
        piper_exists = Path(self.piper_path).is_file() or bool(shutil.which(self.piper_path)) or self.piper_path.endswith(".exe")
        if piper_exists:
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

