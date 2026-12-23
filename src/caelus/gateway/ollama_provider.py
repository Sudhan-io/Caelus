"""Local Ollama Model Provider with streaming and tool-calling support."""

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Union
from urllib.parse import urlparse
import httpx
from caelus.config import InferenceConfig
from caelus.types import ChatMessage, ToolDefinition, ChatChunk, ChatResponse, ToolCall
from caelus.protocols import (
    ModelProvider,
    ProviderUnavailableError,
    ContextWindowExceededError,
    CaelusError,
)

logger = logging.getLogger(__name__)


_EMBEDDING_MARKERS = (
    "embed",
    "nomic-embed",
    "mxbai-embed",
    "bge-",
    "/bge",
    "snowflake-arctic-embed",
    "all-minilm",
)


def _normalize_keep_alive(val: Optional[Union[str, int]]) -> Union[str, int]:
    """Normalizes keep_alive config ('15m', 'never', 'never unload', '-1') for Ollama."""
    if val is None:
        return "15m"
    raw = str(val).strip()
    if not raw:
        return "15m"
    if raw.lower() in ("-1", "never", "never_unload", "never unload", "always"):
        return -1
    return raw


def is_embedding_model(name: str) -> bool:
    """Returns True if an Ollama model name appears to be an embedding-only model."""
    lower = (name or "").strip().lower()
    return any(marker in lower for marker in _EMBEDDING_MARKERS)


def _is_loopback_url(base_url: str) -> bool:
    """Returns True if the target URL points to localhost / loopback."""
    try:
        host = (urlparse(base_url).hostname or "").strip().lower()
        return host in ("127.0.0.1", "localhost", "::1")
    except Exception:
        return False


def _find_ollama_executable() -> Optional[str]:
    """Discovers the Ollama binary across standard Windows install paths and PATH."""
    candidates = [
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe"),
        os.path.expandvars(r"%ProgramFiles%\Ollama\ollama.exe"),
        r"D:\Ollama\ollama.exe",
        shutil.which("ollama"),
    ]
    return next((c for c in candidates if c and os.path.exists(c)), None)


