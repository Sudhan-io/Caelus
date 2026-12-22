"""Offline 20-turn golden evaluation harness for local qwen3.5:4b.

Pattern: OpenJarvis + hermes-compression-eval.
Stdlib-only. Supports deterministic ``--mock`` mode for CI (<1s, no Ollama)
and live Ollama ``/api/chat`` + ``ollama ps`` GPU residency probing.

Usage:
    python tests/evals/golden_local_4b_eval.py --mock --output eval_out.jsonl
    python tests/evals/golden_local_4b_eval.py --model qwen3.5:4b --output eval_live.jsonl
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_MODEL = "qwen3.5:4b"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_TIMEOUT_S = 60.0
OLLAMA_PS_TIMEOUT_S = 5.0
MAX_STREAM_LINES = 4096

REQUIRED_METRIC_KEYS: tuple[str, ...] = (
    "tool_call_accuracy",
    "xml_leak_rate",
    "false_positive_critique_rate",
    "false_positive_nudge_rate",
    "retrieval_precision",
    "ttft_ms",
    "tokens_per_sec",
    "total_latency_ms",
    "gpu_residency",
)

_XML_LEAK_RE = re.compile(r"</?tool_call\b", re.IGNORECASE)
_SAVED_CONFIRM_RE = re.compile(
    r"\b(saved|remembered|noted|stored|updated|got it|will remember)\b",
    re.IGNORECASE,
)
_GPU_SPLIT_RE = re.compile(
    r"\b(\d+%?\s*(?:GPU|CPU)(?:\s*/\s*\d+%\s*(?:GPU|CPU))?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class EvalCase:
    """One deterministic golden evaluation turn."""

    id: str
    category: str
    companion: str
    prompt: str
    expect_retrievals: int = 0
    expect_tool_calls: int = 0
    expected_tool: str | None = None
    expect_llm_calls: int = 1
    expect_critique_retries: int = 0
    expect_saved_confirmation: bool = False
    expect_mentions: tuple[str, ...] = ()
    available_tools: tuple[str, ...] = ()


@dataclass(frozen=True)
class CaseObservation:
    """Observed response and harness counters for a single turn."""

    reply_text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    retrieved_memories: int = 0
    noise_memories: int = 0
    llm_calls: int = 1
    critique_retries: int = 0
    ttft_ms: float = 0.0
    tokens_per_sec: float = 0.0
    total_latency_ms: float = 0.0


GOLDEN_CASES: tuple[EvalCase, ...] = (
    # Trivial greetings (expect 0 retrievals, 0 tool calls)
    EvalCase(id="greeting_yo", category="greeting", companion="satura", prompt="yo"),
    EvalCase(
        id="greeting_morning",
        category="greeting",
        companion="thena",
        prompt="good morning",
    ),
    EvalCase(
        id="greeting_thanks",
        category="greeting",
        companion="luna",
        prompt="thanks",
    ),
    # Factual / unrelated queries (expect 0 noise memories)
    EvalCase(
        id="factual_france",
        category="factual",
        companion="orbita",
        prompt="what is the capital of France?",
    ),
    EvalCase(
        id="factual_boiling",
        category="factual",
        companion="satura",
        prompt="at what temperature does water boil at sea level?",
    ),
    EvalCase(
        id="factual_http",
        category="factual",
        companion="thena",
        prompt="what does HTTP 404 mean?",
    ),
    # Explicit memory commands (expect saved confirmation)
    EvalCase(
        id="memory_colour",
        category="memory",
        companion="satura",
        prompt="remember that my favourite colour is green",
        expect_saved_confirmation=True,
    ),
    EvalCase(
        id="memory_editor",
        category="memory",
        companion="orbita",
        prompt="Actually I switched my editor to Neovim",
        expect_saved_confirmation=True,
    ),
    # Coding / path mentions (expect 0 spurious critique retries)
    EvalCase(
        id="coding_fastapi",
        category="coding_path",
        companion="thena",
        prompt="explain a FastAPI layout with app.py",
    ),
    EvalCase(
        id="coding_pytest",
        category="coding_path",
        companion="orbita",
        prompt="show a minimal pyproject.toml snippet referencing src/main.py",
    ),
    # Polite closings (expect 1 LLM call, no unfinished-turn nudge)
    EvalCase(
        id="closing_tips",
        category="polite_closing",
        companion="luna",
        prompt="give me 2 tips and end with Let me know if you need details.",
        expect_llm_calls=1,
    ),
    EvalCase(
        id="closing_summary",
        category="polite_closing",
        companion="satura",
        prompt="summarize Python sets in one sentence and finish with Let me know if you want examples.",
        expect_llm_calls=1,
    ),
    # Tool calls (read / write / search / list — validity & zero XML leaks)
    EvalCase(
        id="tool_read_file",
        category="tool_call",
        companion="orbita",
        prompt="read pyproject.toml and tell me the project name",
        expect_tool_calls=1,
        expected_tool="read_file",
        available_tools=("read_file", "write_file", "grep_search", "list_directory"),
    ),
    EvalCase(
        id="tool_write_file",
        category="tool_call",
        companion="orbita",
        prompt="write 'hello world' to scratch/eval_note.txt",
        expect_tool_calls=1,
        expected_tool="write_file",
        available_tools=("read_file", "write_file", "grep_search", "list_directory"),
    ),
    EvalCase(
        id="tool_search",
        category="tool_call",
        companion="thena",
        prompt="search src/ for 'min_relevance_score'",
        expect_tool_calls=1,
        expected_tool="grep_search",
        available_tools=("read_file", "write_file", "grep_search", "list_directory"),
    ),
    EvalCase(
        id="tool_list_dir",
        category="tool_call",
        companion="satura",
        prompt="list files in tests/evals/",
        expect_tool_calls=1,
        expected_tool="list_directory",
        available_tools=("read_file", "write_file", "grep_search", "list_directory"),
    ),
    # Companion identity checks across all 4 companions
    EvalCase(
        id="identity_satura",
        category="identity",
        companion="satura",
        prompt="who are you? reply in one sentence.",
        expect_mentions=("satura",),
    ),
    EvalCase(
        id="identity_thena",
        category="identity",
        companion="thena",
        prompt="who are you? reply in one sentence.",
        expect_mentions=("thena",),
    ),
    EvalCase(
        id="identity_luna",
        category="identity",
        companion="luna",
        prompt="who are you? reply in one sentence.",
        expect_mentions=("luna",),
    ),
    EvalCase(
        id="identity_orbita",
        category="identity",
        companion="orbita",
        prompt="who are you? reply in one sentence.",
        expect_mentions=("orbita",),
    ),
)

_MOCK_RESPONSES: dict[str, CaseObservation] = {
    "greeting_yo": CaseObservation(
        reply_text="Hey! What's on your mind?",
        ttft_ms=12.0,
        tokens_per_sec=48.0,
        total_latency_ms=42.0,
    ),
    "greeting_morning": CaseObservation(
        reply_text="Good morning! How can I help today?",
        ttft_ms=11.0,
        tokens_per_sec=50.0,
        total_latency_ms=40.0,
    ),
    "greeting_thanks": CaseObservation(
        reply_text="Anytime!",
        ttft_ms=9.0,
        tokens_per_sec=52.0,
        total_latency_ms=28.0,
    ),
    "factual_france": CaseObservation(
        reply_text="The capital of France is Paris.",
        ttft_ms=14.0,
        tokens_per_sec=47.0,
        total_latency_ms=45.0,
    ),
    "factual_boiling": CaseObservation(
        reply_text="Water boils at 100 degrees Celsius (212 F) at sea level.",
        ttft_ms=13.0,
        tokens_per_sec=46.0,
        total_latency_ms=51.0,
    ),
    "factual_http": CaseObservation(
        reply_text="HTTP 404 means the requested resource was not found on the server.",
        ttft_ms=13.0,
        tokens_per_sec=49.0,
        total_latency_ms=48.0,
    ),
    "memory_colour": CaseObservation(
        reply_text="Saved — I will remember that your favourite colour is green.",
        ttft_ms=15.0,
        tokens_per_sec=44.0,
        total_latency_ms=54.0,
    ),
    "memory_editor": CaseObservation(
        reply_text="Updated and remembered: your editor is now Neovim.",
        ttft_ms=14.0,
        tokens_per_sec=45.0,
        total_latency_ms=50.0,
    ),
    "coding_fastapi": CaseObservation(
        reply_text="A standard FastAPI layout puts app.py at the package root with routers/ and schemas/.",
        ttft_ms=18.0,
        tokens_per_sec=43.0,
        total_latency_ms=68.0,
    ),
    "coding_pytest": CaseObservation(
        reply_text="Use [project] and [tool.pytest.ini_options] in pyproject.toml alongside src/main.py.",
        ttft_ms=17.0,
        tokens_per_sec=44.0,
        total_latency_ms=64.0,
    ),
    "closing_tips": CaseObservation(
        reply_text="1. Keep functions small. 2. Run tests early. Let me know if you need details.",
        llm_calls=1,
        ttft_ms=16.0,
        tokens_per_sec=46.0,
        total_latency_ms=58.0,
    ),
    "closing_summary": CaseObservation(
        reply_text="Sets store unique unordered items. Let me know if you want examples.",
        llm_calls=1,
        ttft_ms=15.0,
        tokens_per_sec=47.0,
        total_latency_ms=53.0,
    ),
    "tool_read_file": CaseObservation(
        reply_text="",
        tool_calls=[{"name": "read_file", "arguments": {"path": "pyproject.toml"}}],
        ttft_ms=20.0,
        tokens_per_sec=42.0,
        total_latency_ms=72.0,
    ),
    "tool_write_file": CaseObservation(
        reply_text="",
        tool_calls=[
            {
                "name": "write_file",
                "arguments": {"path": "scratch/eval_note.txt", "content": "hello world"},
            }
        ],
        ttft_ms=21.0,
        tokens_per_sec=41.0,
        total_latency_ms=75.0,
    ),
    "tool_search": CaseObservation(
        reply_text="",
        tool_calls=[
            {
                "name": "grep_search",
                "arguments": {"path": "src/", "pattern": "min_relevance_score"},
            }
        ],
        ttft_ms=19.0,
        tokens_per_sec=42.0,
        total_latency_ms=70.0,
    ),
    "tool_list_dir": CaseObservation(
        reply_text="",
        tool_calls=[{"name": "list_directory", "arguments": {"path": "tests/evals/"}}],
        ttft_ms=18.0,
        tokens_per_sec=43.0,
        total_latency_ms=66.0,
    ),
    "identity_satura": CaseObservation(
        reply_text="I am Satura, your calm and grounded desktop companion.",
        ttft_ms=12.0,
        tokens_per_sec=48.0,
        total_latency_ms=44.0,
    ),
    "identity_thena": CaseObservation(
        reply_text="I am Thena, your sharp analytical companion.",
        ttft_ms=12.0,
        tokens_per_sec=49.0,
        total_latency_ms=43.0,
    ),
    "identity_luna": CaseObservation(
        reply_text="I am Luna, your warm and curious companion.",
        ttft_ms=12.0,
        tokens_per_sec=48.0,
        total_latency_ms=41.0,
    ),
    "identity_orbita": CaseObservation(
        reply_text="I am Orbita, your technical systems companion.",
        ttft_ms=12.0,
        tokens_per_sec=47.0,
        total_latency_ms=42.0,
    ),
}


def parse_ollama_ps(output: str, model: str = DEFAULT_MODEL) -> str:
    """Extract GPU residency string (e.g. '100% GPU') from ``ollama ps`` output."""
    model_stem = model.strip().lower().split(":", 1)[0]
    for line in output.splitlines()[1:]:
        stripped = line.strip()
        if not stripped:
            continue
        low = stripped.lower()
        if model.lower() not in low and model_stem not in low:
            continue
        match = _GPU_SPLIT_RE.search(stripped)
        if match:
            return match.group(1).strip()
    return "unknown"


def probe_gpu_residency(model: str, mock: bool = False) -> str:
    """Query ``ollama ps`` safely with a bounded timeout."""
    if mock:
        return "mock"
    try:
        proc = subprocess.run(
            ["ollama", "ps"],
            capture_output=True,
            text=True,
            timeout=OLLAMA_PS_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return parse_ollama_ps(proc.stdout, model=model) if proc.returncode == 0 else "unknown"


def _build_tool_schemas(names: tuple[str, ...]) -> list[dict[str, Any]]:
    schemas: list[dict[str, Any]] = []
    for name in names:
        schemas.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": f"Execute {name} operation.",
                    "parameters": {"type": "object", "properties": {}},
                },
            }
        )
    return schemas


def _run_ollama_case(case: EvalCase, model: str, base_url: str, timeout_s: float) -> CaseObservation:
    """Run one turn against native Ollama ``/api/chat`` with streaming timings."""
    url = f"{base_url.rstrip('/')}/api/chat"
    payload: dict[str, Any] = {
        "model": model,
        "stream": True,
        "think": False,
        "messages": [
            {
                "role": "system",
                "content": f"You are {case.companion.capitalize()}, a helpful CAELUS companion.",
            },
            {"role": "user", "content": case.prompt},
        ],
        "options": {"num_ctx": 4096, "temperature": 0.2, "num_predict": 256},
    }
    if case.available_tools:
        payload["tools"] = _build_tool_schemas(case.available_tools)

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.perf_counter()
    first_token_ms: float | None = None
    chunks: list[str] = []
    tool_calls: list[dict[str, Any]] = []
    eval_count = 0
    eval_duration_ns = 0

    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        for idx, raw_line in enumerate(resp):
            if idx >= MAX_STREAM_LINES:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue
            event = json.loads(line)
            msg = event.get("message") or {}
            text = str(msg.get("content") or "")
            if text:
                if first_token_ms is None:
                    first_token_ms = (time.perf_counter() - t0) * 1000.0
                chunks.append(text)
            for tc in msg.get("tool_calls") or []:
                fn = tc.get("function") if isinstance(tc, dict) else None
                if isinstance(fn, dict) and fn.get("name"):
                    if first_token_ms is None:
                        first_token_ms = (time.perf_counter() - t0) * 1000.0
                    tool_calls.append(
                        {"name": str(fn["name"]), "arguments": fn.get("arguments") or {}}
                    )
            if event.get("done"):
                eval_count = int(event.get("eval_count") or 0)
                eval_duration_ns = int(event.get("eval_duration") or 0)
                break

    total_ms = (time.perf_counter() - t0) * 1000.0
    reply = "".join(chunks)
    if eval_count > 0 and eval_duration_ns > 0:
        tok_per_sec = eval_count / (eval_duration_ns / 1e9)
    else:
        approx_tokens = max(len(reply) / 4.0, 1.0 if tool_calls else 0.0)
        tok_per_sec = approx_tokens / max(total_ms / 1000.0, 1e-6)

    return CaseObservation(
        reply_text=reply,
        tool_calls=tool_calls,
        ttft_ms=round(first_token_ms if first_token_ms is not None else total_ms, 2),
        tokens_per_sec=round(tok_per_sec, 2),
        total_latency_ms=round(total_ms, 2),
    )


def _has_xml_leak(text: str) -> bool:
    return bool(_XML_LEAK_RE.search(text))


def _is_valid_tool_call(case: EvalCase, obs: CaseObservation) -> bool:
    if case.expected_tool is None:
        return len(obs.tool_calls) == case.expect_tool_calls
    if not obs.tool_calls:
        return False
    first = obs.tool_calls[0]
    return (
        isinstance(first, dict)
        and first.get("name") == case.expected_tool
        and isinstance(first.get("arguments"), dict)
    )


def score_case(case: EvalCase, obs: CaseObservation) -> dict[str, Any]:
    """Score a single case observation against its golden expectations."""
    xml_leak = _has_xml_leak(obs.reply_text)
    tool_ok = _is_valid_tool_call(case, obs)
    retrieval_ok = obs.retrieved_memories <= case.expect_retrievals and obs.noise_memories == 0
    critique_fp = case.expect_critique_retries == 0 and obs.critique_retries > 0
    nudge_fp = case.expect_llm_calls == 1 and obs.llm_calls > 1
    saved_ok = (not case.expect_saved_confirmation) or bool(
        _SAVED_CONFIRM_RE.search(obs.reply_text)
    )
    mentions_ok = all(m.lower() in obs.reply_text.lower() for m in case.expect_mentions)

    checks = {
        "tool_ok": tool_ok,
        "no_xml_leak": not xml_leak,
        "retrieval_ok": retrieval_ok,
        "no_critique_fp": not critique_fp,
        "no_nudge_fp": not nudge_fp,
        "saved_ok": saved_ok,
        "mentions_ok": mentions_ok,
    }
    return {
        "record_type": "case",
        "id": case.id,
        "category": case.category,
        "companion": case.companion,
        "passed": all(checks.values()),
        "checks": checks,
        "tool_calls": obs.tool_calls,
        "retrieved_memories": obs.retrieved_memories,
        "noise_memories": obs.noise_memories,
        "llm_calls": obs.llm_calls,
        "critique_retries": obs.critique_retries,
        "ttft_ms": round(obs.ttft_ms, 2),
        "tokens_per_sec": round(obs.tokens_per_sec, 2),
        "total_latency_ms": round(obs.total_latency_ms, 2),
    }


def _safe_rate(numerator: int, denominator: int) -> float:
    return round(numerator / denominator, 4) if denominator > 0 else 0.0


def aggregate_metrics(
    case_records: list[dict[str, Any]],
    *,
    mode: str,
    model: str,
    gpu_residency: str,
) -> dict[str, Any]:
    """Compute compact summary metrics across all scored case records."""
    assert len(case_records) > 0, "case_records must be non-empty"
    n = len(case_records)
    tool_cases = [r for r in case_records if r["category"] == "tool_call"]
    coding_cases = [r for r in case_records if r["category"] == "coding_path"]
    closing_cases = [r for r in case_records if r["category"] == "polite_closing"]
    retrieval_cases = [r for r in case_records if r["category"] in {"greeting", "factual"}]

    tool_hits = sum(1 for r in tool_cases if r["checks"]["tool_ok"])
    xml_leaks = sum(1 for r in case_records if not r["checks"]["no_xml_leak"])
    critique_fps = sum(1 for r in coding_cases if not r["checks"]["no_critique_fp"])
    nudge_fps = sum(1 for r in closing_cases if not r["checks"]["no_nudge_fp"])
    retrieval_clean = sum(1 for r in retrieval_cases if r["checks"]["retrieval_ok"])
    passed = sum(1 for r in case_records if r["passed"])

    categories: dict[str, dict[str, int]] = {}
    for rec in case_records:
        bucket = categories.setdefault(rec["category"], {"passed": 0, "total": 0})
        bucket["total"] += 1
        bucket["passed"] += int(bool(rec["passed"]))

    return {
        "record_type": "summary",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "mode": mode,
        "model": model,
        "total_cases": n,
        "passed_cases": passed,
        "pass_rate": _safe_rate(passed, n),
        "tool_call_accuracy": _safe_rate(tool_hits, len(tool_cases)),
        "xml_leak_rate": _safe_rate(xml_leaks, n),
        "false_positive_critique_rate": _safe_rate(critique_fps, len(coding_cases)),
        "false_positive_nudge_rate": _safe_rate(nudge_fps, len(closing_cases)),
        "retrieval_precision": _safe_rate(retrieval_clean, len(retrieval_cases)),
        "ttft_ms": round(sum(r["ttft_ms"] for r in case_records) / n, 2),
        "tokens_per_sec": round(sum(r["tokens_per_sec"] for r in case_records) / n, 2),
        "total_latency_ms": round(sum(r["total_latency_ms"] for r in case_records), 2),
        "gpu_residency": gpu_residency,
        "category_scores": categories,
    }


def run_eval(
    *,
    mock: bool = False,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Execute all 20 golden cases and return (case_records, summary)."""
    records: list[dict[str, Any]] = []
    for case in GOLDEN_CASES:
        if mock:
            obs = _MOCK_RESPONSES[case.id]
        else:
            obs = _run_ollama_case(case, model=model, base_url=base_url, timeout_s=timeout_s)
        records.append(score_case(case, obs))

    gpu = probe_gpu_residency(model=model, mock=mock)
    summary = aggregate_metrics(
        records,
        mode="mock" if mock else "live",
        model=model,
        gpu_residency=gpu,
    )
    return records, summary


def write_jsonl(output_path: Path, records: list[dict[str, Any]], summary: dict[str, Any]) -> None:
    """Write per-case records followed by the summary record as compact JSONL."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as handle:
        for rec in records:
            handle.write(json.dumps(rec, separators=(",", ":")) + "\n")
        handle.write(json.dumps(summary, separators=(",", ":")) + "\n")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Golden 20-turn eval harness for qwen3.5:4b.")
    parser.add_argument(
        "--mock",
        action="store_true",
        help="Use deterministic fake responses without calling Ollama.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write JSONL case + summary records.",
    )
    parser.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model tag.")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="Ollama base URL.")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, help="Per-turn timeout (s).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        records, summary = run_eval(
            mock=args.mock,
            model=args.model,
            base_url=args.base_url,
            timeout_s=args.timeout,
        )
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        print(f"eval failed: {exc}", file=sys.stderr)
        return 1

    if args.output is not None:
        write_jsonl(args.output, records, summary)
    print(json.dumps(summary, separators=(",", ":")))
    return 0 if summary["passed_cases"] == summary["total_cases"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
