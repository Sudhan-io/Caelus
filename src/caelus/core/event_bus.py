"""Internal asynchronous pub-sub EventBus for CAELUS."""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class EventMessage:
    """Structured event published on the internal CAELUS EventBus."""

    topic: str
    payload: Dict[str, Any] = field(default_factory=dict)
    source: str = "system"
    event_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "topic": self.topic,
            "payload": dict(self.payload),
            "source": self.source,
            "timestamp": self.timestamp,
        }


EventHandler = Callable[[EventMessage], Any | Awaitable[Any]]


class EventBus:
    """In-process async pub-sub event bus with exception isolation and history."""

    def __init__(self, max_history: int = 200) -> None:
        self._subscribers: Dict[str, Dict[str, EventHandler]] = {}
        self._history: Deque[EventMessage] = deque(maxlen=max(10, int(max_history)))
        self._lock = asyncio.Lock()

    def subscribe(self, topic: str, handler: EventHandler) -> str:
        """Registers a sync or async handler for a topic (or '*' wildcard)."""
        clean_topic = str(topic or "*").strip() or "*"
        sub_id = f"sub-{uuid.uuid4().hex[:12]}"
        self._subscribers.setdefault(clean_topic, {})[sub_id] = handler
        return sub_id

    def unsubscribe(self, subscription_id: str) -> bool:
        """Removes a previously registered subscription ID."""
        removed = False
        for handlers in self._subscribers.values():
            if subscription_id in handlers:
                del handlers[subscription_id]
                removed = True
        return removed

    def recent_events(self, topic: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """Returns recent published events ordered newest-first."""
        items = list(self._history)
        if topic:
            items = [item for item in items if item.topic == topic]
        items.reverse()
        return [item.to_dict() for item in items[: max(1, int(limit))]]

    async def publish(
        self,
        topic: str,
        payload: Optional[Dict[str, Any]] = None,
        *,
        source: str = "system",
    ) -> int:
        """Publishes an event to matching topic and '*' wildcard subscribers."""
        clean_topic = str(topic or "").strip()
        if not clean_topic:
            raise ValueError("Event topic must not be empty")

        msg = EventMessage(
            topic=clean_topic,
            payload=dict(payload or {}),
            source=str(source or "system"),
        )

        async with self._lock:
            self._history.append(msg)
            targets: List[Tuple[str, EventHandler]] = []
            for key in (clean_topic, "*"):
                bucket = self._subscribers.get(key)
                if bucket:
                    targets.extend(bucket.items())

        invoked = 0
        for sub_id, handler in targets:
            try:
                result = handler(msg)
                if inspect.isawaitable(result):
                    await result
                invoked += 1
            except Exception as exc:
                logger.warning(
                    "EventBus handler %s for topic %s failed: %s",
                    sub_id,
                    clean_topic,
                    exc,
                )
        return invoked
