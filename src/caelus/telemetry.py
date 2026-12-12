"""Lightweight latency and throughput telemetry for Caelus (WP-2.2.1 / OBS-P1-01).

Tracks:
- TTFT (Time-to-First-Token in milliseconds)
- TTFA (Time-to-First-Audio in milliseconds)
- STT RTF (Real-Time Factor = processing_time / audio_duration)
- Turn latency (total end-to-end conversational turnaround time)
- Tokens per second and model metadata
"""

import json
import math
import re
import threading
import time
from collections import deque
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Union


@dataclass
class TurnTelemetry:
    """Telemetry data captured for a single conversational turn."""
    turn_id: str
    interaction_type: str = "text"  # "text" or "voice"
    start_time: float = field(default_factory=time.perf_counter)
    end_time: Optional[float] = None
    turn_latency_ms: Optional[float] = None
    ttft_ms: Optional[float] = None
    ttfa_ms: Optional[float] = None
    stt_audio_duration_sec: Optional[float] = None
    stt_latency_ms: Optional[float] = None
    stt_rtf: Optional[float] = None
    token_count: int = 0
    tokens_per_second: Optional[float] = None
    model: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def record_first_token(self, timestamp: Optional[float] = None) -> float:
        """Records the time-to-first-token in milliseconds from turn start."""
        if self.ttft_ms is None:
            t = timestamp if timestamp is not None else time.perf_counter()
            self.ttft_ms = max(0.0, (t - self.start_time) * 1000.0)
        return self.ttft_ms

    def record_first_audio(self, timestamp: Optional[float] = None) -> float:
        """Records the time-to-first-audio in milliseconds from turn start."""
        if self.ttfa_ms is None:
            t = timestamp if timestamp is not None else time.perf_counter()
            self.ttfa_ms = max(0.0, (t - self.start_time) * 1000.0)
        return self.ttfa_ms

    def record_stt(self, audio_duration_sec: float, processing_latency_ms: float) -> Optional[float]:
        """Records STT duration, latency, and computes Real-Time Factor (RTF)."""
        self.stt_audio_duration_sec = audio_duration_sec
        self.stt_latency_ms = processing_latency_ms
        if audio_duration_sec > 0:
            processing_sec = processing_latency_ms / 1000.0
            self.stt_rtf = round(processing_sec / audio_duration_sec, 4)
        else:
            self.stt_rtf = None
        return self.stt_rtf

    def increment_tokens(self, count: int = 1) -> int:
        """Increments the generated token count."""
        self.token_count += count
        return self.token_count

    def finalize(self, end_timestamp: Optional[float] = None, model: Optional[str] = None) -> "TurnTelemetry":
        """Finalizes turn metrics calculating total latency and generation throughput."""
        t = end_timestamp if end_timestamp is not None else time.perf_counter()
        self.end_time = t
        self.turn_latency_ms = max(0.0, (t - self.start_time) * 1000.0)
        if model:
            self.model = model
        # Calculate tokens per second if tokens were generated
        if self.token_count > 0:
            gen_duration_sec = (self.turn_latency_ms - (self.ttft_ms or 0.0)) / 1000.0
            if gen_duration_sec > 0.001:
                self.tokens_per_second = round(self.token_count / gen_duration_sec, 2)
            else:
                total_sec = self.turn_latency_ms / 1000.0
                if total_sec > 0.001:
                    self.tokens_per_second = round(self.token_count / total_sec, 2)
        return self

    def to_dict(self) -> Dict[str, Any]:
        """Converts telemetry dataclass to dictionary."""
        return asdict(self)


