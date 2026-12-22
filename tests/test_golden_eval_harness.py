"""End-to-end tests for tests/evals/golden_local_4b_eval.py."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from tests.evals.golden_local_4b_eval import (
    GOLDEN_CASES,
    REQUIRED_METRIC_KEYS,
    CaseObservation,
    parse_ollama_ps,
    score_case,
)

HARNESS_PATH = Path(__file__).parent / "evals" / "golden_local_4b_eval.py"


def test_golden_suite_has_20_cases_and_all_4_companions() -> None:
    assert len(GOLDEN_CASES) == 20
    categories = {c.category for c in GOLDEN_CASES}
    assert {
        "greeting",
        "factual",
        "memory",
        "coding_path",
        "polite_closing",
        "tool_call",
        "identity",
    }.issubset(categories)
    identity_companions = {c.companion for c in GOLDEN_CASES if c.category == "identity"}
    assert identity_companions == {"satura", "thena", "luna", "orbita"}


def test_mock_cli_runs_end_to_end_and_emits_valid_jsonl(tmp_path: Path) -> None:
    out_file = tmp_path / "eval.jsonl"
    proc = subprocess.run(
        [sys.executable, str(HARNESS_PATH), "--mock", "--output", str(out_file)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
    assert out_file.exists()

    lines = [line for line in out_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 21  # 20 cases + 1 summary

    parsed = [json.loads(line) for line in lines]
    cases = [row for row in parsed if row.get("record_type") == "case"]
    summaries = [row for row in parsed if row.get("record_type") == "summary"]
    assert len(cases) == 20
    assert len(summaries) == 1

    summary = summaries[0]
    assert summary["mode"] == "mock"
    assert summary["total_cases"] == 20
    assert summary["passed_cases"] == 20
    for key in REQUIRED_METRIC_KEYS:
        assert key in summary, f"missing metric key: {key}"
    assert summary["tool_call_accuracy"] == 1.0
    assert summary["xml_leak_rate"] == 0.0
    assert summary["false_positive_critique_rate"] == 0.0
    assert summary["false_positive_nudge_rate"] == 0.0
    assert summary["retrieval_precision"] == 1.0
    assert summary["gpu_residency"] == "mock"

    stdout_summary = json.loads(proc.stdout.strip())
    assert stdout_summary["record_type"] == "summary"
    for key in REQUIRED_METRIC_KEYS:
        assert key in stdout_summary


def test_score_case_catches_xml_leak_and_nudge_and_critique_fp() -> None:
    tool_case = next(c for c in GOLDEN_CASES if c.id == "tool_read_file")
    leak_obs = CaseObservation(reply_text='<tool_call>{"name":"read_file"}</tool_call>')
    leak_rec = score_case(tool_case, leak_obs)
    assert leak_rec["checks"]["no_xml_leak"] is False
    assert leak_rec["checks"]["tool_ok"] is False
    assert leak_rec["passed"] is False

    coding_case = next(c for c in GOLDEN_CASES if c.id == "coding_fastapi")
    fp_obs = CaseObservation(reply_text="Here is app.py.", critique_retries=1)
    assert score_case(coding_case, fp_obs)["checks"]["no_critique_fp"] is False

    closing_case = next(c for c in GOLDEN_CASES if c.id == "closing_tips")
    nudge_obs = CaseObservation(reply_text="Tips. Let me know.", llm_calls=2)
    assert score_case(closing_case, nudge_obs)["checks"]["no_nudge_fp"] is False


def test_parse_ollama_ps_extracts_gpu_residency() -> None:
    sample = (
        "NAME           ID              SIZE      PROCESSOR          UNTIL\n"
        "qwen3.5:4b     abc123def456    3.8 GB    100% GPU           4 minutes from now\n"
    )
    assert parse_ollama_ps(sample, model="qwen3.5:4b") == "100% GPU"

    split = (
        "NAME           ID              SIZE      PROCESSOR          UNTIL\n"
        "qwen3.5:4b     abc123def456    3.8 GB    65% GPU / 35% CPU  2 minutes from now\n"
    )
    assert parse_ollama_ps(split, model="qwen3.5:4b") == "65% GPU / 35% CPU"
    assert parse_ollama_ps(sample, model="other:7b") == "unknown"
