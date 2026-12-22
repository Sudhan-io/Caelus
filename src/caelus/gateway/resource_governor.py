"""Active VRAM/RAM resource governor for local-first execution on constrained hardware.

Designed for 6GB VRAM / 16GB RAM Windows 11 systems (e.g., RTX 3050 + i5-12450HX):
- Enforces single active GPU LLM residency by unloading prior Ollama models before swap.
- Clamps context length under elevated/critical memory pressure.
- Exposes background throttling signals for consolidation, indexing, and browser/subagent concurrency.
"""

from __future__ import annotations

import asyncio
from enum import Enum
import logging
import threading
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from caelus.gateway.hardware import (
    get_nvidia_gpus,
    get_ollama_running_models,
    get_system_ram_gb,
)
from caelus.gateway.ollama_provider import is_embedding_model

logger = logging.getLogger(__name__)


class ResourcePressureLevel(str, Enum):
    """System memory and VRAM pressure classification."""

    NORMAL = "normal"
    ELEVATED = "elevated"
    CRITICAL = "critical"


class ResourceSnapshot(BaseModel):
    """Point-in-time RAM, GPU VRAM, and resident Ollama model telemetry."""

    ram_total_gb: float = Field(default=16.0)
    ram_available_gb: float = Field(default=8.0)
    ram_used_percent: float = Field(default=50.0)
    vram_total_gb: float = Field(default=0.0)
    vram_free_gb: float = Field(default=0.0)
    running_ollama_models: List[Dict[str, Any]] = Field(default_factory=list)
    pressure_level: ResourcePressureLevel = Field(default=ResourcePressureLevel.NORMAL)
    recommended_max_ctx: int = Field(default=8192)


