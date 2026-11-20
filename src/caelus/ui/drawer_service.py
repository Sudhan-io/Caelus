"""Drawer Service & Presenter for Caelus Desktop Companion Interface.

Provides structured task history formatting, DAG progress visualizations, and memory search
endpoints tailored for the expandable drawer widget.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime
import html
import logging
import time
from typing import Any, Dict, List, Optional, Sequence, Union

from caelus.memory.hybrid import HybridRetriever
from caelus.memory.sqlite_store import SQLiteMemoryStore
from caelus.tasks.models import TaskExecutionReport, TaskPlan, TaskStatus, TaskStep
from caelus.tasks.storage import TaskStorage
from caelus.tasks.ui_bridge import (
    render_plan_html,
    render_plan_markdown,
    render_report_html,
    render_report_markdown,
)
from caelus.types import MemoryRecord

logger = logging.getLogger(__name__)


def _format_relative_time(ts: float) -> str:
    """Returns human-friendly relative time string (e.g. 'Just now', '5m ago', '2h ago')."""
    if not ts or ts <= 0:
        return "Unknown"
    delta = max(0.0, time.time() - ts)
    if delta < 60:
        return "Just now"
    elif delta < 3600:
        mins = int(delta / 60)
        return f"{mins}m ago"
    elif delta < 86400:
        hours = int(delta / 3600)
        return f"{hours}h ago"
    else:
        days = int(delta / 86400)
        if days == 1:
            return "Yesterday"
        elif days < 7:
            return f"{days}d ago"
        dt = datetime.fromtimestamp(ts)
        return dt.strftime("%b %d, %Y")


def _get_status_style(status: Union[TaskStatus, str]) -> Dict[str, str]:
    """Returns display metadata: label, hex background, and text color."""
    val = status.value if isinstance(status, TaskStatus) else str(status).lower()
    styles = {
        "completed": {"label": "COMPLETED", "bg": "#22543d", "fg": "#9ae6b4", "border": "#38a169"},
        "failed": {"label": "FAILED", "bg": "#742a2a", "fg": "#feb2b2", "border": "#e53e3e"},
        "in_progress": {"label": "RUNNING", "bg": "#2b6cb0", "fg": "#bee3f8", "border": "#3182ce"},
        "waiting_approval": {"label": "APPROVAL", "bg": "#744210", "fg": "#fefcbf", "border": "#d69e2e"},
        "cancelled": {"label": "CANCELLED", "bg": "#4a5568", "fg": "#e2e8f0", "border": "#718096"},
        "skipped": {"label": "SKIPPED", "bg": "#7b341e", "fg": "#fbd38d", "border": "#dd6b20"},
        "pending": {"label": "PENDING", "bg": "#2d3748", "fg": "#cbd5e0", "border": "#4a5568"},
    }
    return styles.get(val, {"label": val.upper(), "bg": "#2d3748", "fg": "#cbd5e0", "border": "#4a5568"})


@dataclass
class TaskHistoryItem:
    """Structured representation of a task plan for drawer history listing."""

    plan_id: str
    objective: str
    status: str
    status_label: str
    status_color: str
    created_at: float
    created_at_relative: str
    updated_at: float
    total_steps: int
    completed_steps: int
    failed_steps: int
    progress_pct: int
    duration_seconds: float
    approved: bool
    summary: str
    steps: List[Dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MemorySearchResultItem:
    """Structured representation of a retrieved memory for the drawer memory tab."""

    id: str
    content: str
    content_preview: str
    category: str
    category_label: str
    source: str
    created_at: float
    created_at_relative: str
    score: float
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


class DrawerPresenter:
    """Service presenter delivering presentation-ready data structures and formatting for the GUI drawer."""

    def __init__(
        self,
        task_storage: Optional[TaskStorage] = None,
        memory_store: Optional[SQLiteMemoryStore] = None,
        retriever: Optional[HybridRetriever] = None,
    ) -> None:
        self.task_storage = task_storage
        self.memory_store = memory_store or (getattr(retriever, "store", None) if retriever else None)
        self.retriever = retriever

    def _ensure_task_storage(self) -> TaskStorage:
        if self.task_storage is None:
            self.task_storage = TaskStorage()
        return self.task_storage

    def get_task_history(
        self,
        status: Optional[Union[TaskStatus, str]] = None,
        limit: int = 20,
    ) -> List[TaskHistoryItem]:
        """Fetches and transforms recent task plans into structured TaskHistoryItem objects."""
        storage = self._ensure_task_storage()
        plans = storage.list_plans(status=status, limit=limit)

        items: List[TaskHistoryItem] = []
        for p in plans:
            total = len(p.steps)
            completed = sum(1 for s in p.steps if s.status == TaskStatus.COMPLETED)
            failed = sum(1 for s in p.steps if s.status == TaskStatus.FAILED)
            pct = int(completed / total * 100) if total > 0 else 0

            style = _get_status_style(p.status)

            step_dicts = []
            for s in p.steps:
                s_style = _get_status_style(s.status)
                step_dicts.append({
                    "id": s.id,
                    "title": s.title,
                    "description": s.description,
                    "tool_name": s.tool_name,
                    "dependencies": s.dependencies,
                    "status": s.status.value if isinstance(s.status, TaskStatus) else str(s.status),
                    "status_label": s_style["label"],
                    "status_color": s_style["fg"],
                    "verified": s.verification is not None,
                    "result_preview": (s.result[:80] + "...") if s.result and len(s.result) > 80 else (s.result or ""),
                    "error": s.error,
                })

            duration = max(0.0, (p.updated_at - p.created_at)) if p.updated_at and p.created_at else 0.0

            items.append(
                TaskHistoryItem(
                    plan_id=p.id,
                    objective=p.objective,
                    status=p.status.value if isinstance(p.status, TaskStatus) else str(p.status),
                    status_label=style["label"],
                    status_color=style["fg"],
                    created_at=p.created_at,
                    created_at_relative=_format_relative_time(p.created_at),
                    updated_at=p.updated_at,
                    total_steps=total,
                    completed_steps=completed,
                    failed_steps=failed,
                    progress_pct=pct,
                    duration_seconds=duration,
                    approved=p.approved,
                    summary=p.final_summary or "",
                    steps=step_dicts,
                )
            )
        return items

    def get_task_detail_markdown(self, plan_id: str) -> str:
        """Returns structured Markdown representation of a specific task plan."""
        storage = self._ensure_task_storage()
        plan = storage.get_plan(plan_id)
        if not plan:
            return f"*Plan `{html.escape(plan_id)}` not found.*"
        return render_plan_markdown(plan)

    def get_task_detail_html(self, plan_id: str) -> str:
        """Returns styled HTML card of a specific task plan."""
        storage = self._ensure_task_storage()
        plan = storage.get_plan(plan_id)
        if not plan:
            return f"<div style='color: #f56565;'>Plan <code>{html.escape(plan_id)}</code> not found.</div>"
        return render_plan_html(plan)

    def search_memories(
        self,
        query: str,
        category: Optional[str] = None,
        limit: int = 20,
    ) -> List[MemorySearchResultItem]:
        """Synchronously searches or browses memory records for the drawer."""
        if not self.memory_store:
            return []

        q = query.strip() if query else ""
        if q:
            # Use lexical FTS5 search with category filter
            records = self.memory_store._sync_search_lexical(q, limit=limit, category=category)
        else:
            # List recent records
            records = self.memory_store.list_recent_memories(category=category, limit=limit)

        return [self._record_to_drawer_item(r) for r in records]

    async def search_memories_async(
        self,
        query: str,
        category: Optional[str] = None,
        limit: int = 20,
    ) -> List[MemorySearchResultItem]:
        """Asynchronously searches memories using HybridRetriever if available, or SQLiteStore."""
        q = query.strip() if query else ""
        if q and self.retriever is not None:
            categories = [category] if category else None
            try:
                records = await self.retriever.retrieve(
                    query=q,
                    limit=limit,
                    categories=categories,
                    boost_recent=True,
                )
            except Exception as e:
                logger.debug("Hybrid search failed in drawer presenter: %s", e)
                records = []
        elif self.memory_store is not None:
            if q:
                records = await self.memory_store.search_lexical(q, limit=limit, category=category)
            else:
                records = await self.memory_store.async_list_recent_memories(category=category, limit=limit)
        else:
            records = []

        return [self._record_to_drawer_item(r) for r in records]

    def _record_to_drawer_item(self, r: MemoryRecord) -> MemorySearchResultItem:
        content_clean = r.content.strip()
        preview = (content_clean[:120] + "...") if len(content_clean) > 120 else content_clean
        cat = r.category or "general"
        cat_labels = {
            "task_execution": "Task Execution",
            "task_history": "Task History",
            "preference": "User Preference",
            "facts": "Fact",
            "project": "Project",
            "identity": "Identity",
            "conversation": "Conversation",
        }
        return MemorySearchResultItem(
            id=r.id,
            content=content_clean,
            content_preview=preview,
            category=cat,
            category_label=cat_labels.get(cat, cat.replace("_", " ").title()),
            source=r.source or "memory",
            created_at=r.created_at,
            created_at_relative=_format_relative_time(r.created_at),
            score=getattr(r, "score", 0.0),
            metadata=r.metadata or {},
        )

    def get_memory_categories(self) -> List[Dict[str, Any]]:
        """Returns distinct categories and their counts."""
        if not self.memory_store:
            return []
        return self.memory_store.list_categories()

    def format_memory_html_card(self, item: Union[MemorySearchResultItem, MemoryRecord]) -> str:
        """Renders an individual memory record into a styled HTML card."""
        if isinstance(item, MemoryRecord):
            item = self._record_to_drawer_item(item)

        cat_colors = {
            "task_execution": "#48bb78",
            "preference": "#ecc94b",
            "facts": "#4299e1",
            "project": "#9f7aea",
            "identity": "#ed8936",
        }
        color = cat_colors.get(item.category, "#a0aec0")

        return f"""
        <div style="background: #1a202c; border: 1px solid #2d3748; border-radius: 6px; padding: 10px 12px; margin-bottom: 8px;">
          <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px;">
            <span style="background: #2d3748; color: {color}; border-left: 3px solid {color}; padding: 2px 8px; border-radius: 3px; font-size: 11px; font-weight: bold;">
              {html.escape(item.category_label)}
            </span>
            <span style="color: #718096; font-size: 11px;">{html.escape(item.created_at_relative)}</span>
          </div>
          <div style="color: #e2e8f0; font-size: 13px; line-height: 1.4; white-space: pre-wrap;">
            {html.escape(item.content)}
          </div>
        </div>
        """


# Standalone functional convenience helpers
_DEFAULT_PRESENTER: Optional[DrawerPresenter] = None


def get_drawer_presenter(
    task_storage: Optional[TaskStorage] = None,
    memory_store: Optional[SQLiteMemoryStore] = None,
    retriever: Optional[HybridRetriever] = None,
) -> DrawerPresenter:
    """Returns or creates a DrawerPresenter instance."""
    global _DEFAULT_PRESENTER
    if task_storage or memory_store or retriever or _DEFAULT_PRESENTER is None:
        _DEFAULT_PRESENTER = DrawerPresenter(
            task_storage=task_storage,
            memory_store=memory_store,
            retriever=retriever,
        )
    return _DEFAULT_PRESENTER


def get_drawer_task_history(
    storage: Optional[TaskStorage] = None,
    status: Optional[Union[TaskStatus, str]] = None,
    limit: int = 20,
) -> List[TaskHistoryItem]:
    """Retrieves structured task history items for the drawer widget."""
    return get_drawer_presenter(task_storage=storage).get_task_history(status=status, limit=limit)


def format_drawer_dag_markdown(plan: TaskPlan) -> str:
    """Renders a TaskPlan into structured Markdown for drawer display."""
    return render_plan_markdown(plan)


def format_drawer_dag_html(plan: TaskPlan) -> str:
    """Renders a TaskPlan into styled HTML for drawer display."""
    return render_plan_html(plan)


def search_drawer_memory(
    query: str,
    retriever: Optional[HybridRetriever] = None,
    store: Optional[SQLiteMemoryStore] = None,
    category: Optional[str] = None,
    limit: int = 20,
) -> List[MemorySearchResultItem]:
    """Searches memory records for the drawer search interface."""
    presenter = get_drawer_presenter(memory_store=store, retriever=retriever)
    return presenter.search_memories(query=query, category=category, limit=limit)


async def search_drawer_memory_async(
    query: str,
    retriever: Optional[HybridRetriever] = None,
    store: Optional[SQLiteMemoryStore] = None,
    category: Optional[str] = None,
    limit: int = 20,
) -> List[MemorySearchResultItem]:
    """Asynchronously searches memory records for the drawer search interface."""
    presenter = get_drawer_presenter(memory_store=store, retriever=retriever)
    return await presenter.search_memories_async(query=query, category=category, limit=limit)


def get_drawer_memory_categories(store: Optional[SQLiteMemoryStore] = None) -> List[Dict[str, Any]]:
    """Lists distinct memory categories and their counts."""
    return get_drawer_presenter(memory_store=store).get_memory_categories()
