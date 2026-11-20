"""UI bridge for task planning and execution across CLI (Rich) and GUI (PySide6)."""

from __future__ import annotations

import logging
from typing import Any, Optional, Set, Tuple

from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from enum import Enum

try:
    from caelus.ui.bridge import CompanionState
except Exception:
    class CompanionState(str, Enum):  # type: ignore
        IDLE = "idle"
        LISTENING = "listening"
        THINKING = "thinking"
        SPEAKING = "speaking"
        WAITING_APPROVAL = "waiting_approval"
        ERROR = "error"

from caelus.tasks.models import (
    PlanCompletedEvent,
    PlanStartedEvent,
    StepCompletedEvent,
    StepFailedEvent,
    StepStartedEvent,
    StepWaitingApprovalEvent,
    TaskEvent,
    TaskExecutionReport,
    TaskPlan,
    TaskStatus,
    TaskStep,
)

logger = logging.getLogger(__name__)


class TaskUIBridge:
    """Bridges task events and models to terminal (Rich) and desktop GUI (PySide6)."""

    def __init__(
        self,
        console: Optional[Console] = None,
        gui_bridge: Optional[Any] = None,
    ) -> None:
        self.console = console or Console()
        if isinstance(getattr(self.console, "width", None), int) and self.console.width < 120:
            self.console.width = 120
        self.gui_bridge = gui_bridge
        self._handled_events: Set[Tuple[Any, ...]] = set()

    def _get_event_key(self, event: TaskEvent) -> Tuple[Any, ...]:
        """Generates a unique deduplication key for an event to prevent duplicate output."""
        if isinstance(event, PlanStartedEvent):
            return (event.plan_id, "plan_started")
        elif isinstance(event, StepStartedEvent):
            return (event.plan_id, event.step_id, "step_started")
        elif isinstance(event, StepWaitingApprovalEvent):
            return (event.plan_id, event.step_id, "step_waiting")
        elif isinstance(event, StepCompletedEvent):
            return (event.plan_id, event.step_id, "step_completed")
        elif isinstance(event, StepFailedEvent):
            return (event.plan_id, event.step_id, "step_failed")
        elif isinstance(event, PlanCompletedEvent):
            return (event.plan_id, "plan_completed")
        return (event.plan_id, type(event).__name__, id(event))

    def _emit_gui_signal(self, signal_name: str, args_multi: tuple, arg_single: Any = None) -> None:
        """Safely forwards a payload to a PySide6 signal on gui_bridge, handling both multi-arg and single-arg forms."""
        if self.gui_bridge is None:
            return
        sig = getattr(self.gui_bridge, signal_name, None)
        if sig is None or not hasattr(sig, "emit"):
            return
        try:
            sig.emit(*args_multi)
        except TypeError:
            try:
                if hasattr(sig, "__getitem__"):
                    sig[object].emit(arg_single if arg_single is not None else args_multi[0])
                else:
                    sig.emit(arg_single if arg_single is not None else args_multi[0])
            except Exception as e:
                logger.debug("Failed fallback emit for %s: %s", signal_name, e)
        except Exception as exc:
            logger.debug("Failed to emit %s on gui_bridge: %s", signal_name, exc)

    def render_plan(self, plan: TaskPlan) -> Table:
        """Constructs a Rich Table displaying the structured task execution plan."""
        table = Table(
            title=f"📋 Task Plan: [bold cyan]{escape(plan.objective)}[/bold cyan]",
            caption=f"Plan ID: {escape(plan.id)} | Steps: {len(plan.steps)}",
            border_style="cyan",
            header_style="bold cyan",
        )
        table.add_column("#", justify="center", style="dim")
        table.add_column("Step ID", style="bold yellow")
        table.add_column("Title & Description", style="white")
        table.add_column("Tool Call", style="cyan")
        table.add_column("Prerequisites", style="magenta")
        table.add_column("Verification", style="green")
        table.add_column("Status", justify="center", style="blue")

        for i, step in enumerate(plan.steps, 1):
            tool_str = step.tool_name or "[dim]None[/dim]"
            deps_str = ", ".join(step.dependencies) if step.dependencies else "[dim]None[/dim]"

            ver_str = "[dim]None[/dim]"
            if step.verification:
                ver_str = f"{step.verification.type.value}: {step.verification.target}"
                if step.verification.expected:
                    ver_str += f" (expected: '{step.verification.expected}')"

            status_style = {
                TaskStatus.PENDING: "[dim]PENDING[/dim]",
                TaskStatus.WAITING_APPROVAL: "[bold yellow]APPROVAL[/bold yellow]",
                TaskStatus.IN_PROGRESS: "[bold cyan]RUNNING[/bold cyan]",
                TaskStatus.COMPLETED: "[bold green]COMPLETED[/bold green]",
                TaskStatus.FAILED: "[bold red]FAILED[/bold red]",
                TaskStatus.SKIPPED: "[dim yellow]SKIPPED[/dim yellow]",
            }.get(step.status, str(step.status.value))

            desc_text = f"[bold]{escape(step.title)}[/bold]"
            if step.description:
                desc_text += f"\n[dim]{escape(step.description)}[/dim]"

            table.add_row(
                str(i),
                escape(step.id),
                desc_text,
                tool_str,
                deps_str,
                ver_str,
                status_style,
            )

        self.console.print(table)
        self._emit_gui_signal(
            "task_plan_created",
            (plan.id, plan.objective, len(plan.steps)),
            arg_single=plan,
        )
        return table

    def print_plan(self, plan: TaskPlan) -> None:
        """Prints the structured plan table to the terminal."""
        self.render_plan(plan)

    def display_plan(self, plan: TaskPlan) -> Table:
        """Alias for render_plan."""
        return self.render_plan(plan)

    def on_event(self, event: TaskEvent) -> None:
        """Handles real-time task progress events, printing to terminal and emitting GUI signals."""
        key = self._get_event_key(event)
        if key in self._handled_events:
            return
        self._handled_events.add(key)

        if isinstance(event, PlanStartedEvent):
            self.console.print(Panel(
                f"[bold cyan]Objective:[/bold cyan] {escape(event.objective)}\n"
                f"[bold]Total Steps:[/bold] {event.total_steps}",
                title="[bold cyan]🚀 Starting Execution of Task Plan[/bold cyan]",
                border_style="cyan",
            ))
            self._emit_gui_signal(
                "task_plan_created",
                (event.plan_id, event.objective, event.total_steps),
                arg_single=event,
            )
            self._emit_gui_signal(
                "task_step_progress",
                ("plan", "started", event.objective),
                arg_single=event,
            )
            self._emit_gui_signal("status_updated", (f"Executing plan ({event.total_steps} steps)...",), arg_single=f"Executing plan ({event.total_steps} steps)...")
            self._emit_gui_signal(
                "companion_state_changed",
                (CompanionState.THINKING.value,),
                arg_single=CompanionState.THINKING.value,
            )

        elif isinstance(event, StepStartedEvent):
            step_tag = escape(f"[{event.step_id}]")
            tool_info = f" -> Tool: [cyan]{escape(event.tool_name)}[/cyan]" if event.tool_name else ""
            self.console.print(f"  [bold blue]▶ Step {step_tag}:[/bold blue] {escape(event.step_title)}{tool_info}")
            self._emit_gui_signal(
                "task_step_progress",
                (event.step_id, "in_progress", ""),
                arg_single=event,
            )
            self._emit_gui_signal("status_updated", (f"Step {event.step_id}: {event.step_title}",), arg_single=f"Step {event.step_id}: {event.step_title}")
            self._emit_gui_signal(
                "companion_state_changed",
                (CompanionState.THINKING.value,),
                arg_single=CompanionState.THINKING.value,
            )

        elif isinstance(event, StepWaitingApprovalEvent):
            step_tag = escape(f"[{event.step_id}]")
            self.console.print(
                f"  [bold yellow]⚠️ Approval Required for {step_tag}:[/bold yellow] Tool [cyan]{escape(event.tool_name)}[/cyan]"
            )
            self._emit_gui_signal(
                "task_step_progress",
                (event.step_id, "waiting_approval", event.tool_name),
                arg_single=event,
            )
            self._emit_gui_signal("status_updated", (f"Waiting approval: {event.tool_name}",), arg_single=f"Waiting approval: {event.tool_name}")
            self._emit_gui_signal(
                "companion_state_changed",
                (CompanionState.WAITING_APPROVAL.value,),
                arg_single=CompanionState.WAITING_APPROVAL.value,
            )

        elif isinstance(event, StepCompletedEvent):
            step_tag = escape(f"[{event.step_id}]")
            ver_status = " [green]✓ Verified[/green]" if event.verified else " [yellow]! Unverified[/yellow]"
            self.console.print(f"  [bold green]✓ Step {step_tag} Completed[/bold green]{ver_status}")
            res_summary = (event.result or "").strip()
            if res_summary:
                lines = res_summary.splitlines()
                first_line = lines[0][:120] + ("..." if len(lines[0]) > 120 or len(lines) > 1 else "")
                self.console.print(f"    [dim]↳ {escape(first_line)}[/dim]")
            self._emit_gui_signal(
                "task_step_progress",
                (event.step_id, "completed", event.result),
                arg_single=event,
            )
            self._emit_gui_signal(
                "companion_state_changed",
                (CompanionState.THINKING.value,),
                arg_single=CompanionState.THINKING.value,
            )

        elif isinstance(event, StepFailedEvent):
            step_tag = escape(f"[{event.step_id}]")
            self.console.print(f"  [bold red]✗ Step {step_tag} Failed:[/bold red] {escape(event.error)}")
            self._emit_gui_signal(
                "task_step_progress",
                (event.step_id, "failed", event.error),
                arg_single=event,
            )
            self._emit_gui_signal(
                "companion_state_changed",
                (CompanionState.ERROR.value,),
                arg_single=CompanionState.ERROR.value,
            )

        elif isinstance(event, PlanCompletedEvent):
            style = "green" if event.success else "red"
            sym = "✓" if event.success else "✗"
            title = f"[bold {style}]{sym} Task Plan {'Completed Successfully' if event.success else 'Failed'}[/bold {style}]"
            self.console.print(Panel(
                f"[bold]Summary:[/bold] {escape(event.summary)}\n"
                f"[bold]Steps Completed:[/bold] {event.completed_steps}/{event.total_steps}",
                title=title,
                border_style=style,
            ))
            self._emit_gui_signal(
                "task_plan_completed",
                (event.plan_id, event.success, event.summary),
                arg_single=event,
            )
            self._emit_gui_signal("status_updated", ("Plan completed" if event.success else "Plan failed",), arg_single="Plan completed" if event.success else "Plan failed")
            final_state = CompanionState.IDLE.value if event.success else CompanionState.ERROR.value
            self._emit_gui_signal(
                "companion_state_changed",
                (final_state,),
                arg_single=final_state,
            )

    async def handle_event(self, event: TaskEvent) -> None:
        """Async event handler invoked during TaskExecutor execution."""
        self.on_event(event)

    def render_report(self, report: TaskExecutionReport) -> Panel:
        """Renders the final TaskExecutionReport into a Rich Panel with step details."""
        color = "green" if report.status == TaskStatus.COMPLETED else "red"
        title = f"[bold {color}]Task Execution Summary: {report.status.value.upper()}[/bold {color}]"

        # Build steps breakdown table
        table = Table(
            title="Step Execution Breakdown",
            border_style=color,
            header_style=f"bold {color}",
        )
        table.add_column("Step", style="bold white")
        table.add_column("Title", style="white")
        table.add_column("Tool", style="cyan")
        table.add_column("Status")
        table.add_column("Verified")
        table.add_column("Details")

        for step in report.step_summaries:
            status_val = step.get("status", "")
            if status_val == "completed":
                step_status = "[bold green]COMPLETED[/bold green]"
            elif status_val == "failed":
                step_status = "[bold red]FAILED[/bold red]"
            elif status_val == "skipped":
                step_status = "[bold yellow]SKIPPED[/bold yellow]"
            else:
                step_status = f"[dim]{status_val}[/dim]"

            ver_val = step.get("verified")
            if ver_val is True:
                ver_display = "[green]PASSED[/green]"
            elif ver_val is False:
                ver_display = "[red]FAILED[/red]"
            else:
                ver_display = "[dim]N/A[/dim]"

            details = step.get("error") or step.get("result") or ""
            details_line = details.replace("\n", " ").strip()
            if len(details_line) > 80:
                details_line = details_line[:77] + "..."

            table.add_row(
                escape(step.get("id", "")),
                escape(step.get("title", "")),
                escape(step.get("tool") or "[dim]None[/dim]"),
                step_status,
                ver_display,
                escape(details_line),
            )

        summary_content = (
            f"[bold]Objective:[/bold] {escape(report.objective)}\n"
            f"[bold]Plan ID:[/bold] {escape(report.plan_id)}\n"
            f"[bold]Status:[/bold] [{color}]{report.status.value.upper()}[/{color}]\n"
            f"[bold]Steps Completed:[/bold] {report.completed_steps}/{report.total_steps} "
            f"([dim]Failed: {report.failed_steps}[/dim])\n"
            f"[bold]Duration:[/bold] {report.duration_seconds:.2f}s\n"
            f"[bold]Final Output:[/bold] {escape(report.final_output)}\n"
        )

        self.console.print(Panel(summary_content, title=title, border_style=color))
        self.console.print(table)

        return Panel(table, title=title, border_style=color)

    def print_report(self, report: TaskExecutionReport) -> None:
        """Prints the execution report to the terminal."""
        self.render_report(report)

    def display_report(self, report: TaskExecutionReport) -> Panel:
        """Alias for render_report."""
        return self.render_report(report)

    def render_plan_markdown(self, plan: TaskPlan) -> str:
        """Renders the TaskPlan into clean Markdown for display in GUI drawer or preview."""
        return render_plan_markdown(plan)

    def render_report_markdown(self, report: TaskExecutionReport) -> str:
        """Renders the TaskExecutionReport into clean Markdown."""
        return render_report_markdown(report)

    def render_plan_html(self, plan: TaskPlan) -> str:
        """Renders the TaskPlan into styled dark-theme HTML for Qt GUI views."""
        return render_plan_html(plan)

    def render_report_html(self, report: TaskExecutionReport) -> str:
        """Renders the TaskExecutionReport into styled dark-theme HTML for Qt GUI views."""
        return render_report_html(report)


