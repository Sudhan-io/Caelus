"""SQLite-backed model token usage and estimated cost ledger."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import threading
import time
from typing import Any, Dict, Optional, Tuple, Union

# Approximate USD per 1M tokens (input_per_1m, output_per_1m)
_MODEL_PRICING_PER_1M: Dict[str, Tuple[float, float]] = {
    "google/gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-flash": (0.15, 0.60),
    "google/gemini-2.5-pro": (1.25, 10.00),
    "anthropic/claude-sonnet-4": (3.00, 15.00),
    "openai/gpt-4o-mini": (0.15, 0.60),
    "openai/gpt-4o": (2.50, 10.00),
    "meta/llama-3.1-70b-instruct": (0.40, 0.40),
}


def estimate_cost_usd(
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
) -> float:
    """Estimates USD cost for a single inference call (0.0 for local Ollama)."""
    prov = (provider or "").strip().lower()
    if prov == "ollama":
        return 0.0
    m = (model or "").strip().lower()
    in_rate, out_rate = _MODEL_PRICING_PER_1M.get(m, (0.50, 1.50))
    cost = (max(0, prompt_tokens) * in_rate + max(0, completion_tokens) * out_rate) / 1_000_000.0
    return round(cost, 8)


class CostLedger:
    """Thread-safe SQLite ledger persisting token usage and estimated costs."""

    def __init__(self, db_path: Optional[Union[Path, str]] = None) -> None:
        if db_path is None:
            self.db_path = Path.home() / ".caelus" / "usage.db"
        elif str(db_path) == ":memory:":
            self.db_path = Path(":memory:")
        else:
            self.db_path = Path(db_path)

        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), timeout=15.0, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            try:
                if str(self.db_path) != ":memory:":
                    cur.execute("PRAGMA journal_mode = WAL;")
                cur.execute("PRAGMA synchronous = NORMAL;")
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS model_usage_ledger (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp REAL NOT NULL,
                        provider TEXT NOT NULL,
                        model TEXT NOT NULL,
                        prompt_tokens INTEGER NOT NULL DEFAULT 0,
                        completion_tokens INTEGER NOT NULL DEFAULT 0,
                        cached_tokens INTEGER NOT NULL DEFAULT 0,
                        estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                        session_id TEXT
                    );
                    """
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_usage_ts ON model_usage_ledger(timestamp);"
                )
                self._conn.commit()
            finally:
                cur.close()

    def record_usage(
        self,
        provider: str,
        model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cached_tokens: int = 0,
        session_id: Optional[str] = None,
        timestamp: Optional[float] = None,
    ) -> float:
        """Persists a usage entry and returns the estimated USD cost."""
        p_tok = max(0, int(prompt_tokens or 0))
        c_tok = max(0, int(completion_tokens or 0))
        cached = max(0, int(cached_tokens or 0))
        cost = estimate_cost_usd(provider, model, p_tok, c_tok)
        ts = float(timestamp) if timestamp is not None else time.time()

        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO model_usage_ledger (
                        timestamp, provider, model, prompt_tokens,
                        completion_tokens, cached_tokens, estimated_cost_usd, session_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (ts, provider, model, p_tok, c_tok, cached, cost, session_id),
                )
                self._conn.commit()
            finally:
                cur.close()
        return cost

    def get_summary(self, since_ts: Optional[float] = None) -> Dict[str, Any]:
        """Returns aggregated token usage and cost totals."""
        with self._lock:
            cur = self._conn.cursor()
            try:
                if since_ts is not None:
                    cur.execute(
                        """
                        SELECT
                            COUNT(*) AS calls,
                            COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                            COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                            COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                            COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
                        FROM model_usage_ledger
                        WHERE timestamp >= ?;
                        """,
                        (float(since_ts),),
                    )
                else:
                    cur.execute(
                        """
                        SELECT
                            COUNT(*) AS calls,
                            COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                            COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                            COALESCE(SUM(cached_tokens), 0) AS cached_tokens,
                            COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
                        FROM model_usage_ledger;
                        """
                    )
                row = cur.fetchone()
                return {
                    "calls": int(row["calls"]),
                    "prompt_tokens": int(row["prompt_tokens"]),
                    "completion_tokens": int(row["completion_tokens"]),
                    "cached_tokens": int(row["cached_tokens"]),
                    "estimated_cost_usd": round(float(row["estimated_cost_usd"]), 6),
                }
            finally:
                cur.close()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