class ResourceGovernor:
    """Coordinates GPU model residency, context clamping, and concurrency caps."""

    def __init__(
        self,
        single_gpu_model_policy: bool = True,
        ram_elevated_pct: float = 78.0,
        ram_critical_pct: float = 85.0,
        vram_elevated_free_gb: float = 1.2,
        vram_critical_free_gb: float = 0.5,
        elevated_max_ctx: int = 4096,
        critical_max_ctx: int = 2048,
        max_browser_instances: int = 1,
        max_local_subagents: int = 1,
        max_cloud_subagents: int = 3,
        snapshot_cache_ttl_sec: float = 15.0,
    ) -> None:
        self.single_gpu_model_policy = bool(single_gpu_model_policy)
        self.ram_elevated_pct = float(ram_elevated_pct)
        self.ram_critical_pct = float(ram_critical_pct)
        self.vram_elevated_free_gb = float(vram_elevated_free_gb)
        self.vram_critical_free_gb = float(vram_critical_free_gb)
        self.elevated_max_ctx = int(elevated_max_ctx)
        self.critical_max_ctx = int(critical_max_ctx)
        self.max_browser_instances = max(1, int(max_browser_instances))
        self.max_local_subagents = max(1, int(max_local_subagents))
        self.max_cloud_subagents = max(1, int(max_cloud_subagents))
        self.snapshot_cache_ttl_sec = max(0.0, float(snapshot_cache_ttl_sec))
        self._active_gpu_model: Optional[str] = None
        self._swap_lock = asyncio.Lock()
        self._snapshot_lock = threading.Lock()
        self._snapshot_cache: Dict[Optional[str], Tuple[float, ResourceSnapshot]] = {}

    @property
    def active_gpu_model(self) -> Optional[str]:
        return self._active_gpu_model

    def _classify_pressure(
        self,
        ram_used_pct: float,
        vram_total_gb: float,
        vram_free_gb: float,
    ) -> tuple[ResourcePressureLevel, int]:
        has_gpu = vram_total_gb > 0.0
        if ram_used_pct >= self.ram_critical_pct or (
            has_gpu and vram_free_gb < self.vram_critical_free_gb
        ):
            return ResourcePressureLevel.CRITICAL, self.critical_max_ctx
        if ram_used_pct >= self.ram_elevated_pct or (
            has_gpu and vram_free_gb < self.vram_elevated_free_gb
        ):
            return ResourcePressureLevel.ELEVATED, self.elevated_max_ctx
        default_ctx = 4096 if vram_total_gb <= 6.5 else 8192
        return ResourcePressureLevel.NORMAL, default_ctx

    def get_snapshot(
        self,
        ollama_url: Optional[str] = None,
        use_cache: bool = True,
    ) -> ResourceSnapshot:
        """Collects synchronous RAM, NVIDIA VRAM, and optional Ollama /api/ps telemetry."""
        if use_cache and self.snapshot_cache_ttl_sec > 0.0:
            now = time.monotonic()
            with self._snapshot_lock:
                cached = self._snapshot_cache.get(ollama_url)
                if cached is not None and (now - cached[0]) < self.snapshot_cache_ttl_sec:
                    return cached[1]

        total_ram, avail_ram = get_system_ram_gb()
        used_pct = round(((total_ram - avail_ram) / total_ram) * 100.0, 2) if total_ram > 0 else 0.0
        used_pct = max(0.0, min(100.0, used_pct))

        gpus = get_nvidia_gpus()
        vram_total = max((float(g.get("vram_total_gb", 0.0)) for g in gpus), default=0.0)
        vram_free = max((float(g.get("vram_free_gb", 0.0)) for g in gpus), default=0.0)
        running = get_ollama_running_models(ollama_url) if ollama_url else []

        pressure, max_ctx = self._classify_pressure(used_pct, vram_total, vram_free)
        snap = ResourceSnapshot(
            ram_total_gb=total_ram,
            ram_available_gb=avail_ram,
            ram_used_percent=used_pct,
            vram_total_gb=vram_total,
            vram_free_gb=vram_free,
            running_ollama_models=running,
            pressure_level=pressure,
            recommended_max_ctx=max_ctx,
        )
        if self.snapshot_cache_ttl_sec > 0.0:
            with self._snapshot_lock:
                self._snapshot_cache[ollama_url] = (time.monotonic(), snap)
        return snap

    async def aget_snapshot(self, ollama_url: Optional[str] = None) -> ResourceSnapshot:
        """Non-blocking snapshot collection for asyncio loops."""
        return await asyncio.to_thread(self.get_snapshot, ollama_url)

    def should_throttle_background(self, snapshot: Optional[ResourceSnapshot] = None) -> bool:
        """Returns True if system RAM/VRAM pressure requires pausing background workers."""
        snap = snapshot or self.get_snapshot(ollama_url=None)
        return snap.pressure_level == ResourcePressureLevel.CRITICAL

    def max_concurrent_subagents(
        self,
        is_local: bool = True,
        snapshot: Optional[ResourceSnapshot] = None,
    ) -> int:
        """Returns bounded subagent concurrency based on provider locality and memory pressure."""
        snap = snapshot or self.get_snapshot(ollama_url=None)
        if snap.pressure_level == ResourcePressureLevel.CRITICAL:
            return 1 if not is_local else 1
        return self.max_local_subagents if is_local else self.max_cloud_subagents

    @staticmethod
    def _is_model_resident(requested_model: str, running_models: List[Dict[str, Any]]) -> bool:
        target = (requested_model or "").strip().lower()
        if not target or not running_models:
            return False
        target_no_latest = target[:-7] if target.endswith(":latest") else target
        for rm in running_models:
            rname = str(rm.get("name") or "").strip().lower()
            if not rname:
                continue
            rname_no_latest = rname[:-7] if rname.endswith(":latest") else rname
            if rname == target or rname_no_latest == target_no_latest:
                return True
        return False

    def _compute_num_ctx_override(
        self,
        snap: ResourceSnapshot,
        requested_num_ctx: Optional[int],
        requested_model: str = "",
    ) -> Optional[int]:
        if requested_num_ctx is None or requested_num_ctx <= 0:
            return None
        if snap.pressure_level == ResourcePressureLevel.NORMAL:
            return None
        # If the target model is ALREADY resident in VRAM, low free VRAM is caused by the model
        # itself; do not shrink num_ctx (which would force Ollama to reload it) unless system RAM is critical.
        model_resident = self._is_model_resident(requested_model, snap.running_ollama_models)
        if model_resident and snap.ram_used_percent < self.ram_critical_pct:
            if snap.ram_used_percent >= self.ram_elevated_pct and requested_num_ctx > self.elevated_max_ctx:
                return self.elevated_max_ctx
            return None
        if requested_num_ctx > snap.recommended_max_ctx:
            return snap.recommended_max_ctx
        return None

    def get_effective_num_ctx(
        self,
        requested_num_ctx: int,
        ollama_url: Optional[str] = None,
        requested_model: Optional[str] = None,
    ) -> int:
        """Returns the effective num_ctx after ResourceGovernor clamping (uses cached snapshot)."""
        if requested_num_ctx <= 0:
            return requested_num_ctx
        snap = self.get_snapshot(ollama_url=ollama_url, use_cache=True)
        override = self._compute_num_ctx_override(
            snap=snap,
            requested_num_ctx=requested_num_ctx,
            requested_model=requested_model or "",
        )
        return min(requested_num_ctx, override) if override is not None else requested_num_ctx

    async def prepare_local_inference(
        self,
        requested_model: str,
        ollama_url: Optional[str] = None,
        unload_fn: Optional[Callable[[str], Awaitable[bool]]] = None,
        requested_num_ctx: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Enforces single-GPU-model residency and context clamping prior to local inference.

        Returns a dict containing:
        - `evicted_models`: list of prior resident models unloaded
        - `num_ctx_override`: clamped context limit if memory pressure requires it, else None
        - `pressure_level`: current ResourcePressureLevel value
        """
        clean_target = (requested_model or "").strip()
        evicted: List[str] = []

        async with self._swap_lock:
            snap = await self.aget_snapshot(ollama_url=ollama_url)

            if self.single_gpu_model_policy and clean_target and unload_fn is not None:
                keep_embeddings = (
                    snap.vram_total_gb > 0.0 and snap.vram_free_gb > self.vram_elevated_free_gb
                )
                candidates: List[str] = []
                for rm in snap.running_ollama_models:
                    rname = str(rm.get("name") or "").strip()
                    if not rname or rname == clean_target or rname in candidates:
                        continue
                    if keep_embeddings and is_embedding_model(rname):
                        continue
                    candidates.append(rname)
                if (
                    self._active_gpu_model
                    and self._active_gpu_model != clean_target
                    and self._active_gpu_model not in candidates
                    and not (keep_embeddings and is_embedding_model(self._active_gpu_model))
                ):
                    candidates.append(self._active_gpu_model)

                for old_model in candidates:
                    try:
                        if await unload_fn(old_model):
                            evicted.append(old_model)
                    except Exception as exc:
                        logger.debug("Failed unloading Ollama model '%s': %s", old_model, exc)

            if clean_target:
                self._active_gpu_model = clean_target

            num_ctx_override = self._compute_num_ctx_override(
                snap=snap,
                requested_num_ctx=requested_num_ctx,
                requested_model=clean_target,
            )

            return {
                "evicted_models": evicted,
                "num_ctx_override": num_ctx_override,
                "pressure_level": snap.pressure_level.value,
            }
