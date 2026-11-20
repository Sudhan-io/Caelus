"""Unit and statistical verification tests for Latency Telemetry (WP-2.2.1 / OBS-P1-01)."""

import json
import threading
import time
from pathlib import Path
import pytest

from caelus.telemetry import TurnTelemetry, LatencyTelemetry, get_telemetry


def test_turn_telemetry_lifecycle_and_calculations():
    """Verify TurnTelemetry metrics recording, RTF math, and token throughput."""
    t0 = time.perf_counter()
    turn = TurnTelemetry(turn_id="test-turn-1", interaction_type="voice", start_time=t0)

    # 1. Record TTFT
    ttft = turn.record_first_token(timestamp=t0 + 0.150)
    assert round(ttft, 1) == 150.0
    assert turn.ttft_ms == ttft

    # 2. Record TTFA
    ttfa = turn.record_first_audio(timestamp=t0 + 0.280)
    assert round(ttfa, 1) == 280.0
    assert turn.ttfa_ms == ttfa

    # 3. Record STT duration and RTF (4.0s audio processed in 400ms -> RTF = 0.1000)
    rtf = turn.record_stt(audio_duration_sec=4.0, processing_latency_ms=400.0)
    assert rtf == 0.1
    assert turn.stt_rtf == 0.1
    assert turn.stt_audio_duration_sec == 4.0
    assert turn.stt_latency_ms == 400.0

    # 4. Generate tokens
    turn.increment_tokens(20)
    assert turn.token_count == 20

    # 5. Finalize turn at t0 + 0.650s (total turn latency 650ms)
    turn.finalize(end_timestamp=t0 + 0.650, model="qwen2.5:7b")
    assert round(turn.turn_latency_ms, 1) == 650.0
    assert turn.model == "qwen2.5:7b"
    # Gen duration = 650 - 150 = 500ms = 0.5s. 20 tokens / 0.5s = 40.0 tokens/sec
    assert turn.tokens_per_second == 40.0


def test_turn_telemetry_zero_audio_duration_rtf_safety():
    """Verify STT RTF calculation gracefully handles zero audio duration."""
    turn = TurnTelemetry(turn_id="test-zero-audio")
    rtf = turn.record_stt(audio_duration_sec=0.0, processing_latency_ms=100.0)
    assert rtf is None
    assert turn.stt_rtf is None


def test_latency_telemetry_collector_lifecycle():
    """Verify LatencyTelemetry manages active turns and completed turn history."""
    collector = LatencyTelemetry(max_history=50)

    # Start turn
    t = collector.start_turn("turn-101", interaction_type="text")
    assert t.turn_id == "turn-101"

    # Record metrics via collector
    collector.record_ttft("turn-101", elapsed_ms=120.0)
    collector.record_token("turn-101", count=15)

    # End turn
    finalized = collector.end_turn("turn-101", model="gemini-2.5-flash")
    assert finalized is not None
    assert finalized.ttft_ms == 120.0
    assert finalized.token_count == 15
    assert finalized.model == "gemini-2.5-flash"

    # Verify history
    recent = collector.get_recent_turns()
    assert len(recent) == 1
    assert recent[0].turn_id == "turn-101"


def test_latency_telemetry_percentile_distribution():
    """Verify statistical summary calculates correct min, max, mean, P50, P90, P99."""
    collector = LatencyTelemetry()

    # Populate 100 turns with deterministic linear TTFT values (10ms, 20ms, ..., 1000ms)
    for i in range(1, 101):
        tid = f"synthetic-{i}"
        collector.start_turn(tid)
        collector.record_ttft(tid, elapsed_ms=float(i * 10))
        collector.record_stt(tid, audio_duration_sec=2.0, processing_latency_ms=float(i * 2))
        collector.end_turn(tid)

    summary = collector.get_summary()
    assert summary["total_turns"] == 100

    ttft = summary["ttft_ms"]
    assert ttft["count"] == 100
    assert ttft["min"] == 10.0
    assert ttft["max"] == 1000.0
    assert ttft["mean"] == 505.0
    # Median / P50 should be ~505.0ms
    assert 500.0 <= ttft["p50"] <= 510.0
    # P90 should be ~901.0ms
    assert 890.0 <= ttft["p90"] <= 910.0
    # P99 should be ~991.0ms
    assert 980.0 <= ttft["p99"] <= 1000.0


def test_latency_telemetry_json_export(tmp_path: Path):
    """Verify telemetry metrics export cleanly to structured JSON."""
    collector = LatencyTelemetry()
    collector.start_turn("export-turn-1")
    collector.record_ttft("export-turn-1", elapsed_ms=85.5)
    collector.end_turn("export-turn-1")

    export_file = tmp_path / "telemetry_dump.json"
    json_str = collector.export_json(path=export_file)

    assert export_file.is_file()
    loaded = json.loads(export_file.read_text(encoding="utf-8"))
    assert loaded["summary"]["total_turns"] == 1
    assert loaded["recent_turns"][0]["turn_id"] == "export-turn-1"
    assert loaded["recent_turns"][0]["ttft_ms"] == 85.5


def test_latency_telemetry_thread_safety():
    """Verify concurrent turn recording across multiple threads executes without data race."""
    collector = LatencyTelemetry(max_history=500)
    errors = []

    def worker(worker_id: int):
        try:
            for j in range(20):
                tid = f"w-{worker_id}-t-{j}"
                collector.start_turn(tid)
                collector.record_ttft(tid, elapsed_ms=50.0 + j)
                collector.record_token(tid, count=5)
                collector.end_turn(tid)
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0
    assert len(collector.get_recent_turns(limit=500)) == 200
    summary = collector.get_summary()
    assert summary["total_turns"] == 200


def test_global_telemetry_singleton():
    """Verify get_telemetry returns consistent singleton instance."""
    tel1 = get_telemetry()
    tel2 = get_telemetry()
    assert tel1 is tel2
