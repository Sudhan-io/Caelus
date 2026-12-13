"""SQLite persistence, task history, and crash recovery for Caelus Milestone 3."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Union

from caelus.tasks.models import (
    StepVerification,
    TaskPlan,
    TaskStatus,
    TaskStep,
    VerificationType,
)

logger = logging.getLogger(__name__)


class TaskStorage:
    """Thread-safe SQLite storage engine for TaskPlans and TaskSteps with crash recovery.

    Uses SQLite with Write-Ahead Logging (WAL) and PRAGMA busy_timeout = 30000 for concurrent
    access across GUI, CLI, and worker execution threads.
    """

    def __init__(self, db_path: Optional[Union[Path, str]] = None) -> None:
        """Initializes TaskStorage with a database file path or in-memory instance."""
        if db_path is None:
            self.db_path = Path.home() / ".caelus" / "tasks.db"
        elif str(db_path) == ":memory:":
            self.db_path = Path(":memory:")
        else:
            self.db_path = Path(db_path)

        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = self._open_connection()
        self._init_db()

    def _open_connection(self) -> sqlite3.Connection:
        """Opens SQLite connection configured with WAL mode and busy_timeout=30000."""
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
            isolation_level=None,  # Autocommit with explicit transactions
        )
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        try:
            cur.execute("PRAGMA busy_timeout = 30000;")
            if str(self.db_path) != ":memory:":
                cur.execute("PRAGMA journal_mode = WAL;")
            cur.execute("PRAGMA synchronous = NORMAL;")
            cur.execute("PRAGMA foreign_keys = ON;")
        finally:
            cur.close()
        return conn

    def _init_db(self) -> None:
        """Initializes database schema and indices if not present."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT PRIMARY KEY,
                        objective TEXT NOT NULL,
                        status TEXT NOT NULL,
                        approved INTEGER NOT NULL DEFAULT 0,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL,
                        summary TEXT DEFAULT '',
                        final_summary TEXT DEFAULT '',
                        execution_log TEXT DEFAULT '[]',
                        parent_plan_id TEXT
                    );
                    """
                )

                # Ensure backwards-compatible columns if table already existed
                cur.execute("PRAGMA table_info(tasks);")
                task_cols = [row["name"] for row in cur.fetchall()]
                if "summary" not in task_cols:
                    try:
                        cur.execute("ALTER TABLE tasks ADD COLUMN summary TEXT DEFAULT '';")
                    except Exception:
                        pass
                if "final_summary" not in task_cols:
                    try:
                        cur.execute("ALTER TABLE tasks ADD COLUMN final_summary TEXT DEFAULT '';")
                    except Exception:
                        pass
                if "execution_log" not in task_cols:
                    try:
                        cur.execute("ALTER TABLE tasks ADD COLUMN execution_log TEXT DEFAULT '[]';")
                    except Exception:
                        pass
                if "parent_plan_id" not in task_cols:
                    try:
                        cur.execute("ALTER TABLE tasks ADD COLUMN parent_plan_id TEXT;")
                    except Exception:
                        pass

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS task_steps (
                        id TEXT PRIMARY KEY,
                        plan_id TEXT NOT NULL,
                        step_index INTEGER NOT NULL,
                        title TEXT NOT NULL,
                        description TEXT DEFAULT '',
                        tool_name TEXT,
                        arguments_json TEXT DEFAULT '{}',
                        dependencies_json TEXT DEFAULT '[]',
                        status TEXT NOT NULL,
                        result TEXT DEFAULT '',
                        error TEXT DEFAULT '',
                        verification_json TEXT,
                        idempotency_key TEXT,
                        retry_count INTEGER DEFAULT 0,
                        max_retries INTEGER DEFAULT 0,
                        dead_letter_reason TEXT,
                        started_at REAL,
                        completed_at REAL,
                        FOREIGN KEY (plan_id) REFERENCES tasks (id) ON DELETE CASCADE
                    );
                    """
                )
                cur.execute("PRAGMA table_info(task_steps);")
                step_cols = {row["name"] for row in cur.fetchall()}
                for col_name, col_def in (
                    ("idempotency_key", "TEXT"),
                    ("retry_count", "INTEGER DEFAULT 0"),
                    ("max_retries", "INTEGER DEFAULT 0"),
                    ("dead_letter_reason", "TEXT"),
                ):
                    if col_name not in step_cols:
                        try:
                            cur.execute(f"ALTER TABLE task_steps ADD COLUMN {col_name} {col_def};")
                        except Exception:
                            pass

                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS step_idempotency (
                        idempotency_key TEXT PRIMARY KEY,
                        plan_id TEXT NOT NULL,
                        step_id TEXT NOT NULL,
                        tool_name TEXT,
                        status TEXT NOT NULL,
                        result TEXT DEFAULT '',
                        completed_at REAL NOT NULL
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS subagent_runs (
                        run_id TEXT PRIMARY KEY,
                        parent_session_id TEXT NOT NULL,
                        child_session_id TEXT NOT NULL,
                        parent_role TEXT NOT NULL,
                        target_role TEXT NOT NULL,
                        objective TEXT NOT NULL,
                        depth INTEGER NOT NULL DEFAULT 1,
                        status TEXT NOT NULL,
                        output TEXT DEFAULT '',
                        validated INTEGER NOT NULL DEFAULT 0,
                        validation_note TEXT DEFAULT '',
                        tools_used_json TEXT DEFAULT '[]',
                        token_usage_json TEXT DEFAULT '{}',
                        duration_ms REAL DEFAULT 0.0,
                        error TEXT,
                        created_at REAL NOT NULL,
                        completed_at REAL
                    );
                    """
                )
                cur.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);")
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_steps_plan_id ON task_steps(plan_id, step_index);"
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_subagent_parent ON subagent_runs(parent_session_id, created_at);"
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS proactive_rules (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        trigger_type TEXT NOT NULL,
                        trigger_spec_json TEXT NOT NULL DEFAULT '{}',
                        action_type TEXT NOT NULL DEFAULT 'notify',
                        action_spec_json TEXT NOT NULL DEFAULT '{}',
                        autonomy_level INTEGER NOT NULL DEFAULT 2,
                        permission_tier INTEGER NOT NULL DEFAULT 1,
                        user_signed INTEGER NOT NULL DEFAULT 0,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_triggered_at REAL,
                        created_at REAL NOT NULL
                    );
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS proactive_notifications (
                        id TEXT PRIMARY KEY,
                        rule_id TEXT,
                        level INTEGER NOT NULL DEFAULT 2,
                        title TEXT NOT NULL,
                        body TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'unread',
                        payload_json TEXT NOT NULL DEFAULT '{}',
                        created_at REAL NOT NULL
                    );
                    """
                )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_proactive_notif_created ON proactive_notifications(created_at DESC);"
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def _row_to_step(self, s_row: sqlite3.Row) -> TaskStep:
        """Reconstructs a TaskStep from a database row."""
        ver: Optional[StepVerification] = None
        if s_row["verification_json"]:
            try:
                v_data = json.loads(s_row["verification_json"])
                v_type_raw = v_data.get("type", "file_exists")
                try:
                    v_type = VerificationType(v_type_raw)
                except ValueError:
                    v_type = VerificationType(str(v_type_raw).lower())

                ver = StepVerification(
                    type=v_type,
                    target=v_data.get("target", ""),
                    expected=v_data.get("expected"),
                    passed=v_data.get("passed"),
                    message=v_data.get("message"),
                )
            except Exception as e:
                logger.warning("Failed to deserialize verification for step %s: %s", s_row["id"], e)
                ver = None

        status_val = s_row["status"]
        try:
            status = TaskStatus(status_val)
        except ValueError:
            try:
                status = TaskStatus(status_val.lower())
            except ValueError:
                status = TaskStatus.PENDING

        args = {}
        if s_row["arguments_json"]:
            try:
                args = json.loads(s_row["arguments_json"])
            except Exception:
                args = {}

        deps = []
        if s_row["dependencies_json"]:
            try:
                deps = json.loads(s_row["dependencies_json"])
            except Exception:
                deps = []

        row_keys = set(s_row.keys())
        return TaskStep(
            id=s_row["id"],
            title=s_row["title"],
            description=s_row["description"] or "",
            tool_name=s_row["tool_name"],
            arguments=args,
            dependencies=deps,
            status=status,
            result=s_row["result"] if s_row["result"] != "" else None,
            error=s_row["error"] if s_row["error"] != "" else None,
            verification=ver,
            idempotency_key=s_row["idempotency_key"] if "idempotency_key" in row_keys else None,
            retry_count=int(s_row["retry_count"] or 0) if "retry_count" in row_keys else 0,
            max_retries=int(s_row["max_retries"] if s_row["max_retries"] is not None else 0) if "max_retries" in row_keys else 0,
            dead_letter_reason=s_row["dead_letter_reason"] if "dead_letter_reason" in row_keys else None,
            started_at=s_row["started_at"],
            completed_at=s_row["completed_at"],
        )

    def _row_to_plan(self, row: sqlite3.Row, steps: List[TaskStep]) -> TaskPlan:
        """Reconstructs a TaskPlan from a tasks table row and step list."""
        exec_log: List[str] = []
        if "execution_log" in row.keys() and row["execution_log"]:
            try:
                exec_log = json.loads(row["execution_log"])
            except Exception:
                exec_log = []

        status_val = row["status"]
        try:
            status = TaskStatus(status_val)
        except ValueError:
            try:
                status = TaskStatus(status_val.lower())
            except ValueError:
                status = TaskStatus.PENDING

        summary_val = ""
        if "final_summary" in row.keys() and row["final_summary"]:
            summary_val = row["final_summary"]
        elif "summary" in row.keys() and row["summary"]:
            summary_val = row["summary"]

        parent_plan_id = row["parent_plan_id"] if "parent_plan_id" in row.keys() else None
        return TaskPlan(
            id=row["id"],
            objective=row["objective"],
            parent_plan_id=parent_plan_id,
            steps=steps,
            status=status,
            approved=bool(row["approved"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            execution_log=exec_log,
            final_summary=summary_val or None,
        )

    def save_plan(self, plan: TaskPlan) -> None:
        """Persists or updates an entire TaskPlan and all its steps."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                if isinstance(plan.status, TaskStatus):
                    status_str = plan.status.value
                else:
                    try:
                        status_str = TaskStatus(str(plan.status).lower()).value
                    except ValueError:
                        status_str = str(plan.status).lower()
                summary_str = plan.final_summary or ""

                # Upsert task plan
                cur.execute(
                    """
                    INSERT INTO tasks (
                        id, objective, status, approved, created_at, updated_at, execution_log, summary, final_summary, parent_plan_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        objective = excluded.objective,
                        status = excluded.status,
                        approved = excluded.approved,
                        updated_at = excluded.updated_at,
                        execution_log = excluded.execution_log,
                        summary = excluded.summary,
                        final_summary = excluded.final_summary,
                        parent_plan_id = excluded.parent_plan_id;
                    """,
                    (
                        plan.id,
                        plan.objective,
                        status_str,
                        1 if plan.approved else 0,
                        plan.created_at,
                        plan.updated_at,
                        json.dumps(plan.execution_log or []),
                        summary_str,
                        summary_str,
                        plan.parent_plan_id,
                    ),
                )

                # Delete steps that might no longer exist
                current_step_ids = [s.id for s in plan.steps]
                if current_step_ids:
                    placeholders = ",".join("?" for _ in current_step_ids)
                    cur.execute(
                        f"DELETE FROM task_steps WHERE plan_id = ? AND id NOT IN ({placeholders});",
                        [plan.id] + current_step_ids,
                    )
                else:
                    cur.execute("DELETE FROM task_steps WHERE plan_id = ?;", (plan.id,))

                # Upsert each step
                for idx, step in enumerate(plan.steps):
                    ver_json = None
                    if step.verification:
                        ver_json = json.dumps(
                            {
                                "type": (
                                    step.verification.type.value
                                    if isinstance(step.verification.type, VerificationType)
                                    else str(step.verification.type)
                                ),
                                "target": step.verification.target,
                                "expected": step.verification.expected,
                                "passed": step.verification.passed,
                                "message": step.verification.message,
                            }
                        )

                    if isinstance(step.status, TaskStatus):
                        step_status_str = step.status.value
                    else:
                        try:
                            step_status_str = TaskStatus(str(step.status).lower()).value
                        except ValueError:
                            step_status_str = str(step.status).lower()

                    cur.execute(
                        """
                        INSERT INTO task_steps (
                            id, plan_id, step_index, title, description, tool_name,
                            arguments_json, dependencies_json, status, result, error,
                            verification_json, idempotency_key, retry_count, max_retries,
                            dead_letter_reason, started_at, completed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            plan_id = excluded.plan_id,
                            step_index = excluded.step_index,
                            title = excluded.title,
                            description = excluded.description,
                            tool_name = excluded.tool_name,
                            arguments_json = excluded.arguments_json,
                            dependencies_json = excluded.dependencies_json,
                            status = excluded.status,
                            result = excluded.result,
                            error = excluded.error,
                            verification_json = excluded.verification_json,
                            idempotency_key = excluded.idempotency_key,
                            retry_count = excluded.retry_count,
                            max_retries = excluded.max_retries,
                            dead_letter_reason = excluded.dead_letter_reason,
                            started_at = excluded.started_at,
                            completed_at = excluded.completed_at;
                        """,
                        (
                            step.id,
                            plan.id,
                            idx,
                            step.title,
                            step.description or "",
                            step.tool_name,
                            json.dumps(step.arguments or {}),
                            json.dumps(step.dependencies or []),
                            step_status_str,
                            step.result if step.result is not None else "",
                            step.error if step.error is not None else "",
                            ver_json,
                            step.idempotency_key,
                            int(step.retry_count or 0),
                            int(step.max_retries if step.max_retries is not None else 0),
                            step.dead_letter_reason,
                            step.started_at,
                            step.completed_at,
                        ),
                    )

                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def get_plan(self, plan_id: str) -> Optional[TaskPlan]:
        """Retrieves a full TaskPlan and its reconstructed steps by ID."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("SELECT * FROM tasks WHERE id = ?;", (plan_id,))
                row = cur.fetchone()
                if not row:
                    return None

                cur.execute(
                    "SELECT * FROM task_steps WHERE plan_id = ? ORDER BY step_index ASC;",
                    (plan_id,),
                )
                step_rows = cur.fetchall()
                steps = [self._row_to_step(s_row) for s_row in step_rows]
                return self._row_to_plan(row, steps)
            finally:
                cur.close()

    def list_plans(
        self,
        status: Optional[Union[TaskStatus, str]] = None,
        limit: int = 50,
    ) -> List[TaskPlan]:
        """Lists plans matching status filter, ordered newest first."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                if status is not None:
                    if isinstance(status, TaskStatus):
                        status_str = status.value
                    else:
                        try:
                            status_str = TaskStatus(str(status).lower()).value
                        except ValueError:
                            status_str = str(status).lower()
                    cur.execute(
                        "SELECT id FROM tasks WHERE LOWER(status) = LOWER(?) ORDER BY created_at DESC LIMIT ?;",
                        (status_str, limit),
                    )
                else:
                    cur.execute(
                        "SELECT id FROM tasks ORDER BY created_at DESC LIMIT ?;",
                        (limit,),
                    )
                ids = [r["id"] for r in cur.fetchall()]
            finally:
                cur.close()

        plans: List[TaskPlan] = []
        for pid in ids:
            p = self.get_plan(pid)
            if p:
                plans.append(p)
        return plans

    def update_step(self, step: TaskStep, plan_id: Optional[str] = None) -> bool:
        """Updates status, result, error, and verification outcome of a step."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                ver_json = None
                if step.verification:
                    ver_json = json.dumps(
                        {
                            "type": (
                                step.verification.type.value
                                if isinstance(step.verification.type, VerificationType)
                                else str(step.verification.type)
                            ),
                            "target": step.verification.target,
                            "expected": step.verification.expected,
                            "passed": step.verification.passed,
                            "message": step.verification.message,
                        }
                    )

                if isinstance(step.status, TaskStatus):
                    step_status_str = step.status.value
                else:
                    try:
                        step_status_str = TaskStatus(str(step.status).lower()).value
                    except ValueError:
                        step_status_str = str(step.status).lower()

                cur.execute(
                    """
                    UPDATE task_steps SET
                        status = ?,
                        result = ?,
                        error = ?,
                        verification_json = ?,
                        idempotency_key = ?,
                        retry_count = ?,
                        max_retries = ?,
                        dead_letter_reason = ?,
                        started_at = ?,
                        completed_at = ?
                    WHERE id = ?;
                    """,
                    (
                        step_status_str,
                        step.result if step.result is not None else "",
                        step.error if step.error is not None else "",
                        ver_json,
                        step.idempotency_key,
                        int(step.retry_count or 0),
                        int(step.max_retries if step.max_retries is not None else 0),
                        step.dead_letter_reason,
                        step.started_at,
                        step.completed_at,
                        step.id,
                    ),
                )
                updated = cur.rowcount > 0

                # Update updated_at on the parent task
                now = time.time()
                if plan_id:
                    cur.execute("UPDATE tasks SET updated_at = ? WHERE id = ?;", (now, plan_id))
                else:
                    cur.execute(
                        """
                        UPDATE tasks SET updated_at = ?
                        WHERE id = (SELECT plan_id FROM task_steps WHERE id = ?);
                        """,
                        (now, step.id),
                    )

                cur.execute("COMMIT;")
                return updated
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def update_plan_status(
        self,
        plan_id: str,
        status: Union[TaskStatus, str],
        summary: Optional[str] = None,
    ) -> bool:
        """Updates plan status and summary."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                if isinstance(status, TaskStatus):
                    status_str = status.value
                else:
                    try:
                        status_str = TaskStatus(str(status).lower()).value
                    except ValueError:
                        status_str = str(status).lower()
                now = time.time()
                cur.execute("BEGIN IMMEDIATE;")
                if summary is not None:
                    cur.execute(
                        """
                        UPDATE tasks SET status = ?, summary = ?, final_summary = ?, updated_at = ? WHERE id = ?;
                        """,
                        (status_str, summary, summary, now, plan_id),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?;
                        """,
                        (status_str, now, plan_id),
                    )
                updated = cur.rowcount > 0
                cur.execute("COMMIT;")
                return updated
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def get_step(self, step_id: str) -> Optional[TaskStep]:
        """Retrieves a single step by ID."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("SELECT * FROM task_steps WHERE id = ?;", (step_id,))
                row = cur.fetchone()
                if row is None:
                    return None
                return self._row_to_step(row)
            finally:
                cur.close()

    def delete_plan(self, plan_id: str) -> bool:
        """Deletes a plan and cascades to its steps."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute("DELETE FROM task_steps WHERE plan_id = ?;", (plan_id,))
                cur.execute("DELETE FROM tasks WHERE id = ?;", (plan_id,))
                deleted = cur.rowcount > 0
                cur.execute("COMMIT;")
                return deleted
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def recover_interrupted_plans(self) -> List[TaskPlan]:
        """Queries for plans left in IN_PROGRESS or WAITING_APPROVAL after an abnormal termination.

        For each interrupted plan, resets steps stuck in IN_PROGRESS or WAITING_APPROVAL back to PENDING
        so that execution can be cleanly resumed from where it stopped without repeating completed steps.
        If all steps in a plan were already completed, updates the plan status to COMPLETED.
        """
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute(
                    """
                    SELECT id FROM tasks
                    WHERE LOWER(status) IN ('in_progress', 'waiting_approval')
                    ORDER BY updated_at DESC;
                    """
                )
                plan_ids = [r["id"] for r in cur.fetchall()]
            finally:
                cur.close()

        recovered_plans: List[TaskPlan] = []
        for pid in plan_ids:
            plan = self.get_plan(pid)
            if not plan:
                continue

            # If all steps were already completed prior to interruption, mark plan COMPLETED
            if plan.is_successful():
                plan.status = TaskStatus.COMPLETED
                plan.updated_at = time.time()
                self.save_plan(plan)
                continue

            # If all steps have already reached terminal state, finalize plan status
            if plan.is_complete():
                plan.status = TaskStatus.COMPLETED if plan.is_successful() else TaskStatus.FAILED
                plan.updated_at = time.time()
                self.save_plan(plan)
                continue

            needs_save = False
            for step in plan.steps:
                # Reset steps that were interrupted mid-execution or while awaiting approval
                if step.status == TaskStatus.IN_PROGRESS:
                    step.status = TaskStatus.PENDING
                    step.error = "Execution interrupted by system exit. Ready to resume."
                    needs_save = True
                elif step.status == TaskStatus.WAITING_APPROVAL:
                    step.status = TaskStatus.PENDING
                    step.error = "Execution interrupted while waiting for approval. Ready to resume."
                    needs_save = True

            if needs_save:
                plan.updated_at = time.time()
                self.save_plan(plan)

            recovered_plans.append(plan)

        return recovered_plans

    def has_completed_idempotency_key(self, key: str) -> Optional[Dict[str, Any]]:
        """Returns recorded completion metadata if an idempotency key already completed."""
        if not key:
            return None
        with self._lock:
            if self._conn is None:
                return None
            cur = self._conn.cursor()
            try:
                cur.execute(
                    "SELECT idempotency_key, plan_id, step_id, tool_name, status, result, completed_at FROM step_idempotency WHERE idempotency_key = ?;",
                    (key,),
                )
                row = cur.fetchone()
                return dict(row) if row is not None else None
            finally:
                cur.close()

    def record_idempotency_completion(
        self,
        key: str,
        plan_id: str,
        step_id: str,
        tool_name: Optional[str],
        result: str = "",
    ) -> None:
        """Persists a completed idempotency key so crash recovery never replays duplicate mutations."""
        if not key:
            return
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO step_idempotency (
                        idempotency_key, plan_id, step_id, tool_name, status, result, completed_at
                    ) VALUES (?, ?, ?, ?, 'completed', ?, ?)
                    ON CONFLICT(idempotency_key) DO UPDATE SET
                        status = 'completed',
                        result = excluded.result,
                        completed_at = excluded.completed_at;
                    """,
                    (key, plan_id, step_id, tool_name, result or "", time.time()),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def record_subagent_run(
        self,
        *,
        run_id: str,
        parent_session_id: str,
        child_session_id: str,
        parent_role: str,
        target_role: str,
        objective: str,
        depth: int,
        status: str,
        created_at: Optional[float] = None,
    ) -> None:
        """Persists initial trace entry for a bounded subagent delegation run."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    INSERT INTO subagent_runs (
                        run_id, parent_session_id, child_session_id, parent_role, target_role,
                        objective, depth, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id) DO UPDATE SET
                        status = excluded.status,
                        objective = excluded.objective;
                    """,
                    (
                        run_id,
                        parent_session_id,
                        child_session_id,
                        parent_role,
                        target_role,
                        objective,
                        int(depth),
                        status,
                        float(created_at if created_at is not None else time.time()),
                    ),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def update_subagent_run(
        self,
        *,
        run_id: str,
        status: str,
        output: str = "",
        validated: bool = False,
        validation_note: str = "",
        tools_used: Optional[List[str]] = None,
        token_usage: Optional[Dict[str, int]] = None,
        duration_ms: float = 0.0,
        error: Optional[str] = None,
        completed_at: Optional[float] = None,
    ) -> None:
        """Updates a subagent_runs row with final output, validation verdict, and telemetry."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                cur.execute("BEGIN IMMEDIATE;")
                cur.execute(
                    """
                    UPDATE subagent_runs
                    SET status = ?, output = ?, validated = ?, validation_note = ?,
                        tools_used_json = ?, token_usage_json = ?, duration_ms = ?,
                        error = ?, completed_at = ?
                    WHERE run_id = ?;
                    """,
                    (
                        status,
                        output or "",
                        1 if validated else 0,
                        validation_note or "",
                        json.dumps(list(tools_used or [])),
                        json.dumps(dict(token_usage or {})),
                        float(duration_ms),
                        error,
                        float(completed_at if completed_at is not None else time.time()),
                        run_id,
                    ),
                )
                cur.execute("COMMIT;")
            except Exception:
                try:
                    cur.execute("ROLLBACK;")
                except Exception:
                    pass
                raise
            finally:
                cur.close()

    def list_subagent_runs(
        self,
        limit: int = 50,
        parent_session_id: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Lists persisted subagent delegation audit rows ordered newest-first."""
        with self._lock:
            if self._conn is None:
                raise RuntimeError("Database connection is closed.")
            cur = self._conn.cursor()
            try:
                if parent_session_id:
                    cur.execute(
                        """
                        SELECT * FROM subagent_runs
                        WHERE parent_session_id = ?
                        ORDER BY created_at DESC LIMIT ?;
                        """,
                        (parent_session_id, int(limit)),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM subagent_runs ORDER BY created_at DESC LIMIT ?;",
                        (int(limit),),
                    )
                rows = cur.fetchall()
            finally:
                cur.close()

        out: List[Dict[str, Any]] = []
        for row in rows:
            try:
                tools_used = json.loads(row["tools_used_json"] or "[]")
            except Exception:
                tools_used = []
            try:
                token_usage = json.loads(row["token_usage_json"] or "{}")
            except Exception:
                token_usage = {}
            out.append({
                "run_id": row["run_id"],
                "parent_session_id": row["parent_session_id"],
                "child_session_id": row["child_session_id"],
                "parent_role": row["parent_role"],
                "target_role": row["target_role"],
                "objective": row["objective"],
                "depth": int(row["depth"]),
                "status": row["status"],
                "output": row["output"] or "",
                "validated": bool(row["validated"]),
                "validation_note": row["validation_note"] or "",
                "tools_used": tools_used,
                "token_usage": token_usage,
                "duration_ms": float(row["duration_ms"] or 0.0),
                "error": row["error"],
                "created_at": float(row["created_at"]),
                "completed_at": float(row["completed_at"]) if row["completed_at"] is not None else None,
            })
        return out

    # ── Proactive Rules & Notifications ─────────────────────────────────

    def create_proactive_rule(
        self,
        *,
        name: str,
        trigger_type: str,
        trigger_spec: Optional[Dict[str, Any]] = None,
        action_type: str = "notify",
        action_spec: Optional[Dict[str, Any]] = None,
        autonomy_level: int = 2,
        permission_tier: int = 1,
        user_signed: bool = False,
        enabled: bool = True,
        rule_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        rid = str(rule_id or f"rule-{uuid.uuid4().hex[:10]}")
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT OR REPLACE INTO proactive_rules (
                        id, name, trigger_type, trigger_spec_json, action_type, action_spec_json,
                        autonomy_level, permission_tier, user_signed, enabled, last_triggered_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?);
                    """,
                    (
                        rid,
                        str(name),
                        str(trigger_type),
                        json.dumps(trigger_spec or {}),
                        str(action_type),
                        json.dumps(action_spec or {}),
                        int(autonomy_level),
                        int(permission_tier),
                        1 if user_signed else 0,
                        1 if enabled else 0,
                        now,
                    ),
                )
                self._conn.commit()
            finally:
                cur.close()
        return self.get_proactive_rule(rid) or {"id": rid, "name": name}

    def get_proactive_rule(self, rule_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute("SELECT * FROM proactive_rules WHERE id = ?;", (rule_id,))
                row = cur.fetchone()
            finally:
                cur.close()
        return self._row_to_proactive_rule(row) if row else None

    def list_proactive_rules(self, *, enabled_only: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                if enabled_only:
                    cur.execute("SELECT * FROM proactive_rules WHERE enabled = 1 ORDER BY created_at DESC;")
                else:
                    cur.execute("SELECT * FROM proactive_rules ORDER BY created_at DESC;")
                rows = cur.fetchall()
            finally:
                cur.close()
        return [self._row_to_proactive_rule(row) for row in rows]

    def set_proactive_rule_enabled(self, rule_id: str, enabled: bool) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    "UPDATE proactive_rules SET enabled = ? WHERE id = ?;",
                    (1 if enabled else 0, rule_id),
                )
                self._conn.commit()
                return cur.rowcount > 0
            finally:
                cur.close()

    def mark_proactive_rule_triggered(self, rule_id: str, triggered_at: Optional[float] = None) -> None:
        ts = float(triggered_at if triggered_at is not None else time.time())
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    "UPDATE proactive_rules SET last_triggered_at = ? WHERE id = ?;",
                    (ts, rule_id),
                )
                self._conn.commit()
            finally:
                cur.close()

    def delete_proactive_rule(self, rule_id: str) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute("DELETE FROM proactive_rules WHERE id = ?;", (rule_id,))
                self._conn.commit()
                return cur.rowcount > 0
            finally:
                cur.close()

    def _row_to_proactive_rule(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "trigger_type": row["trigger_type"],
            "trigger_spec": json.loads(row["trigger_spec_json"] or "{}"),
            "action_type": row["action_type"],
            "action_spec": json.loads(row["action_spec_json"] or "{}"),
            "autonomy_level": int(row["autonomy_level"]),
            "permission_tier": int(row["permission_tier"]),
            "user_signed": bool(row["user_signed"]),
            "enabled": bool(row["enabled"]),
            "last_triggered_at": float(row["last_triggered_at"]) if row["last_triggered_at"] is not None else None,
            "created_at": float(row["created_at"]),
        }

    def create_proactive_notification(
        self,
        *,
        rule_id: Optional[str],
        level: int,
        title: str,
        body: str,
        status: str = "unread",
        payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        nid = f"notif-{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    """
                    INSERT INTO proactive_notifications (
                        id, rule_id, level, title, body, status, payload_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        nid,
                        rule_id,
                        int(level),
                        str(title),
                        str(body),
                        str(status),
                        json.dumps(payload or {}),
                        now,
                    ),
                )
                self._conn.commit()
            finally:
                cur.close()
        return {
            "id": nid,
            "rule_id": rule_id,
            "level": int(level),
            "title": str(title),
            "body": str(body),
            "status": str(status),
            "payload": dict(payload or {}),
            "created_at": now,
        }

    def list_proactive_notifications(self, limit: int = 50, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                if status:
                    cur.execute(
                        "SELECT * FROM proactive_notifications WHERE status = ? ORDER BY created_at DESC LIMIT ?;",
                        (status, int(limit)),
                    )
                else:
                    cur.execute(
                        "SELECT * FROM proactive_notifications ORDER BY created_at DESC LIMIT ?;",
                        (int(limit),),
                    )
                rows = cur.fetchall()
            finally:
                cur.close()
        return [
            {
                "id": row["id"],
                "rule_id": row["rule_id"],
                "level": int(row["level"]),
                "title": row["title"],
                "body": row["body"],
                "status": row["status"],
                "payload": json.loads(row["payload_json"] or "{}"),
                "created_at": float(row["created_at"]),
            }
            for row in rows
        ]

    def update_proactive_notification_status(self, notification_id: str, status: str = "read") -> bool:
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    "UPDATE proactive_notifications SET status = ? WHERE id = ?;",
                    (str(status), notification_id),
                )
                self._conn.commit()
                return cur.rowcount > 0
            finally:
                cur.close()

    def close(self) -> None:
        """Closes the underlying SQLite connection."""
        with self._lock:
            if self._conn:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def __enter__(self) -> TaskStorage:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()