def _get_status_badge(status: Union[TaskStatus, str]) -> Tuple[str, str]:
    """Returns (display_text, hex_color) for a task or step status."""
    val = status.value if isinstance(status, TaskStatus) else str(status).lower()
    color_map = {
        "completed": ("COMPLETED", "#48bb78"),
        "failed": ("FAILED", "#f56565"),
        "in_progress": ("RUNNING", "#4299e1"),
        "waiting_approval": ("APPROVAL REQUIRED", "#ecc94b"),
        "cancelled": ("CANCELLED", "#a0aec0"),
        "skipped": ("SKIPPED", "#ed8936"),
        "pending": ("PENDING", "#718096"),
    }
    return color_map.get(val, (val.upper(), "#a0aec0"))


def render_plan_markdown(plan: TaskPlan) -> str:
    """Renders a TaskPlan DAG and its steps into structured, readable Markdown."""
    total_steps = len(plan.steps)
    completed_steps = sum(1 for s in plan.steps if s.status == TaskStatus.COMPLETED)
    failed_steps = sum(1 for s in plan.steps if s.status == TaskStatus.FAILED)

    pct = int((completed_steps / total_steps * 100)) if total_steps > 0 else 0
    bar_len = 20
    filled = int(bar_len * pct / 100)
    progress_bar = "█" * filled + "░" * (bar_len - filled)

    badge, _ = _get_status_badge(plan.status)

    lines = [
        f"## 📋 Task Plan: {plan.objective}",
        f"**Plan ID:** `{plan.id}` | **Status:** `{badge}` | **Approved:** `{'Yes' if plan.approved else 'No'}`",
        f"**Progress:** `[{progress_bar}]` {pct}% ({completed_steps}/{total_steps} steps completed)",
    ]

    if plan.final_summary:
        lines.append(f"\n> **Summary:** {plan.final_summary}\n")

    lines.append("\n### 🛠️ Execution DAG Steps\n")
    lines.append("| # | Step ID | Title & Description | Tool | Dependencies | Verification | Status |")
    lines.append("|---|---|---|---|---|---|---|")

    for idx, s in enumerate(plan.steps, 1):
        tool = f"`{s.tool_name}`" if s.tool_name else "*None*"
        deps = ", ".join(f"`{d}`" for d in s.dependencies) if s.dependencies else "*None*"
        ver = f"{s.verification.type.value}" if s.verification else "*None*"
        step_badge, _ = _get_status_badge(s.status)

        desc = s.title
        if s.description:
            desc += f"<br><small>*{s.description}*</small>"

        lines.append(f"| {idx} | `{s.id}` | {desc} | {tool} | {deps} | {ver} | **{step_badge}** |")

    return "\n".join(lines)


