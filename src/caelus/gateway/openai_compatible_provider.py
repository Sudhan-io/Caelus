"""Shared OpenAI-compatible cloud LLM client supporting OpenRouter, Gemini, NVIDIA NIM, and FreeLLMAPI."""

from __future__ import annotations

import asyncio
import json
import logging
import random
from dataclasses import dataclass
from typing import Any, AsyncIterator, Dict, List, Optional
import httpx

from caelus.config import get_api_key
from caelus.protocols import (
    CaelusError,
    ModelProvider,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from caelus.security.log_scrubber import scrub_secrets_from_string
from caelus.types import ChatChunk, ChatMessage, ChatResponse, ToolCall, ToolDefinition

logger = logging.getLogger(__name__)

_GEMINI_UNSUPPORTED_SCHEMA_KEYS = frozenset({"additionalProperties", "default", "$schema"})
_INVALID_API_KEY_MARKERS = ("api_key_invalid", "api key not valid", "invalid api key")


def _sanitize_provider_error(
    detail: str,
    api_key: Optional[str] = None,
    max_chars: int = 300,
) -> str:
    """Scrubs known secrets and the configured api_key literal, collapses whitespace, and bounds length."""
    compact = " ".join(str(detail or "").split())
    if not compact:
        return ""
    stripped_key = (api_key or "").strip()
    if len(stripped_key) >= 6:
        compact = compact.replace(stripped_key, "[REDACTED_API_KEY]")
    scrubbed = scrub_secrets_from_string(compact)
    if max_chars > 0 and len(scrubbed) > max_chars:
        return scrubbed[: max_chars - 3] + "..." if max_chars > 3 else scrubbed[:max_chars]
    return scrubbed


def _extract_api_error_detail(body: str, limit: int = 240, api_key: Optional[str] = None) -> str:
    """Extracts a concise, secret-scrubbed error message from OpenAI or Gemini error bodies."""
    raw = (body or "").strip()
    if not raw:
        return ""
    detail = raw
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list) and parsed and isinstance(parsed[0], dict):
            parsed = parsed[0]
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or "").strip()
                status = str(err.get("status") or "").strip()
                if msg and status and status.lower() not in msg.lower():
                    detail = f"{msg} ({status})"
                else:
                    detail = msg or status or json.dumps(err)
            elif isinstance(err, str) and err.strip():
                detail = err.strip()
            elif isinstance(parsed.get("message"), str) and parsed["message"].strip():
                detail = parsed["message"].strip()
    except (json.JSONDecodeError, TypeError, ValueError):
        detail = raw
    return _sanitize_provider_error(detail, api_key=api_key, max_chars=limit)


def _sanitize_gemini_schema(obj: Any) -> Any:
    """Deep-copies a JSON Schema while stripping keywords rejected by Gemini OpenAI-compat tools."""
    if isinstance(obj, list):
        return [_sanitize_gemini_schema(item) for item in obj]
    if not isinstance(obj, dict):
        return obj
    cleaned: Dict[str, Any] = {}
    for k, v in obj.items():
        if k in _GEMINI_UNSUPPORTED_SCHEMA_KEYS:
            continue
        if k == "properties" and isinstance(v, dict):
            cleaned[k] = {pk: _sanitize_gemini_schema(pv) for pk, pv in v.items()}
        else:
            cleaned[k] = _sanitize_gemini_schema(v)
    if cleaned.get("type") == "object":
        if isinstance(cleaned.get("properties"), dict) and not cleaned["properties"]:
            cleaned.pop("properties", None)
        if cleaned.get("required") == []:
            cleaned.pop("required", None)
    return cleaned


@dataclass(frozen=True)
class CloudProviderSpec:
    """Preset metadata for supported cloud OpenAI-compatible inference endpoints."""

    provider_id: str
    display_name: str
    base_url: str
    default_model: str
    keyring_service: str
    allows_custom_base_url: bool = False


