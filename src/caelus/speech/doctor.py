"""Voice pipeline end-to-end diagnostic runner (`caelus voice doctor`)."""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any, Dict, List, Optional

from caelus.config import CaelusConfig, get_config

logger = logging.getLogger(__name__)


def list_audio_devices_info() -> Dict[str, Any]:
    """Enumerates input and output audio devices via sounddevice."""
    try:
        import sounddevice as sd
        devices = sd.query_devices()
        default_pair = sd.default.device  # (input_idx, output_idx)
        def_in = int(default_pair[0]) if default_pair[0] is not None else -1
        def_out = int(default_pair[1]) if default_pair[1] is not None else -1
        inputs: List[Dict[str, Any]] = []
        outputs: List[Dict[str, Any]] = []
        for idx, d in enumerate(devices):
            entry = {
                "index": idx,
                "name": str(d.get("name", f"Device {idx}")),
                "max_input_channels": int(d.get("max_input_channels", 0) or 0),
                "max_output_channels": int(d.get("max_output_channels", 0) or 0),
                "default_samplerate": float(d.get("default_samplerate", 16000) or 16000),
                "is_default_input": idx == def_in,
                "is_default_output": idx == def_out,
            }
            if entry["max_input_channels"] > 0:
                inputs.append(entry)
            if entry["max_output_channels"] > 0:
                outputs.append(entry)
        return {
            "passed": len(inputs) > 0 and len(outputs) > 0,
            "default_input_index": def_in,
            "default_input_name": next((d["name"] for d in inputs if d["index"] == def_in), None),
            "default_output_index": def_out,
            "default_output_name": next((d["name"] for d in outputs if d["index"] == def_out), None),
            "input_devices": inputs,
            "output_devices": outputs,
        }
    except Exception as exc:
        return {
            "passed": False,
            "error": str(exc),
            "input_devices": [],
            "output_devices": [],
        }


def list_available_voices_info(cfg: Optional[CaelusConfig] = None) -> Dict[str, Any]:
    """Lists available Kokoro and Windows SAPI5 voices."""
    active_cfg = cfg or get_config()
    kokoro_voices: List[Dict[str, str]] = []
    sapi5_voices: List[Dict[str, str]] = []
    errors: List[str] = []

    try:
        from caelus.speech.tts import _find_kokoro_voices_path
        import numpy as np
        vpath = _find_kokoro_voices_path(getattr(active_cfg.speech, "tts_voices_path", None))
        if vpath and vpath.is_file():
            with np.load(str(vpath), allow_pickle=False) as data:
                for name in sorted(data.files):
                    kokoro_voices.append({"id": name, "name": name, "engine": "kokoro"})
    except Exception as exc:
        errors.append(f"kokoro_voices: {exc}")

    try:
        import pyttsx3
        eng = pyttsx3.init()
        for v in eng.getProperty("voices") or []:
            sapi5_voices.append({
                "id": str(getattr(v, "id", "")),
                "name": str(getattr(v, "name", "")),
                "engine": "sapi5",
            })
        try:
            eng.stop()
        except Exception:
            pass
    except Exception:
        try:
            import json
            import subprocess
            import sys
            ps_cmd = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                "@($s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }) | ConvertTo-Json -Compress"
            )
            run_kwargs: Dict[str, Any] = {
                "stderr": subprocess.DEVNULL,
                "stdin": subprocess.DEVNULL,
                "text": True,
                "timeout": 5.0,
            }
            if sys.platform == "win32":
                run_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
                **run_kwargs,
            ).strip()
            if out:
                names = json.loads(out)
                if isinstance(names, str):
                    names = [names]
                for nm in names:
                    sapi5_voices.append({"id": str(nm), "name": str(nm), "engine": "sapi5"})
        except Exception as exc2:
            errors.append(f"sapi5_voices: {exc2}")

    return {
        "kokoro_voices": kokoro_voices,
        "sapi5_voices": sapi5_voices,
        "total_voices": len(kokoro_voices) + len(sapi5_voices),
        "errors": errors,
    }


def _compute_pcm16_rms(pcm_bytes: bytes) -> Dict[str, Any]:
    if not pcm_bytes:
        return {"rms": 0.0, "peak": 0, "samples": 0}
    try:
        import numpy as np
        arr = np.frombuffer(pcm_bytes, dtype=np.int16)
        if arr.size == 0:
            return {"rms": 0.0, "peak": 0, "samples": 0}
        rms = float(np.sqrt(np.mean(arr.astype(np.float64) ** 2)))
        peak = int(np.max(np.abs(arr)))
        return {"rms": round(rms, 2), "peak": peak, "samples": int(arr.size)}
    except Exception:
        import array
        arr = array.array("h")
        arr.frombytes(pcm_bytes[: len(pcm_bytes) - (len(pcm_bytes) % 2)])
        if not arr:
            return {"rms": 0.0, "peak": 0, "samples": 0}
        sq = sum(x * x for x in arr)
        rms = math.sqrt(sq / len(arr))
        peak = max(abs(x) for x in arr)
        return {"rms": round(rms, 2), "peak": peak, "samples": len(arr)}