def render_report_markdown(report: TaskExecutionReport) -> str:
    """Renders a TaskExecutionReport into structured Markdown."""
    badge, _ = _get_status_badge(report.status)
    pct = int((report.completed_steps / report.total_steps * 100)) if report.total_steps > 0 else 0

    lines = [
        f"## 📊 Task Execution Report: {report.objective}",
        f"**Plan ID:** `{report.plan_id}` | **Status:** `{badge}` | **Duration:** `{report.duration_seconds:.2f}s`",
        f"**Completed Steps:** `{report.completed_steps}/{report.total_steps}` ({pct}%) | **Failed:** `{report.failed_steps}`",
    ]

    if report.final_output:
        lines.append(f"\n### 📝 Final Output\n```\n{report.final_output}\n```\n")

    lines.append("### 🔍 Step Breakdown\n")
    lines.append("| Step | Title | Tool | Status | Verified | Details |")
    lines.append("|---|---|---|---|---|---|")

    for s in report.step_summaries:
        s_id = s.get("id", "")
        title = s.get("title", "")
        tool = f"`{s.get('tool')}`" if s.get("tool") else "*None*"
        status_val = s.get("status", "")
        step_badge, _ = _get_status_badge(status_val)

        ver_val = s.get("verified")
        ver_display = "✓ Passed" if ver_val is True else ("✗ Failed" if ver_val is False else "-")

        details = s.get("error") or s.get("result") or ""
        details_single = details.replace("\n", " ").strip()
        if len(details_single) > 60:
            details_single = details_single[:57] + "..."

        lines.append(f"| `{s_id}` | {title} | {tool} | **{step_badge}** | {ver_display} | {details_single} |")

    return "\n".join(lines)