CLOUD_PROVIDER_SPECS: Dict[str, CloudProviderSpec] = {
    "openrouter": CloudProviderSpec(
        provider_id="openrouter",
        display_name="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        default_model="google/gemini-2.5-flash",
        keyring_service="openrouter",
    ),
    "gemini": CloudProviderSpec(
        provider_id="gemini",
        display_name="Google Gemini",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        default_model="gemini-2.5-flash",
        keyring_service="gemini",
    ),
    "nvidia": CloudProviderSpec(
        provider_id="nvidia",
        display_name="NVIDIA NIM",
        base_url="https://integrate.api.nvidia.com/v1",
        default_model="meta/llama-3.1-70b-instruct",
        keyring_service="nvidia",
    ),
    "freellmapi": CloudProviderSpec(
        provider_id="freellmapi",
        display_name="FreeLLMAPI",
        base_url="http://localhost:3001/v1",
        default_model="auto",
        keyring_service="freellmapi",
        allows_custom_base_url=True,
    ),
}


def get_cloud_provider_spec(provider_id: str) -> CloudProviderSpec:
    key = (provider_id or "openrouter").strip().lower()
    if key not in CLOUD_PROVIDER_SPECS:
        raise ValueError(f"Unsupported cloud provider '{provider_id}'. Valid options: {', '.join(CLOUD_PROVIDER_SPECS)}")
    return CLOUD_PROVIDER_SPECS[key]


