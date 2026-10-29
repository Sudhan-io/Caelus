"""Abstract interfaces and exception hierarchy for SHAMU."""

from typing import Protocol, AsyncIterator, List, Optional, runtime_checkable
from shamu.types import ChatMessage, ToolDefinition, ChatChunk, ChatResponse


# =====================================================================
# Exception Hierarchy
# =====================================================================

class ShamuError(Exception):
    """Base exception for all SHAMU errors."""
    pass


class ProviderUnavailableError(ShamuError):
    """Raised when an LLM provider (Ollama, OpenRouter) is unreachable or down."""
    def __init__(self, message: str, provider: str = "unknown"):
        super().__init__(message)
        self.provider = provider


class ProviderAuthError(ShamuError):
    """Raised when authentication credentials for a provider are missing or invalid."""
    def __init__(self, message: str, provider: str = "unknown"):
        super().__init__(message)
        self.provider = provider


class ContextWindowExceededError(ShamuError):
    """Raised when input tokens exceed model context window or trigger GPU OOM."""
    pass


class ToolExecutionError(ShamuError):
    """Raised when an automated tool fails during execution."""
    def __init__(self, tool_name: str, message: str):
        super().__init__(f"Tool '{tool_name}' failed: {message}")
        self.tool_name = tool_name


class PermissionDeniedError(ShamuError):
    """Raised when a tool action is rejected by the user or security policy."""
    pass


# =====================================================================
# Abstract Subsystem Protocols
# =====================================================================

@runtime_checkable
class ModelProvider(Protocol):
    """Abstract interface for LLM backends (Ollama, OpenRouter, etc.)."""

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[ChatChunk]:
        """Streams response tokens and tool call deltas asynchronously."""
        ...

    async def complete_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> ChatResponse:
        """Executes a single turn and returns the aggregated response."""
        ...
