"""Local Ollama Model Provider with streaming and tool-calling support."""

import json
from typing import AsyncIterator, List, Optional
import httpx
from shamu.types import ChatMessage, ToolDefinition, ChatChunk, ChatResponse, ToolCall
from shamu.protocols import (
    ModelProvider,
    ProviderUnavailableError,
    ContextWindowExceededError,
    ShamuError,
)


class OllamaProvider(ModelProvider):
    """Integrates with local Ollama instance via OpenAI-compatible endpoints."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "qwen2.5:7b-instruct-q4_K_M",
        timeout: float = 30.0,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[ChatChunk]:
        """Streams response tokens and tool call deltas from Ollama."""
        url = f"{self.base_url}/v1/chat/completions"
        payload = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "stream": True,
            "options": {"keep_alive": "5m"},
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = [t.to_openai_dict() for t in tools]

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream("POST", url, json=payload) as response:
                    if response.status_code != 200:
                        error_text = await response.aread()
                        decoded_error = error_text.decode("utf-8", errors="replace")
                        if "out of memory" in decoded_error.lower() or "cuda" in decoded_error.lower():
                            raise ContextWindowExceededError(f"Ollama GPU Out of Memory: {decoded_error}")
                        raise ShamuError(f"Ollama returned HTTP {response.status_code}: {decoded_error}")

                    # Buffer for assembling fragmented tool call JSON
                    tool_call_builder = {"id": "", "name": "", "arguments": ""}

                    async for line in response.aiter_lines():
                        line = line.strip()
                        if not line or not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str == "[DONE]":
                            yield ChatChunk(finish_reason="stop")
                            break

                        try:
                            chunk_json = json.loads(data_str)
                            choice = chunk_json.get("choices", [{}])[0]
                            delta = choice.get("delta", {})
                            finish_reason = choice.get("finish_reason")

                            text_delta = delta.get("content") or ""
                            tc_delta = None

                            if "tool_calls" in delta and delta["tool_calls"]:
                                raw_tc = delta["tool_calls"][0]
                                if "id" in raw_tc and raw_tc["id"]:
                                    tool_call_builder["id"] = raw_tc["id"]
                                if "function" in raw_tc:
                                    fn = raw_tc["function"]
                                    if "name" in fn and fn["name"]:
                                        tool_call_builder["name"] = fn["name"]
                                    if "arguments" in fn and fn["arguments"]:
                                        tool_call_builder["arguments"] += fn["arguments"]

                                tc_delta = ToolCall(
                                    id=tool_call_builder["id"],
                                    name=tool_call_builder["name"],
                                    arguments=tool_call_builder["arguments"],
                                )

                            yield ChatChunk(
                                text_delta=text_delta,
                                tool_call_delta=tc_delta,
                                finish_reason=finish_reason,
                            )
                        except json.JSONDecodeError:
                            continue

        except httpx.ConnectError as e:
            raise ProviderUnavailableError(
                f"Ollama server unreachable at {self.base_url}. Ensure 'ollama serve' is active.",
                provider="ollama",
            ) from e
        except httpx.TimeoutException as e:
            raise ProviderUnavailableError(
                f"Ollama request timed out after {self.timeout}s.",
                provider="ollama",
            ) from e

    async def complete_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> ChatResponse:
        """Executes non-streaming completion."""
        url = f"{self.base_url}/v1/chat/completions"
        payload = {
            "model": self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "stream": False,
            "options": {"keep_alive": "5m"},
        }
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if tools:
            payload["tools"] = [t.to_openai_dict() for t in tools]

        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                res = await client.post(url, json=payload)
                if res.status_code != 200:
                    text = res.text
                    if "out of memory" in text.lower() or "cuda" in text.lower():
                        raise ContextWindowExceededError(f"Ollama GPU Out of Memory: {text}")
                    raise ShamuError(f"Ollama error {res.status_code}: {text}")

                data = res.json()
                choice = data.get("choices", [{}])[0]
                msg = choice.get("message", {})
                content = msg.get("content")
                finish_reason = choice.get("finish_reason")

                tool_calls = None
                if "tool_calls" in msg and msg["tool_calls"]:
                    tool_calls = [
                        ToolCall(
                            id=tc.get("id", ""),
                            name=tc.get("function", {}).get("name", ""),
                            arguments=tc.get("function", {}).get("arguments", "{}"),
                        )
                        for tc in msg["tool_calls"]
                    ]

                return ChatResponse(
                    content=content,
                    tool_calls=tool_calls,
                    finish_reason=finish_reason,
                    usage=data.get("usage"),
                )
        except httpx.ConnectError as e:
            raise ProviderUnavailableError(
                f"Ollama server unreachable at {self.base_url}",
                provider="ollama",
            ) from e
        except httpx.TimeoutException as e:
            raise ProviderUnavailableError(
                f"Ollama request timed out after {self.timeout}s",
                provider="ollama",
            ) from e