def render_plan_html(plan: TaskPlan) -> str:
    """Renders a TaskPlan into a styled dark-theme HTML card."""
    total_steps = len(plan.steps)
    completed_steps = sum(1 for s in plan.steps if s.status == TaskStatus.COMPLETED)
    pct = int((completed_steps / total_steps * 100)) if total_steps > 0 else 0

    badge, color = _get_status_badge(plan.status)

    html = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background: #1a202c; color: #e2e8f0; border-radius: 8px; padding: 16px; border: 1px solid #2d3748; margin-bottom: 12px;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
        <h3 style="margin: 0; color: #63b3ed; font-size: 16px;">📋 {escape(plan.objective)}</h3>
        <span style="background: {color}; color: #1a202c; padding: 3px 8px; border-radius: 12px; font-size: 11px; font-weight: bold;">{badge}</span>
      </div>
      <div style="color: #a0aec0; font-size: 12px; margin-bottom: 8px;">
        <span>Plan ID: <code style="background: #2d3748; padding: 2px 4px; border-radius: 3px;">{escape(plan.id)}</code></span> &bull;
        <span>Steps: {completed_steps}/{total_steps} ({pct}%)</span> &bull;
        <span>Approved: {'Yes' if plan.approved else 'No'}</span>
      </div>
      <div style="background: #2d3748; border-radius: 4px; height: 6px; overflow: hidden; margin-bottom: 12px;">
        <div style="background: {color}; width: {pct}%; height: 100%;"></div>
      </div>
    """

    if plan.final_summary:
        html += f"""
        <div style="background: #2d3748; border-left: 3px solid {color}; padding: 8px 12px; border-radius: 4px; font-size: 13px; margin-bottom: 12px;">
          {escape(plan.final_summary)}
        </div>
        """

    html += """
      <table style="width: 100%; border-collapse: collapse; font-size: 12px;">
        <thead>
          <tr style="border-bottom: 1px solid #4a5568; text-align: left; color: #a0aec0;">
            <th style="padding: 6px 4px;">#</th>
            <th style="padding: 6px 4px;">Step</th>
            <th style="padding: 6px 4px;">Tool</th>
            <th style="padding: 6px 4px;">Prereqs</th>
            <th style="padding: 6px 4px;">Status</th>
          </tr>
        </thead>
        <tbody>
    """

    for idx, s in enumerate(plan.steps, 1):
        s_badge, s_color = _get_status_badge(s.status)
        tool_str = escape(s.tool_name) if s.tool_name else "<span style='color: #718096;'>None</span>"
        deps_str = escape(", ".join(s.dependencies)) if s.dependencies else "<span style='color: #718096;'>None</span>"

        html += f"""
          <tr style="border-bottom: 1px solid #2d3748;">
            <td style="padding: 6px 4px; color: #718096;">{idx}</td>
            <td style="padding: 6px 4px; font-weight: 500;">{escape(s.title)}</td>
            <td style="padding: 6px 4px; color: #81e6d9;">{tool_str}</td>
            <td style="padding: 6px 4px; color: #d6bcfa;">{deps_str}</td>
            <td style="padding: 6px 4px;"><span style="color: {s_color}; font-weight: bold;">{s_badge}</span></td>
          </tr>
        """

    html += """
        </tbody>
      </table>
    </div>
    """
    return html


def render_report_html(report: TaskExecutionReport) -> str:
    """Renders a TaskExecutionReport into a styled dark-theme HTML card."""
    pct = int((report.completed_steps / report.total_steps * 100)) if report.total_steps > 0 else 0
    badge, color = _get_status_badge(report.status)

    html = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; background: #1a202c; color: #e2e8f0; border-radius: 8px; padding: 16px; border: 1px solid #2d3748; margin-bottom: 12px;">
      <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px;">
        <h3 style="margin: 0; color: #63b3ed; font-size: 16px;">📊 {escape(report.objective)}</h3>
        <span style="background: {color}; color: #1a202c; padding: 3px 8px; border-radius: 12px; font-size: 11px; font-weight: bold;">{badge}</span>
      </div>
      <div style="color: #a0aec0; font-size: 12px; margin-bottom: 8px;">
        <span>Plan ID: <code style="background: #2d3748; padding: 2px 4px; border-radius: 3px;">{escape(report.plan_id)}</code></span> &bull;
        <span>Completed: {report.completed_steps}/{report.total_steps} ({pct}%)</span> &bull;
        <span>Failed: {report.failed_steps}</span> &bull;
        <span>Duration: {report.duration_seconds:.2f}s</span>
      </div>
      <div style="background: #2d3748; border-radius: 4px; height: 6px; overflow: hidden; margin-bottom: 12px;">
        <div style="background: {color}; width: {pct}%; height: 100%;"></div>
      </div>
    """

    if report.final_output:
        html += f"""
        <div style="background: #2d3748; padding: 10px; border-radius: 4px; font-size: 12px; margin-bottom: 12px; white-space: pre-wrap; font-family: monospace;">
          {escape(report.final_output)}
        </div>
        """

    html += """
      <table style="width: 100%; border-collapse: collapse; font-size: 12px;">
        <thead>
          <tr style="border-bottom: 1px solid #4a5568; text-align: left; color: #a0aec0;">
            <th style="padding: 6px 4px;">Step</th>
            <th style="padding: 6px 4px;">Tool</th>
            <th style="padding: 6px 4px;">Status</th>
            <th style="padding: 6px 4px;">Verified</th>
            <th style="padding: 6px 4px;">Details</th>
          </tr>
        </thead>
        <tbody>
    """

    for s in report.step_summaries:
        status_val = s.get("status", "")
        s_badge, s_color = _get_status_badge(status_val)
        tool_str = escape(s.get("tool") or "") or "<span style='color: #718096;'>None</span>"
        ver_val = s.get("verified")
        ver_str = "<span style='color: #48bb78;'>✓ Passed</span>" if ver_val is True else ("<span style='color: #f56565;'>✗ Failed</span>" if ver_val is False else "<span style='color: #718096;'>-</span>")

        details = s.get("error") or s.get("result") or ""
        details_single = escape(details.replace("\n", " ").strip())
        if len(details_single) > 50:
            details_single = details_single[:47] + "..."

        html += f"""
          <tr style="border-bottom: 1px solid #2d3748;">
            <td style="padding: 6px 4px; font-weight: 500;">{escape(s.get("title", ""))}</td>
            <td style="padding: 6px 4px; color: #81e6d9;">{tool_str}</td>
            <td style="padding: 6px 4px;"><span style="color: {s_color}; font-weight: bold;">{s_badge}</span></td>
            <td style="padding: 6px 4px;">{ver_str}</td>
            <td style="padding: 6px 4px; color: #a0aec0; font-size: 11px;">{details_single}</td>
          </tr>
        """

    html += """
        </tbody>
      </table>
    </div>
    """
    return html
