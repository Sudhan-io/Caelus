"""Windows hardware capability detector for adaptive local model & context sizing (PR-GW-06)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional
import httpx

logger = logging.getLogger(__name__)


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("sullAvailExtendedVirtual", ctypes.c_uint64),
    ]


def get_system_ram_gb() -> tuple[float, float]:
    """Returns (total_ram_gb, available_ram_gb) cleanly across Windows and fallback hosts."""
    if sys.platform == "win32":
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            stat = _MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
            if k32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                gb = 1024.0 ** 3
                return (round(stat.ullTotalPhys / gb, 2), round(stat.ullAvailPhys / gb, 2))
        except Exception as exc:
            logger.debug("GlobalMemoryStatusEx failed: %s", exc)
    try:
        import psutil
        vm = psutil.virtual_memory()
        gb = 1024.0 ** 3
        return (round(vm.total / gb, 2), round(vm.available / gb, 2))
    except Exception:
        return (8.0, 4.0)


def get_nvidia_gpus() -> List[Dict[str, Any]]:
    """Queries nvidia-smi for GPU name, total VRAM MB, and free VRAM MB."""
    gpus: List[Dict[str, Any]] = []
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        res = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            stdin=subprocess.DEVNULL,
            creationflags=flags,
        )
        if res.returncode == 0 and res.stdout:
            for line in res.stdout.strip().splitlines():
                parts = [p.strip() for p in line.split(",")]
                if len(parts) >= 3:
                    try:
                        total_mb = float(parts[1])
                        free_mb = float(parts[2])
                    except ValueError:
                        continue
                    gpus.append(
                        {
                            "name": parts[0],
                            "vram_total_gb": round(total_mb / 1024.0, 2),
                            "vram_free_gb": round(free_mb / 1024.0, 2),
                        }
                    )
    except Exception:
        pass
    return gpus


def get_ollama_running_models(ollama_url: str = "http://localhost:11434") -> List[Dict[str, Any]]:
    """Fetches currently loaded VRAM models from Ollama /api/ps."""
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            resp = client.get(f"{ollama_url.rstrip('/')}/api/ps")
            if resp.status_code == 200:
                data = resp.json()
                models = data.get("models") or []
                return [
                    {
                        "name": m.get("name"),
                        "size_vram_gb": round(float(m.get("size_vram", 0)) / (1024.0 ** 3), 2),
                    }
                    for m in models
                    if isinstance(m, dict) and m.get("name")
                ]
    except Exception:
        pass
    return []


def recommend_tier(total_ram_gb: float, vram_gb: float) -> Dict[str, Any]:
    """Maps system RAM & GPU VRAM to recommended CAELUS local inference tier."""
    if vram_gb >= 11.5 and total_ram_gb >= 24.0:
        return {
            "tier": "tier_3_workstation",
            "label": "Tier 3 — High-VRAM Workstation",
            "recommended_model": "qwen2.5:14b",
            "num_ctx": 16384,
            "recommended_max_tokens": 8192,
            "whisper_model": "medium.en",
        }
    if vram_gb >= 5.5 and total_ram_gb >= 14.0:
        return {
            "tier": "tier_2_balanced",
            "label": "Tier 2 — Dedicated GPU Balanced",
            "recommended_model": "qwen2.5:7b",
            "num_ctx": 8192,
            "recommended_max_tokens": 4096,
            "whisper_model": "small.en",
        }
    return {
        "tier": "tier_1_compact",
        "label": "Tier 1 — Compact / CPU-Friendly",
        "recommended_model": "llama3.2:3b",
        "num_ctx": 4096,
        "recommended_max_tokens": 2048,
        "whisper_model": "base.en",
    }


def estimate_model_fit(model_name: str, total_ram_gb: float, vram_gb: float) -> Optional[str]:
    """Returns a VRAM/RAM fit warning if the selected model likely exceeds hardware headroom."""
    m = re.search(r":(\d+(?:\.\d+)?)b\b", (model_name or "").lower())
    if not m:
        return None
    params_b = float(m.group(1))
    est_q4_gb = params_b * 0.65
    effective_budget = vram_gb if vram_gb > 0 else total_ram_gb * 0.6
    if est_q4_gb > effective_budget * 0.95:
        mem_kind = f"{vram_gb:.1f} GB VRAM" if vram_gb > 0 else f"{total_ram_gb:.1f} GB RAM (CPU)"
        return (
            f"Model '{model_name}' (~{est_q4_gb:.1f} GB estimated Q4 footprint) may exceed your {mem_kind}; "
            f"expect slow offloading or consider a smaller tag."
        )
    return None


def detect_hardware_profile(
    ollama_url: str = "http://localhost:11434",
    active_model: str = "llama3.2:3b",
) -> Dict[str, Any]:
    """Detects RAM, GPU VRAM, running Ollama models, and recommended local inference profile."""
    total_ram, avail_ram = get_system_ram_gb()
    gpus = get_nvidia_gpus()
    max_vram = max((g["vram_total_gb"] for g in gpus), default=0.0)
    gpu_name = gpus[0]["name"] if gpus else None
    rec = recommend_tier(total_ram, max_vram)
    warning = estimate_model_fit(active_model, total_ram, max_vram)
    return {
        "ram_total_gb": total_ram,
        "ram_available_gb": avail_ram,
        "gpu_name": gpu_name,
        "gpus": gpus,
        "vram_total_gb": max_vram,
        "running_models": get_ollama_running_models(ollama_url),
        "vram_warning": warning,
        **rec,
    }
