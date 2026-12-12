"""Repeatable CAELUS Model Acceptance Evaluation Runner (PR-SLF-01, AC-12, AC-13)."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent.parent
    eval_file = root / "tests" / "benchmarks" / "test_model_acceptance_evals.py"
    t0 = time.perf_counter()
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", str(eval_file), "-v"],
        cwd=str(root),
        capture_output=True,
        text=True,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    report = {
        "eval_suite": str(eval_file.relative_to(root)),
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
