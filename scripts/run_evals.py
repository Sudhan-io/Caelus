"""Repeatable CAELUS Full-System & Hardware Acceptance Evaluation Runner (T-018)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="CAELUS Evaluation Runner")
    parser.add_argument("--real-model", action="store_true", help="Run live local/cloud model tool-use evals")
    parser.add_argument("--tier", choices=("local", "auto", "cloud"), default="local", help="Model tier for --real-model (default: local)")
    parser.add_argument("--runs", type=int, default=5, help="Runs per scenario for --real-model")
    parser.add_argument("--scenarios", type=str, default="", help="Comma-separated scenario IDs for --real-model")
    args = parser.parse_args()

    root = Path(__file__).resolve().parent.parent
    if args.real_model:
        sys.path.insert(0, str(root))
        from tests.benchmarks.real_model_evals import run_real_model_eval
        import asyncio
        sel_ids = [int(x.strip()) for x in args.scenarios.split(",") if x.strip()] if args.scenarios else None
        return asyncio.run(run_real_model_eval(runs=max(1, args.runs), tier_mode=args.tier, scenario_ids=sel_ids))

    eval_suites = [
        root / "tests" / "benchmarks" / "test_model_acceptance_evals.py",
        root / "tests" / "benchmarks" / "test_live_agent_evals.py",
        root / "tests" / "benchmarks" / "test_hardware_envelope.py",
        root / "tests" / "benchmarks" / "test_golden_evals.py",
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", *[str(p) for p in eval_suites], "-v"],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    report = {
        "eval_suites": [str(p.relative_to(root)) for p in eval_suites],
        "passed": proc.returncode == 0,
        "exit_code": proc.returncode,
        "duration_ms": elapsed_ms,
    }
    print(proc.stdout)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr)
    print(json.dumps(report, indent=2))
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
