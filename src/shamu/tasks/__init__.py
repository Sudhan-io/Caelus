"""S.H.A.M.U. Milestone 3: Task Planning and Execution subsystem."""

from shamu.tasks.executor import (
    TaskExecutor,
    TaskRunner,
    verify_postcondition,
    format_task_episodic_memory,
    ingest_task_execution_report,
)
from shamu.tasks.models import (
    PlanCompletedEvent,
    PlanStartedEvent,
    StepCompletedEvent,
    StepFailedEvent,
    StepStartedEvent,
    StepVerification,
    StepWaitingApprovalEvent,
    TaskEvent,
    TaskExecutionReport,
    TaskPlan,
    TaskStatus,
    TaskStep,
    VerificationType,
)
from shamu.tasks.planner import (
    PlanValidationError,
    TaskPlanner,
    detect_planning_intent,
    get_execution_order,
    validate_plan_dag,
)
from shamu.tasks.storage import TaskStorage
from shamu.tasks.ui_bridge import (
    TaskUIBridge,
    render_plan_markdown,
    render_report_markdown,
    render_plan_html,
    render_report_html,
)

__all__ = [
    "TaskStatus",
    "VerificationType",
    "StepVerification",
    "TaskStep",
    "TaskPlan",
    "TaskEvent",
    "PlanStartedEvent",
    "StepStartedEvent",
    "StepWaitingApprovalEvent",
    "StepCompletedEvent",
    "StepFailedEvent",
    "PlanCompletedEvent",
    "TaskExecutionReport",
    "TaskPlanner",
    "detect_planning_intent",
    "PlanValidationError",
    "validate_plan_dag",
    "get_execution_order",
    "TaskExecutor",
    "TaskRunner",
    "format_task_episodic_memory",
    "ingest_task_execution_report",
    "verify_postcondition",
    "TaskStorage",
    "TaskUIBridge",
    "render_plan_markdown",
    "render_report_markdown",
    "render_plan_html",
    "render_report_html",
]
