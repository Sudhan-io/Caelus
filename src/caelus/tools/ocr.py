"""Lightweight Windows-native OCR engine with <150MB RAM footprint and untrusted-text wrapping."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from caelus.security.injection_guard import InjectionClassifier

logger = logging.getLogger(__name__)

_WINRT_OCR_PS_SCRIPT = r"""
param([string]$ImgPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImgPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { Write-Output ''; exit 0 }
$res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
Write-Output $res.Text
""".strip()


_WINRT_OCR_BOXES_PS_SCRIPT = r"""
param([string]$ImgPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($ImgPath)) ([Windows.Storage.StorageFile])
$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
$decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if ($null -eq $engine) { Write-Output '[]'; exit 0 }
$res = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$items = @()
foreach ($line in $res.Lines) {
    $words = $line.Words
    if ($words.Count -eq 0) { continue }
    $minX = ($words | ForEach-Object { $_.BoundingRect.X } | Measure-Object -Minimum).Minimum
    $minY = ($words | ForEach-Object { $_.BoundingRect.Y } | Measure-Object -Minimum).Minimum
    $maxX = ($words | ForEach-Object { $_.BoundingRect.X + $_.BoundingRect.Width } | Measure-Object -Maximum).Maximum
    $maxY = ($words | ForEach-Object { $_.BoundingRect.Y + $_.BoundingRect.Height } | Measure-Object -Maximum).Maximum
    $items += @{
        text = $line.Text
        left = [int][Math]::Round($minX)
        top = [int][Math]::Round($minY)
        width = [int][Math]::Round($maxX - $minX)
        height = [int][Math]::Round($maxY - $minY)
    }
}
$items | ConvertTo-Json -Compress
""".strip()


class WindowsOcrEngine:
    """Windows 11 native WinRT OcrEngine wrapper (zero heavy resident ML weights)."""

    def __init__(
        self,
        ocr_backend: Optional[Callable[[Path], str]] = None,
        timeout_s: float = 12.0,
        ocr_boxes_backend: Optional[Callable[[Path], List[Dict[str, Any]]]] = None,
    ) -> None:
        self._ocr_backend = ocr_backend
        self._ocr_boxes_backend = ocr_boxes_backend
        self.timeout_s = max(2.0, float(timeout_s))
        self._classifier = InjectionClassifier()

    def extract_boxes_from_image(self, image_path: Path) -> List[Dict[str, Any]]:
        """Extracts line-level bounding boxes [{text, left, top, width, height}] for SoM grounding."""
        path = Path(image_path).resolve()
        if not path.exists():
            raise FileNotFoundError(f"OCR image not found: {path}")
        if self._ocr_boxes_backend is not None:
            return list(self._ocr_boxes_backend(path) or [])
        if sys.platform != "win32":
            return []
        with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8") as tf:
            tf.write(_WINRT_OCR_BOXES_PS_SCRIPT)
            script_path = Path(tf.name)
        try:
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-ImgPath",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
            )
            if proc.returncode != 0 or not (proc.stdout or "").strip():
                return []
            parsed = json.loads(proc.stdout.strip())
            if isinstance(parsed, dict):
                return [parsed]
            if isinstance(parsed, list):
                return [x for x in parsed if isinstance(x, dict)]
            return []
        except Exception as exc:
            logger.debug("WinRT OCR box extraction failed: %s", exc)
            return []
        finally:
            try:
                script_path.unlink(missing_ok=True)
            except OSError:
                pass

    def extract_text_from_image(self, image_path: Path, wrap_untrusted: bool = False) -> str:
        """Recognizes text from an image file and optionally wraps it in <retrieved_context>."""
        path = Path(image_path).resolve()
        if not path.exists():
            raise FileNotFoundError(f"OCR image not found: {path}")

        if self._ocr_backend is not None:
            raw_text = str(self._ocr_backend(path) or "")
        elif sys.platform == "win32":
            raw_text = self._run_winrt_ocr(path)
        else:
            raw_text = ""

        if wrap_untrusted:
            return self._classifier.wrap_untrusted_content(raw_text, source="screen_ocr", max_chars=8000)
        return raw_text.strip()

    def _run_winrt_ocr(self, image_path: Path) -> str:
        """Invokes Windows.Media.Ocr.OcrEngine via bounded PowerShell subprocess."""
        with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8") as tf:
            tf.write(_WINRT_OCR_PS_SCRIPT)
            script_path = Path(tf.name)
        try:
            proc = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_path),
                    "-ImgPath",
                    str(image_path),
                ],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
            )
            if proc.returncode != 0:
                logger.debug("WinRT OCR exited %d: %s", proc.returncode, proc.stderr.strip())
                return ""
            return (proc.stdout or "").strip()
        except Exception as exc:
            logger.debug("WinRT OCR failed: %s", exc)
            return ""
        finally:
            try:
                script_path.unlink(missing_ok=True)
            except Exception:
                pass

    def capture_and_ocr_region(
        self,
        left: int,
        top: int,
        right: int,
        bottom: int,
        wrap_untrusted: bool = True,
    ) -> str:
        """Captures a screen bounding box (clamped) and runs OCR on it."""
        if right <= left or bottom <= top:
            raise ValueError("Invalid OCR capture bounding box.")

        if self._ocr_backend is not None and sys.platform != "win32":
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                tmp_path = Path(tf.name)
            try:
                return self.extract_text_from_image(tmp_path, wrap_untrusted=wrap_untrusted)
            finally:
                tmp_path.unlink(missing_ok=True)

        from PIL import ImageGrab
        img = ImageGrab.grab(bbox=(int(left), int(top), int(right), int(bottom)), all_screens=True)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
            tmp_path = Path(tf.name)
        try:
            img.save(tmp_path, format="PNG")
            return self.extract_text_from_image(tmp_path, wrap_untrusted=wrap_untrusted)
        finally:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