class OpenAICompatibleProvider(ModelProvider):
    """Streaming and tool-calling client for OpenAI-compatible cloud/router APIs."""

    context_window: int = 128_000

    def __init__(
        self,
        provider_id: str = "openrouter",
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: float = 60.0,
        client: Optional[httpx.AsyncClient] = None,
        context_window: int = 128_000,
        extra_headers: Optional[Dict[str, str]] = None,
        max_retries: int = 2,
        base_backoff_sec: float = 0.25,
    ) -> None:
        spec = CLOUD_PROVIDER_SPECS.get(provider_id.lower())
        self.provider_id = provider_id.lower()
        self.display_name = spec.display_name if spec else provider_id.title()
        self.keyring_service = spec.keyring_service if spec else self.provider_id
        self.base_url = (base_url or (spec.base_url if spec else "https://openrouter.ai/api/v1")).rstrip("/")
        self.model = model or (spec.default_model if spec else "google/gemini-2.5-flash")
        self.api_key = api_key or get_api_key(self.keyring_service)
        self.timeout = timeout
        self._client = client
        self.context_window = context_window
        self.extra_headers = dict(extra_headers or {})
        self.max_retries = max(0, int(max_retries))
        self.base_backoff_sec = max(0.0, float(base_backoff_sec))

    @staticmethod
    def _compute_retry_delay(attempt: int, base_backoff: float, headers: Any = None) -> float:
        retry_after = None
        if headers is not None and hasattr(headers, "get"):
            raw = headers.get("retry-after") or headers.get("Retry-After")
            if raw is not None:
                try:
                    retry_after = min(10.0, max(0.0, float(raw)))
                except (TypeError, ValueError):
                    retry_after = None
        if retry_after is not None:
            return retry_after
        jitter = random.uniform(0.0, base_backoff * 0.25)
        return min(8.0, (base_backoff * (2 ** attempt)) + jitter)

    def reload_api_key(self) -> Optional[str]:
        """Refreshes api_key cleanly from environment / Windows Credential Locker."""
        self.api_key = get_api_key(self.keyring_service)
        return self.api_key

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or getattr(self._client, "is_closed", False):
            self._client = httpx.AsyncClient(timeout=self.timeout)
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            if hasattr(self._client, "aclose"):
                await self._client.aclose()
            self._client = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.aclose()

    def _get_headers(self) -> dict:
        if not self.api_key:
            raise ProviderAuthError(
                f"{self.display_name} API key not configured. Set via Onboarding, Models settings, or keyring '{self.keyring_service}'.",
                provider=self.provider_id,
            )
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self.provider_id == "openrouter":
            headers.setdefault("HTTP-Referer", "https://github.com/caelus-assistant/caelus")
            headers.setdefault("X-Title", "CAELUS AI Desktop Assistant")
        headers.update(self.extra_headers)
        return headers

    def _build_payload(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]],
        temperature: float,
        max_tokens: Optional[int],
        stream: bool,
        model_override: Optional[str] = None,
    ) -> dict:
        payload: dict = {
            "model": model_override or self.model,
            "messages": [m.to_dict() for m in messages],
            "temperature": temperature,
            "stream": stream,
        }
        if stream and self.provider_id != "nvidia":
            payload["stream_options"] = {"include_usage": True}
        if max_tokens:
            payload["max_tokens"] = max_tokens
        if tools:
            if self.provider_id == "gemini":
                sanitized_tools = []
                for t in tools:
                    td = t.to_openai_dict()
                    fn = td.get("function")
                    if isinstance(fn, dict) and "parameters" in fn:
                        fn = dict(fn)
                        fn["parameters"] = _sanitize_gemini_schema(fn["parameters"])
                        td = dict(td)
                        td["function"] = fn
                    sanitized_tools.append(td)
                payload["tools"] = sanitized_tools
            else:
                payload["tools"] = [t.to_openai_dict() for t in tools]
        return payload

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        model_override: Optional[str] = None,
    ) -> AsyncIterator[ChatChunk]:
        """Streams response tokens and tool call deltas."""
        headers = self._get_headers()
        url = f"{self.base_url}/chat/completions"
        payload = self._build_payload(
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
            model_override=model_override,
        )

        client = self._get_client()
        try:
            for attempt in range(self.max_retries + 1):
                should_retry = False
                retry_delay = 0.0
                async with client.stream("POST", url, headers=headers, json=payload) as response:
                    if response.status_code != 200:
                        error_text = await response.aread()
                        decoded = error_text.decode("utf-8", errors="replace")
                        detail = _extract_api_error_detail(decoded, api_key=self.api_key)
                        safe_body = _sanitize_provider_error(decoded, api_key=self.api_key)
                        if response.status_code in (401, 403):
                            msg = (
                                f"{self.display_name} authentication failed (HTTP {response.status_code}): {detail}"
                                if detail
                                else f"{self.display_name} authentication failed (HTTP {response.status_code}). Invalid API key."
                            )
                            logger.warning("%s", msg)
                            raise ProviderAuthError(
                                msg,
                                provider=self.provider_id,
                                status_code=response.status_code,
                            )
                        if response.status_code in (429, 502, 503, 504) and attempt < self.max_retries:
                            should_retry = True
                            retry_delay = self._compute_retry_delay(
                                attempt, self.base_backoff_sec, getattr(response, "headers", None)
                            )
                        elif response.status_code == 429:
                            msg = (
                                f"{self.display_name} rate limit reached (HTTP 429): {detail}"
                                if detail
                                else f"{self.display_name} rate limit reached (HTTP 429)."
                            )
                            logger.warning("%s", msg)
                            raise ProviderRateLimitError(
                                msg,
                                provider=self.provider_id,
                                status_code=429,
                            )
                        elif response.status_code in (502, 503, 504):
                            msg = f"{self.display_name} transient HTTP {response.status_code}: {safe_body}"
                            logger.warning("%s", msg)
                            raise ProviderUnavailableError(
                                msg,
                                provider=self.provider_id,
                                status_code=response.status_code,
                            )
                        elif 400 <= response.status_code < 500:
                            msg = f"{self.display_name} returned HTTP {response.status_code}: {safe_body}"
                            logger.warning("%s", msg)
                            raise ProviderBadRequestError(
                                msg,
                                provider=self.provider_id,
                                status_code=response.status_code,
                            )
                        else:
                            msg = f"{self.display_name} returned HTTP {response.status_code}: {safe_body}"
                            logger.warning("%s", msg)
                            raise ProviderUnavailableError(
                                msg,
                                provider=self.provider_id,
                                status_code=response.status_code,
                            )
                    if not should_retry:
                        tool_call_builders: Dict[int, Dict[str, str]] = {}
                        async for line in response.aiter_lines():
                            line = line.strip()
                            if not line or not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if data_str == "[DONE]":
                                yield ChatChunk(finish_reason="stop")
                                break
                            try:
                                chunk_json = json.loads(data_str)
                                if not isinstance(chunk_json, dict):
                                    logger.debug(
                                        "Skipping non-dict SSE JSON payload from %s (%s)",
                                        self.provider_id,
                                        type(chunk_json).__name__,
                                    )
                                    continue
                                if "error" in chunk_json:
                                    err = chunk_json["error"]
                                    is_429 = False
                                    if isinstance(err, dict):
                                        code = err.get("code") or err.get("status")
                                        msg = str(err.get("message", ""))
                                        is_429 = code == 429 or str(code) == "429" or "429" in msg or "rate limit" in msg.lower()
                                    elif isinstance(err, str):
                                        is_429 = "429" in err or "rate limit" in err.lower()
                                    elif err == 429:
                                        is_429 = True
                                    safe_err = _sanitize_provider_error(
                                        json.dumps(err, default=str) if isinstance(err, (dict, list)) else str(err),
                                        api_key=self.api_key,
                                    )
                                    if is_429:
                                        msg_out = f"{self.display_name} rate limit reached mid-stream (HTTP 429): {safe_err}"
                                        logger.warning("%s", msg_out)
                                        raise ProviderRateLimitError(
                                            msg_out,
                                            provider=self.provider_id,
                                        )
                                    msg_out = f"{self.display_name} mid-stream error: {safe_err}"
                                    logger.warning("%s", msg_out)
                                    raise ProviderBadRequestError(
                                        msg_out,
                                        provider=self.provider_id,
                                    )

                                chunk_usage = chunk_json.get("usage") if isinstance(chunk_json.get("usage"), dict) else None
                                chunk_model = chunk_json.get("model") if isinstance(chunk_json.get("model"), str) else None
                                choices = chunk_json.get("choices") or []
                                if not choices:
                                    if chunk_usage is not None:
                                        yield ChatChunk(usage=chunk_usage, model=chunk_model)
                                    continue
                                choice = choices[0]
                                delta = choice.get("delta", {}) if isinstance(choice, dict) else {}
                                finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None

                                text_delta = delta.get("content") or ""
                                raw_tcs = delta.get("tool_calls") or []
                                if raw_tcs:
                                    for idx_tc, raw_tc in enumerate(raw_tcs):
                                        idx = raw_tc.get("index", 0)
                                        if idx not in tool_call_builders:
                                            tool_call_builders[idx] = {
                                                "id": raw_tc.get("id") or "",
                                                "name": "",
                                                "arguments": "",
                                                "extra_fields": {},
                                                "function_extra_fields": {},
                                            }
                                        elif raw_tc.get("id"):
                                            tool_call_builders[idx]["id"] = raw_tc["id"]
                                        for ek, ev in raw_tc.items():
                                            if ek not in ("index", "id", "type", "function") and ev is not None:
                                                tool_call_builders[idx]["extra_fields"][ek] = ev
                                        fn = raw_tc.get("function") or {}
                                        if fn.get("name"):
                                            tool_call_builders[idx]["name"] = fn["name"]
                                        if fn.get("arguments"):
                                            tool_call_builders[idx]["arguments"] += fn["arguments"]
                                        for fek, fev in fn.items():
                                            if fek not in ("name", "arguments") and fev is not None:
                                                tool_call_builders[idx]["function_extra_fields"][fek] = fev

                                        tc_delta = ToolCall(
                                            id=tool_call_builders[idx]["id"],
                                            name=tool_call_builders[idx]["name"],
                                            arguments=tool_call_builders[idx]["arguments"],
                                            extra_fields=dict(tool_call_builders[idx]["extra_fields"]) or None,
                                            function_extra_fields=dict(tool_call_builders[idx]["function_extra_fields"]) or None,
                                        )
                                        yield ChatChunk(
                                            text_delta=text_delta,
                                            tool_call_delta=tc_delta,
                                            finish_reason=finish_reason,
                                            usage=chunk_usage if idx_tc == len(raw_tcs) - 1 else None,
                                            model=chunk_model,
                                        )
                                        text_delta = ""
                                else:
                                    yield ChatChunk(
                                        text_delta=text_delta,
                                        tool_call_delta=None,
                                        finish_reason=finish_reason,
                                        usage=chunk_usage,
                                        model=chunk_model,
                                    )
                            except json.JSONDecodeError:
                                continue
                        break
                if should_retry and retry_delay > 0:
                    await asyncio.sleep(retry_delay)
        except (httpx.ConnectError, httpx.TransportError, httpx.ProtocolError, httpx.HTTPError) as e:
            if isinstance(e, httpx.ConnectError):
                raise ProviderUnavailableError(
                    f"{self.display_name} service unreachable (Network disconnected).",
                    provider=self.provider_id,
                ) from e
            if isinstance(e, httpx.TimeoutException):
                raise ProviderTimeoutError(
                    f"{self.display_name} request timed out after {self.timeout}s.",
                    provider=self.provider_id,
                ) from e
            safe_e = _sanitize_provider_error(str(e), api_key=self.api_key)
            logger.warning("%s streaming HTTP error: %s", self.display_name, safe_e)
            raise ProviderUnavailableError(
                f"{self.display_name} streaming HTTP error: {safe_e}",
                provider=self.provider_id,
            ) from None

    async def complete_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        model_override: Optional[str] = None,
    ) -> ChatResponse:
        """Executes non-streaming completion."""
        headers = self._get_headers()
        url = f"{self.base_url}/chat/completions"
        payload = self._build_payload(
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
            model_override=model_override,
        )

        client = self._get_client()
        try:
            res = None
            for attempt in range(self.max_retries + 1):
                res = await client.post(url, headers=headers, json=payload)
                if res.status_code == 200:
                    break
                detail = _extract_api_error_detail(res.text, api_key=self.api_key)
                safe_body = _sanitize_provider_error(res.text, api_key=self.api_key)
                if res.status_code in (401, 403):
                    msg = (
                        f"{self.display_name} authentication failed (HTTP {res.status_code}): {detail}"
                        if detail
                        else f"{self.display_name} authentication failed (HTTP {res.status_code})."
                    )
                    logger.warning("%s", msg)
                    raise ProviderAuthError(
                        msg,
                        provider=self.provider_id,
                        status_code=res.status_code,
                    )
                if res.status_code in (429, 502, 503, 504) and attempt < self.max_retries:
                    delay = self._compute_retry_delay(
                        attempt, self.base_backoff_sec, getattr(res, "headers", None)
                    )
                    if delay > 0:
                        await asyncio.sleep(delay)
                    continue
                if res.status_code == 429:
                    msg = (
                        f"{self.display_name} rate limit reached (HTTP 429): {detail}"
                        if detail
                        else f"{self.display_name} rate limit reached (HTTP 429)."
                    )
                    logger.warning("%s", msg)
                    raise ProviderRateLimitError(
                        msg,
                        provider=self.provider_id,
                        status_code=429,
                    )
                if res.status_code in (502, 503, 504):
                    msg = f"{self.display_name} transient HTTP {res.status_code}: {safe_body}"
                    logger.warning("%s", msg)
                    raise ProviderUnavailableError(
                        msg,
                        provider=self.provider_id,
                        status_code=res.status_code,
                    )
                if 400 <= res.status_code < 500:
                    msg = f"{self.display_name} error {res.status_code}: {safe_body}"
                    logger.warning("%s", msg)
                    raise ProviderBadRequestError(
                        msg,
                        provider=self.provider_id,
                        status_code=res.status_code,
                    )
                msg = f"{self.display_name} error {res.status_code}: {safe_body}"
                logger.warning("%s", msg)
                raise ProviderUnavailableError(
                    msg,
                    provider=self.provider_id,
                    status_code=res.status_code,
                )

            data = res.json()
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message", {})
            tool_calls = None
            if msg.get("tool_calls"):
                tool_calls = [
                    ToolCall(
                        id=tc.get("id", ""),
                        name=tc.get("function", {}).get("name", ""),
                        arguments=tc.get("function", {}).get("arguments", "{}"),
                        extra_fields={
                            k: v for k, v in tc.items() if k not in ("index", "id", "type", "function") and v is not None
                        } or None,
                        function_extra_fields={
                            k: v for k, v in (tc.get("function") or {}).items() if k not in ("name", "arguments") and v is not None
                        } or None,
                    )
                    for tc in msg["tool_calls"]
                ]
            return ChatResponse(
                content=msg.get("content"),
                tool_calls=tool_calls,
                finish_reason=choice.get("finish_reason"),
                usage=data.get("usage"),
            )
        except (httpx.ConnectError, httpx.TransportError, httpx.ProtocolError, httpx.HTTPError) as e:
            if isinstance(e, httpx.ConnectError):
                raise ProviderUnavailableError(f"{self.display_name} service unreachable.", provider=self.provider_id) from e
            if isinstance(e, httpx.TimeoutException):
                raise ProviderTimeoutError(f"{self.display_name} timed out after {self.timeout}s.", provider=self.provider_id) from e
            safe_e = _sanitize_provider_error(str(e), api_key=self.api_key)
            logger.warning("%s HTTP error: %s", self.display_name, safe_e)
            raise ProviderUnavailableError(f"{self.display_name} HTTP error: {safe_e}", provider=self.provider_id) from None

    async def test_connection(self) -> Dict[str, object]:
        """Tests live authentication & endpoint reachability via GET /models (or minimal completion fallback)."""
        headers = self._get_headers()
        models_url = f"{self.base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(models_url, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    models = [m.get("id") for m in (data.get("data") or []) if isinstance(m, dict) and m.get("id")]
                    return {
                        "status": "online",
                        "provider": self.provider_id,
                        "display_name": self.display_name,
                        "model_count": len(models),
                        "sample_models": models[:12],
                    }
                detail = _extract_api_error_detail(resp.text, api_key=self.api_key)
                if resp.status_code in (401, 403):
                    msg = (
                        f"Authentication failed (HTTP {resp.status_code}): {detail}"
                        if detail
                        else f"Authentication failed (HTTP {resp.status_code}). Check your API key."
                    )
                    return {
                        "status": "offline",
                        "provider": self.provider_id,
                        "display_name": self.display_name,
                        "message": msg,
                    }
                if resp.status_code == 400 and any(
                    marker in resp.text.lower() for marker in _INVALID_API_KEY_MARKERS
                ):
                    return {
                        "status": "offline",
                        "provider": self.provider_id,
                        "display_name": self.display_name,
                        "message": f"Invalid API key: {detail}",
                    }
                if resp.status_code == 429:
                    msg = (
                        f"Rate limited / quota exceeded (HTTP 429): {detail}"
                        if detail
                        else "Rate limited / quota exceeded (HTTP 429)."
                    )
                    return {
                        "status": "offline",
                        "provider": self.provider_id,
                        "display_name": self.display_name,
                        "message": msg,
                    }
                # Fallback lightweight probe if /models isn't supported (e.g. custom proxy)
                ping_res = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers=headers,
                    json={
                        "model": self.model,
                        "messages": [{"role": "user", "content": "ping"}],
                        "max_tokens": 1,
                        "stream": False,
                    },
                )
                if ping_res.status_code == 200:
                    return {
                        "status": "online",
                        "provider": self.provider_id,
                        "display_name": self.display_name,
                        "model_count": 1,
                        "sample_models": [self.model],
                    }
                ping_detail = _extract_api_error_detail(ping_res.text, api_key=self.api_key)
                return {
                    "status": "offline",
                    "provider": self.provider_id,
                    "display_name": self.display_name,
                    "message": f"HTTP {ping_res.status_code}: {ping_detail}" if ping_detail else f"HTTP {ping_res.status_code}",
                }
        except ProviderAuthError as auth_err:
            return {
                "status": "offline",
                "provider": self.provider_id,
                "display_name": self.display_name,
                "message": _sanitize_provider_error(str(auth_err), api_key=self.api_key),
            }
        except Exception as exc:
            safe_exc = _sanitize_provider_error(str(exc), api_key=self.api_key)
            logger.warning("%s connection test error: %s", self.display_name, safe_exc)
            return {
                "status": "offline",
                "provider": self.provider_id,
                "display_name": self.display_name,
                "message": safe_exc,
            }
