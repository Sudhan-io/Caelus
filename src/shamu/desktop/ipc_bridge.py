"""Versioned IPC Bridge & Message Envelope for S.H.A.M.U. Desktop Experience."""

from __future__ import annotations

import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Signal, Slot

logger = logging.getLogger(__name__)

PROTOCOL_VERSION = "1.0"


class IPCError(Exception):
    """Raised when an IPC message fails schema validation or routing."""


@dataclass
class IPCMessage:
    """Standardized versioned message envelope for all S.H.A.M.U. desktop communication."""
    topic: str
    type: str  # "command" | "event" | "response" | "error"
    payload: Dict[str, Any] = field(default_factory=dict)
    source: str = "backend"
    id: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:16]}")
    version: str = PROTOCOL_VERSION
    timestamp: float = field(default_factory=time.time)
    reply_to: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        """Convert message to dictionary format."""
        return asdict(self)

    def to_json(self) -> str:
        """Serialize envelope to JSON string."""
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> IPCMessage:
        """Construct envelope from dictionary with strict validation."""
        if not isinstance(data, dict):
            raise IPCError(f"IPC payload must be a dict, got {type(data)}")
        
        topic = data.get("topic")
        msg_type = data.get("type")
        if not topic or not isinstance(topic, str):
            raise IPCError("IPC message missing required string field 'topic'")
        if not msg_type or msg_type not in ("command", "event", "response", "error"):
            raise IPCError(f"Invalid IPC message type: {msg_type}")
        
        return cls(
            topic=topic,
            type=msg_type,
            payload=data.get("payload", {}) or {},
            source=data.get("source", "frontend"),
            id=data.get("id", f"msg_{uuid.uuid4().hex[:16]}"),
            version=data.get("version", PROTOCOL_VERSION),
            timestamp=data.get("timestamp", time.time()),
            reply_to=data.get("reply_to"),
        )

    @classmethod
    def from_json(cls, json_str: str) -> IPCMessage:
        """Parse envelope from JSON string."""
        try:
            data = json.loads(json_str)
        except Exception as e:
            raise IPCError(f"Malformed JSON in IPC payload: {e}") from e
        return cls.from_dict(data)

    def make_response(self, payload: Dict[str, Any], topic: Optional[str] = None) -> IPCMessage:
        """Create a response message correlated with this message."""
        return IPCMessage(
            topic=topic or self.topic,
            type="response",
            payload=payload,
            source="backend",
            reply_to=self.id,
        )

    def make_error(self, error_message: str, code: str = "ERROR", detail: Optional[Any] = None) -> IPCMessage:
        """Create an error response message correlated with this message."""
        return IPCMessage(
            topic=self.topic,
            type="error",
            payload={"error": error_message, "code": code, "detail": detail},
            source="backend",
            reply_to=self.id,
        )


class ShamuWebChannelBridge(QObject):
    """QWebChannel endpoint bridging Webview JavaScript and Python Desktop backend."""

    # Signal emitted from Python to JavaScript
    messageReceived = Signal(str)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._handlers: Dict[str, List[Callable[[IPCMessage], Any]]] = {}

    def register_handler(self, topic: str, handler: Callable[[IPCMessage], Any]) -> None:
        """Register a Python callback for messages matching the given topic."""
        if topic not in self._handlers:
            self._handlers[topic] = []
        self._handlers[topic].append(handler)

    @Slot(str)
    def postMessage(self, message_str: str) -> None:
        """Slot invoked by JavaScript inside the QWebEngineView."""
        try:
            msg = IPCMessage.from_json(message_str)
        except IPCError as e:
            logger.warning("Rejected invalid IPC message from frontend: %s", e)
            self.send_message(
                IPCMessage(
                    topic="system.error",
                    type="error",
                    payload={"error": str(e), "raw": message_str[:200]},
                    source="backend",
                )
            )
            return

        handlers = self._handlers.get(msg.topic, [])
        wildcard_handlers = self._handlers.get("*", [])
        all_handlers = handlers + wildcard_handlers

        if not all_handlers:
            logger.debug("No handler registered for IPC topic: %s", msg.topic)
            return

        for handler in all_handlers:
            try:
                handler(msg)
            except Exception as e:
                logger.exception("Error executing handler for topic %s: %s", msg.topic, e)
                self.send_message(msg.make_error(str(e), code="HANDLER_EXCEPTION"))

    def send_message(self, message: IPCMessage) -> None:
        """Dispatch an IPC message from Python to the frontend."""
        json_str = message.to_json()
        self.messageReceived.emit(json_str)

    def emit_event(self, topic: str, payload: Dict[str, Any]) -> None:
        """Convenience method to dispatch a broadcast event to the frontend."""
        msg = IPCMessage(topic=topic, type="event", payload=payload, source="backend")
        self.send_message(msg)