def ensure_ollama_running(base_url: str = "http://localhost:11434") -> bool:
    """Checks if Ollama is running; if not, attempts to spawn local ollama serve."""
    try:
        with httpx.Client(timeout=1.5, trust_env=False) as client:
            resp = client.get(f"{base_url.rstrip('/')}/api/tags")
            if resp.status_code == 200:
                return True
    except Exception:
        pass

    if not _is_loopback_url(base_url):
        return False

    exe = _find_ollama_executable()
    if exe:
        try:
            subprocess.Popen(
                [exe, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for _ in range(8):
                time.sleep(0.5)
                try:
                    with httpx.Client(timeout=1.0, trust_env=False) as client:
                        if client.get(f"{base_url.rstrip('/')}/api/tags").status_code == 200:
                            return True
                except Exception:
                    pass
        except Exception:
            pass
    return False


async def aensure_ollama_running(base_url: str = "http://localhost:11434") -> bool:
    """Non-blocking async check/auto-start for local Ollama so event loops never stall."""
    tags_url = f"{base_url.rstrip('/')}/api/tags"
    try:
        async with httpx.AsyncClient(timeout=1.5, trust_env=False) as client:
            resp = await client.get(tags_url)
            if resp.status_code == 200:
                return True
    except Exception:
        pass

    if not _is_loopback_url(base_url):
        return False

    exe = _find_ollama_executable()
    if exe:
        try:
            await asyncio.to_thread(
                subprocess.Popen,
                [exe, "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            for _ in range(8):
                await asyncio.sleep(0.5)
                try:
                    async with httpx.AsyncClient(timeout=1.0, trust_env=False) as client:
                        if (await client.get(tags_url)).status_code == 200:
                            return True
                except Exception:
                    pass
        except Exception:
            pass
    return False


def get_installed_ollama_models(
    base_url: str = "http://localhost:11434",
    timeout: float = 3.0,
    include_embeddings: bool = False,
) -> List[str]:
    """Queries local Ollama /api/tags to list available installed models."""
    ensure_ollama_running(base_url)
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            resp = client.get(f"{base_url.rstrip('/')}/api/tags")
            if resp.status_code == 200:
                data = resp.json()
                models = data.get("models", [])
                names = [m.get("name") for m in models if m.get("name")]
                if include_embeddings:
                    return names
                return [n for n in names if not is_embedding_model(n)]
    except Exception:
        pass
    return []


def check_ollama_vision_capability(
    base_url: str = "http://localhost:11434",
    model: str = "",
    timeout: float = 2.0,
) -> bool:
    """Queries Ollama /api/show to verify whether the given model supports vision inputs."""
    if not model:
        return False
    try:
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            resp = client.post(
                f"{base_url.rstrip('/')}/api/show",
                json={"name": model},
            )
            if resp.status_code != 200:
                return False
            raw = resp.json()
            data = raw if isinstance(raw, dict) else {}
            caps = data.get("capabilities") or []
            if isinstance(caps, list) and any(str(c).lower() == "vision" for c in caps):
                return True
            if data.get("projector_info"):
                return True
            model_info = data.get("model_info") or {}
            if isinstance(model_info, dict) and any("vision" in str(k).lower() for k in model_info.keys()):
                return True
    except Exception:
        pass
    return False


class OllamaProvider(ModelProvider):
    """Integrates with local Ollama instance via OpenAI-compatible endpoints."""

    def __init__(
        self,
        base_url: str = "http://localhost:11434",
        model: str = "llama3.2:3b",
        timeout: float = 120.0,
        inference_config: Optional[InferenceConfig] = None,
        client: Optional[httpx.AsyncClient] = None,
        auto_start: bool = False,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.inference_config = inference_config or InferenceConfig()
        self._client = client
        self.auto_start = auto_start
        self._last_running_check_at: float = 0.0
        self._running_check_ttl_sec: float = 30.0
        self.last_auto_start_ms: float = 0.0

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or getattr(self._client, "is_closed", False):
            self._client = httpx.AsyncClient(timeout=self.timeout, trust_env=False)
        return self._client

    async def aclose(self) -> None:
        """Closes the persistent HTTP client connection pool."""
        if self._client is not None:
            if hasattr(self._client, "aclose"):
                await self._client.aclose()
            self._client = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.aclose()

    def _build_options(
        self,
        temperature: float,
        include_advanced: bool = True,
        num_ctx_override: Optional[int] = None,
    ) -> dict:
        effective_ctx = (
            min(self.inference_config.num_ctx, int(num_ctx_override))
            if num_ctx_override is not None and num_ctx_override > 0
            else self.inference_config.num_ctx
        )
        # Note: flash_attention, cache_type_k, cache_type_v are Ollama server env vars
        # (OLLAMA_FLASH_ATTENTION / OLLAMA_KV_CACHE_TYPE), not per-request /api/chat options.
        # keep_alive is sent top-level only (normalized) rather than inside options.
        _ = include_advanced
        opts: dict = {
            "num_ctx": effective_ctx,
            "temperature": temperature,
        }
        return opts

    @staticmethod
    def _format_messages_for_ollama_chat(messages: List[ChatMessage]) -> List[dict]:
        out: List[dict] = []
        for m in messages:
            d = m.to_dict()
            # Convert multimodal content blocks into Ollama /api/chat {content, images}
            content = d.get("content")
            if isinstance(content, list):
                text_parts: List[str] = []
                images: List[str] = []
                for blk in content:
                    if not isinstance(blk, dict):
                        continue
                    btype = blk.get("type")
                    if btype == "text":
                        text_parts.append(str(blk.get("text") or ""))
                    elif btype in ("image_url", "image"):
                        img_val = blk.get("image_url") if isinstance(blk.get("image_url"), dict) else blk
                        url_str = str(img_val.get("url") or blk.get("data") or "")
                        if "base64," in url_str:
                            images.append(url_str.split("base64,", 1)[1])
                        elif url_str:
                            images.append(url_str)
                d["content"] = "\n".join(text_parts)
                if images:
                    d["images"] = images
            elif content is None:
                d["content"] = ""
            # Ollama /api/chat expects assistant tool_calls[*].function.arguments to be a dict
            if isinstance(d.get("tool_calls"), list):
                fixed_tcs = []
                for tc in d["tool_calls"]:
                    tc_copy = dict(tc)
                    fn = dict(tc_copy.get("function") or {})
                    raw_args = fn.get("arguments")
                    if isinstance(raw_args, str):
                        try:
                            fn["arguments"] = json.loads(raw_args) if raw_args.strip() else {}
                        except Exception:
                            fn["arguments"] = {}
                    tc_copy["function"] = fn
                    fixed_tcs.append(tc_copy)
                d["tool_calls"] = fixed_tcs
            out.append(d)
        return out

    def _build_payload(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]],
        temperature: float,
        max_tokens: Optional[int],
        stream: bool,
        model_override: Optional[str] = None,
        num_ctx_override: Optional[int] = None,
    ) -> dict:
        target_model = model_override or self.model
        payload: dict = {
            "model": target_model,
            "messages": self._format_messages_for_ollama_chat(messages),
            "stream": stream,
            "keep_alive": _normalize_keep_alive(getattr(self.inference_config, "keep_alive", "15m")),
            "options": self._build_options(temperature, num_ctx_override=num_ctx_override),
        }
        lower_m = (target_model or "").lower()
        if any(tag in lower_m for tag in ("qwen3", "deepseek-r1", "gpt-oss", "qwq")):
            payload["think"] = False
        if max_tokens:
            payload["options"]["num_predict"] = int(max_tokens)
        if tools:
            payload["tools"] = [t.to_openai_dict() for t in tools]
        return payload

    async def _maybe_auto_start(self) -> None:
        t0 = time.perf_counter()
        if self.auto_start and _is_loopback_url(self.base_url):
            now = time.monotonic()
            if (now - self._last_running_check_at) >= self._running_check_ttl_sec:
                ok = await aensure_ollama_running(self.base_url)
                if ok:
                    self._last_running_check_at = time.monotonic()
        self.last_auto_start_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    async def warmup_model(self, model_name: Optional[str] = None) -> bool:
        """Pre-loads the configured model into VRAM using the same /api/chat options as live turns."""
        target = (model_name or self.model or "").strip()
        if not target:
            return False
        await self._maybe_auto_start()
        client = self._get_client()
        try:
            ka = _normalize_keep_alive(getattr(self.inference_config, "keep_alive", "15m"))
            payload: dict = {
                "model": target,
                "messages": [],
                "stream": False,
                "keep_alive": ka,
                "options": self._build_options(0.7),
            }
            lower_m = target.lower()
            if any(tag in lower_m for tag in ("qwen3", "deepseek-r1", "gpt-oss", "qwq")):
                payload["think"] = False
            resp = await client.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=30.0,
            )
            return resp.status_code == 200
        except Exception:
            return False

    async def unload_model(self, model_name: Optional[str] = None) -> bool:
        """Explicitly unloads a resident Ollama model from VRAM (keep_alive=0)."""
        target = (model_name or self.model or "").strip()
        if not target:
            return False
        client = self._get_client()
        try:
            resp = await client.post(
                f"{self.base_url}/api/generate",
                json={"model": target, "keep_alive": 0},
                timeout=5.0,
            )
            return resp.status_code == 200
        except Exception:
            return False

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        model_override: Optional[str] = None,
        timeout_override: Optional[float] = None,
        num_ctx_override: Optional[int] = None,
    ) -> AsyncIterator[ChatChunk]:
        """Streams response tokens and tool call deltas from Ollama."""
        await self._maybe_auto_start()
        active_model = model_override or self.model
        url = f"{self.base_url}/api/chat"
        payload = self._build_payload(
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
            model_override=active_model,
            num_ctx_override=num_ctx_override,
        )

        client = self._get_client()
        stream_kwargs: dict = {"json": payload}
        if timeout_override is not None:
            stream_kwargs["timeout"] = timeout_override

        try:
            for attempt in range(2):
                retry_without_tools = False
                retry_with_installed = False
                async with client.stream("POST", url, **stream_kwargs) as response:
                    if response.status_code != 200:
                        error_text = await response.aread()
                        decoded_error = error_text.decode("utf-8", errors="replace")
                        if (
                            attempt == 0
                            and response.status_code == 400
                            and "tools" in payload
                            and "does not support tools" in decoded_error.lower()
                        ):
                            retry_without_tools = True
                        else:
                            if (
                                "out of memory" in decoded_error.lower()
                                or "cuda" in decoded_error.lower()
                                or (
                                    response.status_code == 400
                                    and any(
                                        k in decoded_error.lower()
                                        for k in ("exceeds", "too long", "context length", "num_ctx", "available context")
                                    )
                                )
                            ):
                                raise ContextWindowExceededError(f"Ollama context/memory limit: {decoded_error}")
                            if response.status_code == 404:
                                installed = await asyncio.to_thread(get_installed_ollama_models, self.base_url)
                                if attempt == 0 and installed and installed[0] != active_model:
                                    logger.warning(
                                        "Ollama model '%s' not found (HTTP 404); auto-falling back to installed model '%s'.",
                                        active_model,
                                        installed[0],
                                    )
                                    active_model = installed[0]
                                    self.model = active_model
                                    retry_with_installed = True
                                else:
                                    hint = f" Locally installed models: {', '.join(installed)}." if installed else ""
                                    raise CaelusError(
                                        f"Ollama model '{active_model}' not found (HTTP 404).{hint} "
                                        f"Please specify an installed model using --model or configure 'local_model' in ~/.caelus/config.json."
                                    )
                            elif response.status_code >= 500:
                                raise ProviderUnavailableError(
                                    f"Ollama server error (HTTP {response.status_code}): {decoded_error}",
                                    provider="ollama",
                                )
                            else:
                                raise CaelusError(f"Ollama returned HTTP {response.status_code}: {decoded_error}")

                    if not retry_without_tools and not retry_with_installed:
                        # Buffer for assembling fragmented tool call JSON per call index
                        tool_call_builders: Dict[int, Dict[str, str]] = {}
                        t_req_start = time.perf_counter()
                        ttft_sec: Optional[float] = None
                        reasoning_produced = False
                        last_usage_stats: Optional[Dict[str, Any]] = None

                        async for line in response.aiter_lines():
                            line = line.strip()
                            if not line:
                                continue
                            if line.startswith("data: "):
                                data_str = line[6:]
                                if data_str == "[DONE]":
                                    yield ChatChunk(finish_reason="stop")
                                    break
                            else:
                                data_str = line

                            try:
                                chunk_json = json.loads(data_str)
                                if "error" in chunk_json:
                                    err = chunk_json["error"]
                                    is_429 = False
                                    if isinstance(err, dict):
                                        code = err.get("code") or err.get("status")
                                        if code == 429 or str(code) == "429":
                                            is_429 = True
                                        elif "429" in str(err.get("message", "")) or "rate limit" in str(err.get("message", "")).lower():
                                            is_429 = True
                                    elif isinstance(err, str):
                                        if "429" in err or "rate limit" in err.lower():
                                            is_429 = True
                                    elif err == 429:
                                        is_429 = True

                                    if is_429:
                                        raise ProviderUnavailableError(f"Ollama rate limit mid-stream: {err}", provider="ollama")
                                    raise CaelusError(f"Ollama mid-stream error: {err}")

                                chunk_model = chunk_json.get("model") if isinstance(chunk_json.get("model"), str) else None

                                # Native Ollama /api/chat NDJSON shape
                                if "message" in chunk_json and "choices" not in chunk_json:
                                    msg = chunk_json.get("message") or {}
                                    text_delta = msg.get("content") or ""
                                    thinking_delta = msg.get("thinking") or ""
                                    if thinking_delta or "<think>" in text_delta:
                                        reasoning_produced = True
                                    raw_tcs = msg.get("tool_calls") or []
                                    if ttft_sec is None and (text_delta or thinking_delta or raw_tcs):
                                        ttft_sec = round(time.perf_counter() - t_req_start, 3)

                                    done_flag = bool(chunk_json.get("done", False))
                                    finish_reason = (chunk_json.get("done_reason") or "stop") if done_flag else None
                                    native_usage = None
                                    if done_flag:
                                        p_ev = int(chunk_json.get("prompt_eval_count") or 0)
                                        c_ev = int(chunk_json.get("eval_count") or 0)
                                        c_cached = int(chunk_json.get("prompt_eval_cached_count") or 0)
                                        native_usage = {
                                            "prompt_tokens": p_ev,
                                            "completion_tokens": c_ev,
                                            "total_tokens": p_ev + c_ev,
                                            "cached_tokens": c_cached,
                                        }
                                        last_usage_stats = native_usage

                                    if raw_tcs:
                                        for idx_tc, raw_tc in enumerate(raw_tcs):
                                            fn = raw_tc.get("function") or {}
                                            idx = int(fn.get("index", idx_tc))
                                            raw_args = fn.get("arguments")
                                            args_str = json.dumps(raw_args) if isinstance(raw_args, dict) else str(raw_args or "{}")
                                            tc_id = str(raw_tc.get("id") or f"call_{idx}_{idx_tc}")
                                            tc_delta = ToolCall(
                                                id=tc_id,
                                                name=str(fn.get("name") or ""),
                                                arguments=args_str,
                                            )
                                            yield ChatChunk(
                                                text_delta=text_delta,
                                                tool_call_delta=tc_delta,
                                                finish_reason=finish_reason if idx_tc == len(raw_tcs) - 1 else None,
                                                usage=native_usage if idx_tc == len(raw_tcs) - 1 else None,
                                                model=chunk_model,
                                            )
                                            text_delta = ""
                                    else:
                                        yield ChatChunk(
                                            text_delta=text_delta,
                                            tool_call_delta=None,
                                            finish_reason=finish_reason,
                                            usage=native_usage,
                                            model=chunk_model,
                                        )
                                    if done_flag:
                                        break
                                    continue

                                chunk_usage = chunk_json.get("usage") if isinstance(chunk_json.get("usage"), dict) else None
                                choices = chunk_json.get("choices") or []
                                if not choices:
                                    if chunk_usage is not None:
                                        last_usage_stats = chunk_usage
                                        yield ChatChunk(usage=chunk_usage, model=chunk_model)
                                    continue
                                choice = choices[0]
                                delta = choice.get("delta", {}) if isinstance(choice, dict) else {}
                                finish_reason = choice.get("finish_reason") if isinstance(choice, dict) else None

                                text_delta = delta.get("content") or ""
                                reasoning_delta = delta.get("reasoning") or delta.get("reasoning_content") or ""
                                if reasoning_delta or "<think>" in text_delta:
                                    reasoning_produced = True
                                if ttft_sec is None and (text_delta or reasoning_delta or delta.get("tool_calls")):
                                    ttft_sec = round(time.perf_counter() - t_req_start, 3)
                                if chunk_usage is not None:
                                    last_usage_stats = chunk_usage
                                    details = chunk_usage.get("completion_tokens_details") or {}
                                    if isinstance(details, dict) and int(details.get("reasoning_tokens") or 0) > 0:
                                        reasoning_produced = True
                                raw_tcs = delta.get("tool_calls") or []

                                if raw_tcs:
                                    for idx_tc, raw_tc in enumerate(raw_tcs):
                                        idx = raw_tc.get("index", 0)
                                        if idx not in tool_call_builders:
                                            tool_call_builders[idx] = {
                                                "id": raw_tc.get("id") or "",
                                                "name": "",
                                                "arguments": "",
                                            }
                                        else:
                                            if raw_tc.get("id"):
                                                tool_call_builders[idx]["id"] = raw_tc["id"]

                                        fn = raw_tc.get("function") or {}
                                        if fn.get("name"):
                                            tool_call_builders[idx]["name"] = fn["name"]
                                        if fn.get("arguments"):
                                            tool_call_builders[idx]["arguments"] += fn["arguments"]

                                        tc_delta = ToolCall(
                                            id=tool_call_builders[idx]["id"],
                                            name=tool_call_builders[idx]["name"],
                                            arguments=tool_call_builders[idx]["arguments"],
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

                if not retry_without_tools and not retry_with_installed:
                    total_stream_sec = round(time.perf_counter() - t_req_start, 3)
                    prompt_toks = (
                        last_usage_stats.get("prompt_tokens")
                        if isinstance(last_usage_stats, dict)
                        else None
                    )
                    comp_toks = (
                        last_usage_stats.get("completion_tokens")
                        if isinstance(last_usage_stats, dict)
                        else None
                    )
                    self.last_stream_telemetry = {
                        "model": active_model,
                        "reasoning_effort": payload.get("reasoning_effort"),
                        "prompt_tokens": prompt_toks,
                        "completion_tokens": comp_toks,
                        "ttft_sec": ttft_sec,
                        "total_time_sec": total_stream_sec,
                        "reasoning_tokens_produced": reasoning_produced,
                    }
                    logger.info(
                        "Ollama stream telemetry model=%s reasoning_effort=%s prompt_tokens=%s completion_tokens=%s ttft=%.3fs total=%.3fs reasoning_produced=%s",
                        active_model,
                        payload.get("reasoning_effort"),
                        prompt_toks,
                        comp_toks,
                        ttft_sec if ttft_sec is not None else -1.0,
                        total_stream_sec,
                        reasoning_produced,
                    )
                    break
                if retry_with_installed:
                    payload = self._build_payload(
                        messages=messages,
                        tools=tools,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        stream=True,
                        model_override=active_model,
                        num_ctx_override=num_ctx_override,
                    )
                else:
                    payload = {k: v for k, v in payload.items() if k != "tools"}
                stream_kwargs["json"] = payload

        except (httpx.ConnectError, httpx.TransportError, httpx.ProtocolError, httpx.HTTPError) as e:
            if isinstance(e, httpx.ConnectError):
                self._last_running_check_at = 0.0
                raise ProviderUnavailableError(
                    f"Ollama server unreachable at {self.base_url}. Ensure 'ollama serve' is active.",
                    provider="ollama",
                ) from e
            if isinstance(e, httpx.TimeoutException):
                raise ProviderUnavailableError(
                    f"Ollama request timed out after {timeout_override or self.timeout}s.",
                    provider="ollama",
                ) from e
            raise ProviderUnavailableError(
                f"Ollama streaming HTTP error: {e}",
                provider="ollama",
            ) from e

    async def complete_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        model_override: Optional[str] = None,
        timeout_override: Optional[float] = None,
        num_ctx_override: Optional[int] = None,
    ) -> ChatResponse:
        """Executes non-streaming completion."""
        await self._maybe_auto_start()
        active_model = model_override or self.model
        url = f"{self.base_url}/api/chat"
        payload = self._build_payload(
            messages=messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=False,
            model_override=active_model,
            num_ctx_override=num_ctx_override,
        )

        client = self._get_client()
        post_kwargs: dict = {"json": payload}
        if timeout_override is not None:
            post_kwargs["timeout"] = timeout_override

        try:
            res = await client.post(url, **post_kwargs)
            if (
                res.status_code == 400
                and "tools" in payload
                and "does not support tools" in res.text.lower()
            ):
                payload = {k: v for k, v in payload.items() if k != "tools"}
                post_kwargs["json"] = payload
                res = await client.post(url, **post_kwargs)

            if res.status_code != 200:
                text = res.text
                if "out of memory" in text.lower() or "cuda" in text.lower():
                    raise ContextWindowExceededError(f"Ollama GPU Out of Memory: {text}")
                if res.status_code >= 500:
                    raise ProviderUnavailableError(f"Ollama server error (HTTP {res.status_code}): {text}", provider="ollama")
                raise CaelusError(f"Ollama error {res.status_code}: {text}")

            data = res.json()
            if "message" in data and "choices" not in data:
                msg = data.get("message") or {}
                content = msg.get("content")
                finish_reason = data.get("done_reason") or "stop"
                p_ev = int(data.get("prompt_eval_count") or 0)
                c_ev = int(data.get("eval_count") or 0)
                usage = {"prompt_tokens": p_ev, "completion_tokens": c_ev, "total_tokens": p_ev + c_ev}
                tool_calls = None
                if msg.get("tool_calls"):
                    tool_calls = [
                        ToolCall(
                            id=str(tc.get("id") or f"call_{i}"),
                            name=str((tc.get("function") or {}).get("name") or ""),
                            arguments=(
                                json.dumps((tc.get("function") or {}).get("arguments"))
                                if isinstance((tc.get("function") or {}).get("arguments"), dict)
                                else str((tc.get("function") or {}).get("arguments") or "{}")
                            ),
                        )
                        for i, tc in enumerate(msg["tool_calls"])
                    ]
                return ChatResponse(content=content, tool_calls=tool_calls, finish_reason=finish_reason, usage=usage)

            choice = (data.get("choices") or [{}])[0]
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