async def run_voice_doctor(
    cfg: Optional[CaelusConfig] = None,
    record_seconds: float = 3.0,
) -> Dict[str, Any]:
    """Runs end-to-end voice diagnostics across devices, mic, VAD, STT, TTS, and voices."""
    active_cfg = cfg or get_config()
    sp = active_cfg.speech
    report: Dict[str, Any] = {
        "overall_passed": False,
        "devices": {},
        "mic_capture": {},
        "vad": {},
        "stt": {},
        "tts": {},
        "voices": {},
    }

    # 1. Devices
    dev_info = await asyncio.to_thread(list_audio_devices_info)
    report["devices"] = dev_info

    # 2. Record 3s from mic
    pcm_bytes = b""
    sample_rate = 16000
    in_dev = getattr(sp, "input_device", None)

    def _record_mic() -> Dict[str, Any]:
        import sounddevice as sd
        t0 = time.perf_counter()
        n_frames = max(512, int(sample_rate * record_seconds))
        try:
            rec = sd.rec(
                n_frames,
                samplerate=sample_rate,
                channels=1,
                dtype="int16",
                device=in_dev,
                blocking=True,
            )
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            raw = rec.tobytes()
            stats = _compute_pcm16_rms(raw)
            privacy_block = stats["samples"] > 0 and stats["peak"] == 0 and stats["rms"] == 0.0
            return {
                "passed": stats["samples"] > 0 and not privacy_block,
                "duration_ms": elapsed_ms,
                "rms": stats["rms"],
                "peak": stats["peak"],
                "samples": stats["samples"],
                "mic_privacy_blocked": privacy_block,
                "warning": "All-zero audio frames: Windows microphone privacy setting or mute switch may be blocking input." if privacy_block else None,
                "_pcm": raw,
            }
        except Exception as exc:
            err_s = str(exc)
            priv = any(k in err_s.lower() for k in ("access", "denied", "privacy", "permission", "unanticipated host error"))
            return {
                "passed": False,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "rms": 0.0,
                "peak": 0,
                "samples": 0,
                "mic_privacy_blocked": priv,
                "error": err_s,
                "_pcm": b"",
            }

    try:
        mic_res = await asyncio.wait_for(asyncio.to_thread(_record_mic), timeout=max(8.0, record_seconds + 6.0))
    except asyncio.TimeoutError:
        mic_res = {
            "passed": False,
            "duration_ms": round((record_seconds + 6.0) * 1000.0, 2),
            "rms": 0.0,
            "peak": 0,
            "samples": 0,
            "mic_privacy_blocked": False,
            "error": "Mic capture timed out (sounddevice stream hung)",
            "_pcm": b"",
        }
    pcm_bytes = mic_res.pop("_pcm", b"")
    report["mic_capture"] = mic_res

    # 3. VAD check
    def _check_vad() -> Dict[str, Any]:
        from caelus.speech.vad import VoiceActivityDetector, VADState
        t0 = time.perf_counter()
        try:
            vad = VoiceActivityDetector(
                sample_rate=sample_rate,
                trailing_silence_ms=getattr(sp, "vad_trailing_silence_ms", 400),
                model_path=getattr(sp, "vad_model_path", None),
            )
            backend = "silero_onnx" if vad._session is not None else "energy_fallback"
            frame_bytes = 512 * 2  # 32ms @ 16kHz int16
            total_frames = 0
            speech_frames = 0
            for off in range(0, len(pcm_bytes) - frame_bytes + 1, frame_bytes):
                chunk = pcm_bytes[off : off + frame_bytes]
                _, st = vad.process_chunk(chunk)
                total_frames += 1
                if st == VADState.SPEAKING:
                    speech_frames += 1
            return {
                "passed": total_frames > 0,
                "backend": backend,
                "frames_processed": total_frames,
                "speech_frames": speech_frames,
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        except Exception as exc:
            return {
                "passed": False,
                "error": str(exc),
                "duration_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

    report["vad"] = await asyncio.to_thread(_check_vad)

    # 4. STT model check & transcription timing
    stt_res: Dict[str, Any] = {
        "passed": False,
        "model_size": getattr(sp, "stt_model_size", "base.en"),
        "load_ms": 0.0,
        "transcribe_ms": 0.0,
        "transcript": "",
    }
    try:
        from caelus.speech.stt import FasterWhisperSTT
        stt = FasterWhisperSTT(
            model_size=getattr(sp, "stt_model_size", "base.en"),
            cpu_threads=getattr(sp, "stt_cpu_threads", 4),
        )
        stt_res["available"] = stt.is_available
        t_load0 = time.perf_counter()
        await asyncio.wait_for(asyncio.to_thread(stt._get_model), timeout=20.0)
        stt_res["load_ms"] = round((time.perf_counter() - t_load0) * 1000.0, 2)

        probe_pcm = pcm_bytes if pcm_bytes else (b"\x00\x00" * sample_rate)
        t_tr0 = time.perf_counter()
        text = await asyncio.wait_for(stt.transcribe(probe_pcm, sample_rate=sample_rate), timeout=20.0)
        stt_res["transcribe_ms"] = round((time.perf_counter() - t_tr0) * 1000.0, 2)
        stt_res["transcript"] = text
        stt_res["passed"] = True
    except Exception as exc:
        stt_res["error"] = str(exc)
    report["stt"] = stt_res

    # 5. TTS synthesize "hello" and play on output device
    async def _check_tts() -> Dict[str, Any]:
        from caelus.speech.tts import TextToSpeech, _find_kokoro_model_path, _find_kokoro_voices_path
        t0 = time.perf_counter()
        out_dev = getattr(sp, "output_device", None)
        kokoro_m = _find_kokoro_model_path(getattr(sp, "tts_model_path", None))
        kokoro_v = _find_kokoro_voices_path(getattr(sp, "tts_voices_path", None))
        try:
            tts = TextToSpeech(
                voice=getattr(sp, "tts_voice", "af_heart"),
                speed=getattr(sp, "tts_speed", 1.0),
                sample_rate=getattr(sp, "tts_sample_rate", 24000),
                model_path=getattr(sp, "tts_model_path", None),
                voices_path=getattr(sp, "tts_voices_path", None),
            )
            t_s0 = time.perf_counter()
            chunks: List[bytes] = []
            async for ch in tts.synthesize_stream("hello"):
                if ch:
                    chunks.append(ch)
            audio_bytes = b"".join(chunks)
            synth_ms = round((time.perf_counter() - t_s0) * 1000.0, 2)
            engine = (
                "kokoro"
                if (tts.is_kokoro_available and tts.active_engine != "sapi5" and not tts._kokoro_failed)
                else ("piper" if (tts.is_piper_available and tts.active_engine == "piper") else "sapi5")
            )
            play_ms = 0.0
            if audio_bytes:
                import numpy as np
                import sounddevice as sd
                t_p0 = time.perf_counter()
                pcm_arr = np.frombuffer(audio_bytes, dtype=np.int16)
                await asyncio.to_thread(
                    sd.play, pcm_arr, samplerate=tts.sample_rate, device=out_dev, blocking=True
                )
                play_ms = round((time.perf_counter() - t_p0) * 1000.0, 2)
            elif engine == "sapi5":
                # _speak_windows_sapi already played directly
                play_ms = synth_ms
            return {
                "passed": bool(audio_bytes) or engine == "sapi5",
                "engine": engine,
                "voice": tts.voice,
                "kokoro_model_found": str(kokoro_m) if kokoro_m else None,
                "kokoro_voices_found": str(kokoro_v) if kokoro_v else None,
                "synth_ms": synth_ms,
                "play_ms": play_ms,
                "audio_bytes": len(audio_bytes),
                "fallback_reason": tts.last_fallback_reason,
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
        except Exception as exc:
            return {
                "passed": False,
                "engine": "error",
                "kokoro_model_found": str(kokoro_m) if kokoro_m else None,
                "kokoro_voices_found": str(kokoro_v) if kokoro_v else None,
                "error": str(exc),
                "total_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

    try:
        report["tts"] = await asyncio.wait_for(_check_tts(), timeout=20.0)
    except asyncio.TimeoutError:
        report["tts"] = {"passed": False, "engine": "timeout", "error": "TTS synth/playback timed out after 20s"}

    # 6. List available voices
    try:
        report["voices"] = await asyncio.wait_for(asyncio.to_thread(list_available_voices_info, active_cfg), timeout=10.0)
    except asyncio.TimeoutError:
        report["voices"] = {"kokoro_voices": [], "sapi5_voices": [], "total_voices": 0, "errors": ["voice listing timed out"]}

    report["overall_passed"] = bool(
        report["devices"].get("passed")
        and report["mic_capture"].get("passed")
        and report["vad"].get("passed")
        and report["stt"].get("passed")
        and report["tts"].get("passed")
    )
    return report