class LatencyTelemetry:
    """Thread-safe collector for runtime latency telemetry and statistical analysis."""

    def __init__(self, max_history: int = 1000):
        self.max_history = max_history
        self._active_turns: Dict[str, TurnTelemetry] = {}
        self._completed_turns: Deque[TurnTelemetry] = deque(maxlen=max_history)
        self._lock = threading.RLock()

    def start_turn(
        self,
        turn_id: Optional[str] = None,
        interaction_type: str = "text",
        metadata: Optional[Dict[str, Any]] = None,
    ) -> TurnTelemetry:
        """Initializes tracking for a new conversational turn."""
        tid = turn_id or f"turn-{int(time.time() * 1000)}"
        telemetry = TurnTelemetry(
            turn_id=tid,
            interaction_type=interaction_type,
            metadata=metadata or {},
        )
        with self._lock:
            self._active_turns[tid] = telemetry
        return telemetry

    def record_ttft(self, turn_id: str, elapsed_ms: Optional[float] = None) -> Optional[float]:
        """Records Time-To-First-Token for the specified turn."""
        with self._lock:
            turn = self._active_turns.get(turn_id)
            if turn:
                if elapsed_ms is not None:
                    turn.ttft_ms = elapsed_ms
                    return elapsed_ms
                return turn.record_first_token()
        return None

    def record_ttfa(self, turn_id: str, elapsed_ms: Optional[float] = None) -> Optional[float]:
        """Records Time-To-First-Audio for the specified turn."""
        with self._lock:
            turn = self._active_turns.get(turn_id)
            if turn:
                if elapsed_ms is not None:
                    turn.ttfa_ms = elapsed_ms
                    return elapsed_ms
                return turn.record_first_audio()
        return None

    def record_stt(
        self,
        turn_id: str,
        audio_duration_sec: float,
        processing_latency_ms: float,
    ) -> Optional[float]:
        """Records STT audio duration, processing latency, and computes RTF."""
        with self._lock:
            turn = self._active_turns.get(turn_id)
            if turn:
                return turn.record_stt(audio_duration_sec, processing_latency_ms)
        return None

    def record_token(self, turn_id: str, count: int = 1) -> int:
        """Records one or more generated tokens for the turn."""
        with self._lock:
            turn = self._active_turns.get(turn_id)
            if turn:
                return turn.increment_tokens(count)
        return 0

    def end_turn(
        self,
        turn_id: str,
        model: Optional[str] = None,
        metadata_update: Optional[Dict[str, Any]] = None,
    ) -> Optional[TurnTelemetry]:
        """Finalizes turn metrics and moves it to completed history."""
        with self._lock:
            turn = self._active_turns.pop(turn_id, None)
            if turn:
                if metadata_update:
                    turn.metadata.update(metadata_update)
                turn.finalize(model=model)
                self._completed_turns.append(turn)
                return turn
        return None

    def get_turn(self, turn_id: str) -> Optional[TurnTelemetry]:
        """Retrieves a turn by ID from active or completed turns."""
        with self._lock:
            if turn_id in self._active_turns:
                return self._active_turns[turn_id]
            for t in self._completed_turns:
                if t.turn_id == turn_id:
                    return t
        return None

    def get_recent_turns(self, limit: int = 50) -> List[TurnTelemetry]:
        """Returns the most recent completed turns up to limit."""
        with self._lock:
            return list(self._completed_turns)[-limit:]

    @staticmethod
    def _compute_percentiles(values: List[float]) -> Dict[str, float]:
        """Computes statistical metrics (mean, p50, p90, p99, min, max) for numeric list."""
        if not values:
            return {"count": 0, "mean": 0.0, "min": 0.0, "max": 0.0, "p50": 0.0, "p90": 0.0, "p99": 0.0}

        sorted_vals = sorted(values)
        n = len(sorted_vals)

        def _p(p: float) -> float:
            k = (n - 1) * (p / 100.0)
            f = math.floor(k)
            c = math.ceil(k)
            if f == c:
                return sorted_vals[int(k)]
            d0 = sorted_vals[int(f)] * (c - k)
            d1 = sorted_vals[int(c)] * (k - f)
            return round(d0 + d1, 2)

        return {
            "count": n,
            "mean": round(sum(sorted_vals) / n, 2),
            "min": round(sorted_vals[0], 2),
            "max": round(sorted_vals[-1], 2),
            "p50": _p(50),
            "p90": _p(90),
            "p99": _p(99),
        }

    def get_summary(self) -> Dict[str, Any]:
        """Generates statistical distribution summary for TTFT, TTFA, STT RTF, and Turn Latency."""
        with self._lock:
            turns = list(self._completed_turns)

        ttft_vals = [t.ttft_ms for t in turns if t.ttft_ms is not None]
        ttfa_vals = [t.ttfa_ms for t in turns if t.ttfa_ms is not None]
        rtf_vals = [t.stt_rtf for t in turns if t.stt_rtf is not None]
        turn_latency_vals = [t.turn_latency_ms for t in turns if t.turn_latency_ms is not None]
        tps_vals = [t.tokens_per_second for t in turns if t.tokens_per_second is not None]

        return {
            "total_turns": len(turns),
            "ttft_ms": self._compute_percentiles(ttft_vals),
            "ttfa_ms": self._compute_percentiles(ttfa_vals),
            "stt_rtf": self._compute_percentiles(rtf_vals),
            "turn_latency_ms": self._compute_percentiles(turn_latency_vals),
            "tokens_per_second": self._compute_percentiles(tps_vals),
        }

    def export_json(self, path: Optional[Union[str, Path]] = None) -> str:
        """Serializes telemetry summary and recent records to JSON string or file."""
        with self._lock:
            data = {
                "summary": self.get_summary(),
                "recent_turns": [t.to_dict() for t in self._completed_turns],
            }
        serialized = json.dumps(data, indent=2)
        if path:
            dest = Path(path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(serialized, encoding="utf-8")
        return serialized

    def reset(self) -> None:
        """Clears all active and historical telemetry records."""
        with self._lock:
            self._active_turns.clear()
            self._completed_turns.clear()


# Global telemetry singleton
_GLOBAL_TELEMETRY: Optional[LatencyTelemetry] = None
_TELEMETRY_LOCK = threading.Lock()


def get_telemetry() -> LatencyTelemetry:
    """Returns the global LatencyTelemetry instance."""
    global _GLOBAL_TELEMETRY
    if _GLOBAL_TELEMETRY is None:
        with _TELEMETRY_LOCK:
            if _GLOBAL_TELEMETRY is None:
                _GLOBAL_TELEMETRY = LatencyTelemetry()
    return _GLOBAL_TELEMETRY


TELEMETRY_SAFE_KEYS = frozenset({
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_tokens",
    "cache_creation_tokens",
    "cache_hit_ratio",
    "ttft_ms",
    "tokens_per_second",
    "turn_latency_ms",
    "gen_duration_ms",
    "model",
    "provider",
    "session_id",
    "ephemeral",
    "tool_calls_executed",
})

_SECRET_VALUE_RE = re.compile(
    r"(?i)(sk-[a-z0-9_-]{12,}|bearer\s+[a-z0-9._-]{10,}|ghp_[a-z0-9]{20,}|xox[baprs]-[a-z0-9-]{10,})"
)


def scrub_telemetry_metadata(metadata: Dict[str, Any]) -> Dict[str, Any]:
    """Allowlist-scrub telemetry metadata before emitting over IPC EVENT_PUSH."""
    clean: Dict[str, Any] = {}
    for k, v in (metadata or {}).items():
        if k not in TELEMETRY_SAFE_KEYS:
            continue
        if isinstance(v, str) and _SECRET_VALUE_RE.search(v):
            clean[k] = "[REDACTED]"
        elif isinstance(v, (int, float, bool, str)) or v is None:
            clean[k] = v
    return clean
