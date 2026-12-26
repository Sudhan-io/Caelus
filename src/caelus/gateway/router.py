"""Unified Model Gateway and dynamic failover router."""

import asyncio
import inspect
import logging
import time
from enum import Enum
from typing import AsyncIterator, Callable, Dict, List, Optional, Any
from caelus.types import ChatMessage, Role, ToolDefinition, ChatChunk, ChatResponse
from caelus.protocols import (
    ModelProvider,
    ProviderAuthError,
    ProviderBadRequestError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    ContextWindowExceededError,
    CaelusError,
)
from caelus.gateway.cost_ledger import CostLedger
from caelus.gateway.ollama_provider import (
    OllamaProvider,
    check_ollama_vision_capability,
    get_installed_ollama_models,
)
from caelus.gateway.openai_compatible_provider import (
    OpenAICompatibleProvider,
    get_cloud_provider_spec,
)
from caelus.gateway.openrouter_provider import OpenRouterProvider
from caelus.gateway.resource_governor import ResourceGovernor
from caelus.config import CaelusConfig, get_config
from caelus.security.egress_dlp import CloudEgressDLP


def build_cloud_provider_from_config(
    cfg: Any = None,
    provider_id: Optional[str] = None,
    model_override: Optional[str] = None,
    base_url_override: Optional[str] = None,
) -> OpenAICompatibleProvider:
    """Constructs the configured cloud provider preset cleanly without mutating shared config."""
    active_cfg = cfg or get_config()
    pid = (provider_id or getattr(active_cfg, "cloud_provider", None) or "openrouter").strip().lower()
    spec = get_cloud_provider_spec(pid)
    cloud_models = getattr(active_cfg, "cloud_models", {}) or {}
    if model_override:
        model = model_override.strip()
    elif pid == "openrouter" and getattr(active_cfg, "fallback_model", None):
        model = active_cfg.fallback_model
    else:
        model = cloud_models.get(pid) or spec.default_model

    if base_url_override:
        base_url = base_url_override.strip()
    elif pid == "freellmapi":
        base_url = getattr(active_cfg, "freellmapi_base_url", None) or spec.base_url
    else:
        base_url = spec.base_url

    timeout = float(getattr(active_cfg, "timeout_seconds", 120))
    if pid == "openrouter":
        return OpenRouterProvider(model=model, timeout=timeout)
    return OpenAICompatibleProvider(
        provider_id=pid,
        base_url=base_url,
        model=model,
        timeout=timeout,
    )

logger = logging.getLogger(__name__)


def _is_ollama_model_installed(local_model: str, installed: List[str]) -> bool:
    """Returns True only if exact local_model (or its :latest equivalent) is installed."""
    target = (local_model or "").strip()
    if not target:
        return False
    if target in installed:
        return True
    if ":" not in target and f"{target}:latest" in installed:
        return True
    if target.endswith(":latest") and target[:-7] in installed:
        return True
    return False


_TRUSTED_CLOUD_HOSTS = (
    "openrouter.ai",
    "generativelanguage.googleapis.com",
    "integrate.api.nvidia.com",
    "api.openai.com",
    "api.anthropic.com",
)


def _msg_text(msg: ChatMessage) -> str:
    c = getattr(msg, "content", "")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return " ".join(
            str(b.get("text", "")) if isinstance(b, dict) else str(b)
            for b in c
        )
    return str(c or "")


def _messages_have_private_egress(messages: List[ChatMessage]) -> bool:
    for msg in messages:
        low = _msg_text(msg).lower()
        if 'egress="private"' in low or "egress='private'" in low:
            return True
    return False


def _is_untrusted_cloud_provider(cloud_prov: Any) -> bool:
    pid = str(getattr(cloud_prov, "provider_id", "") or "").strip().lower()
    if pid == "freellmapi" or "proxy" in pid:
        return True
    base_url = str(getattr(cloud_prov, "base_url", "") or "").strip().lower()
    if base_url:
        if "127.0.0.1" in base_url or "localhost" in base_url:
            return True
        if not any(host in base_url for host in _TRUSTED_CLOUD_HOSTS):
            return True
    return False


def _messages_contain_user_data(messages: List[ChatMessage]) -> bool:
    for msg in messages:
        if getattr(msg, "role", None) == Role.TOOL:
            return True
        low = _msg_text(msg).lower()
        if any(marker in low for marker in ('egress="private"', "egress='private'", "<retrieved_context", "[obsidian_note]", "[private]")):
            return True
    return False


def _messages_contain_image(messages: List[ChatMessage]) -> bool:
    for msg in messages:
        if isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, dict) and block.get("type") in ("image_url", "image", "input_image"):
                    return True
    return False


class RoutingPolicy(str, Enum):
    LOCAL_ONLY = "local_only"
    AUTO_FALLBACK = "auto_fallback"
    CLOUD_ONLY = "cloud_only"


class ModelGateway(ModelProvider):
    """Central gateway that orchestrates local inference and cloud fallback."""

    def __init__(
        self,
        ollama_provider: Optional[OllamaProvider] = None,
        openrouter_provider: Optional[OpenRouterProvider] = None,
        policy: RoutingPolicy = RoutingPolicy.LOCAL_ONLY,
        on_fallback: Optional[Callable[[str, Exception], None]] = None,
        ui_bridge: Optional[Any] = None,
        emit_notice: bool = True,
        resource_governor: Optional[ResourceGovernor] = None,
        egress_dlp: Optional[CloudEgressDLP] = None,
        cost_ledger: Optional[CostLedger] = None,
        defer_model_discovery: bool = False,
        cfg: Optional[CaelusConfig] = None,
    ):
        self._explicit_cfg = cfg
        resolved_cfg = self._resolve_cfg()
        local_model = resolved_cfg.local_model
        if ollama_provider is None:
            if not defer_model_discovery:
                installed = get_installed_ollama_models(resolved_cfg.ollama_url)
                if installed:
                    if not _is_ollama_model_installed(local_model, installed):
                        logger.info(
                            "Configured local model '%s' not found in Ollama. Auto-selecting installed model '%s'",
                            local_model,
                            installed[0],
                        )
                        local_model = installed[0]

            self.ollama = OllamaProvider(
                base_url=resolved_cfg.ollama_url,
                model=local_model,
                timeout=float(resolved_cfg.timeout_seconds),
                inference_config=resolved_cfg.inference,
                auto_start=True,
            )
        else:
            self.ollama = ollama_provider
        self.openrouter = openrouter_provider or build_cloud_provider_from_config(resolved_cfg)
        self.policy = policy
        self.on_fallback = on_fallback
        self.ui_bridge = ui_bridge
        self.emit_notice = emit_notice
        self.resource_governor = resource_governor or ResourceGovernor()
        self.egress_dlp = egress_dlp or CloudEgressDLP()
        self.cost_ledger = cost_ledger
        self.last_cloud_fallback_reason: Optional[str] = None
        self.last_phase_timings: Dict[str, float] = {}
        self.call_log: List[Dict[str, Any]] = []

    def drain_call_log(self) -> List[Dict[str, Any]]:
        """Returns and clears the recorded per-call provider/model/status entries."""
        entries = list(self.call_log)
        self.call_log.clear()
        return entries

    def _record_call_log(
        self,
        provider: str,
        model: str,
        status: Any = 200,
        error: Optional[str] = None,
    ) -> None:
        self.call_log.append({
            "provider": str(provider or "unknown"),
            "model": str(model or ""),
            "status": status,
            "error": str(error) if error else None,
        })

    def _resolve_cfg(self) -> CaelusConfig:
        return self._explicit_cfg if self._explicit_cfg is not None else get_config()

    def reload_cloud_provider(self, cfg: Any = None) -> OpenAICompatibleProvider:
        """Rebuilds the active cloud provider from updated config/keyring."""
        self.openrouter = build_cloud_provider_from_config(cfg if cfg is not None else self._explicit_cfg)
        return self.openrouter

    async def refresh_installed_model(self) -> None:
        """Non-blocking background check to auto-select an installed Ollama model if configured one is absent."""
        if not isinstance(self.ollama, OllamaProvider):
            return
        local_model = getattr(self.ollama, "model", "")
        base_url = getattr(self.ollama, "base_url", None) or self._resolve_cfg().ollama_url
        installed = await asyncio.to_thread(get_installed_ollama_models, base_url)
        if installed:
            if not _is_ollama_model_installed(local_model, installed):
                logger.info(
                    "Configured local model '%s' not found in Ollama. Auto-selecting installed model '%s'",
                    local_model,
                    installed[0],
                )
                self.ollama.model = installed[0]

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[ChatChunk]:
        """Streams chat completions adhering to the configured RoutingPolicy."""
        cfg = self._resolve_cfg()
        async for chunk in self._stream_chat_with_policy(
            self.policy,
            messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            allow_cloud_vision=bool(getattr(cfg, "allow_cloud_vision", False)),
            allow_cloud_vault=bool(getattr(cfg, "allow_cloud_vault", False)),
        ):
            yield chunk

    async def _resolve_local_vision_kwargs(self, has_images: bool) -> dict:
        """Selects per-request vision model/timeout overrides without mutating shared provider state."""
        if not has_images or not isinstance(self.ollama, OllamaProvider):
            return {}
        cfg = self._resolve_cfg()
        kwargs: dict = {"timeout_override": float(getattr(cfg, "vision_timeout_seconds", 90))}
        primary_model = getattr(self.ollama, "model", "")
        vision_model = getattr(cfg, "vision_model", None)
        if vision_model and vision_model != primary_model:
            has_vision = await asyncio.to_thread(
                check_ollama_vision_capability,
                getattr(self.ollama, "base_url", cfg.ollama_url),
                primary_model,
            )
            if not has_vision:
                kwargs["model_override"] = vision_model
        return kwargs

    def _apply_cloud_dlp(
        self,
        messages: List[ChatMessage],
        allow_cloud_vault: bool = False,
        strict_block: bool = False,
    ) -> List[ChatMessage]:
        dlp = getattr(self, "egress_dlp", None)
        if dlp is None:
            return messages
        res = dlp.filter_messages(messages, allow_cloud_vault=allow_cloud_vault, strict_block=strict_block)
        if getattr(res, "blocked", False):
            raise CaelusError(getattr(res, "block_reason", None) or "Cloud egress blocked by CloudEgressDLP.")
        if res.redacted_count > 0:
            logger.info("CloudEgressDLP redacted %d private vault/memory segment(s).", res.redacted_count)
        return res.sanitized_messages

    def _record_usage(
        self,
        provider_id: str,
        model: str,
        usage: Optional[dict],
    ) -> None:
        ledger = getattr(self, "cost_ledger", None)
        if ledger is None or not isinstance(usage, dict):
            return
        try:
            p_tok = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
            c_tok = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
            details = usage.get("prompt_tokens_details") or {}
            cached = int(
                usage.get("cached_tokens")
                or (details.get("cached_tokens") if isinstance(details, dict) else 0)
                or 0
            )
            if p_tok or c_tok:
                ledger.record_usage(
                    provider=provider_id,
                    model=model,
                    prompt_tokens=p_tok,
                    completion_tokens=c_tok,
                    cached_tokens=cached,
                )
        except Exception as exc:
            logger.debug("CostLedger write failed: %s", exc)

    async def _prepare_local_governor(self, local_kwargs: dict) -> None:
        t0 = time.perf_counter()
        gov = getattr(self, "resource_governor", None)
        if gov is None or not isinstance(self.ollama, OllamaProvider):
            self.last_phase_timings["resource_governor_ms"] = 0.0
            return
        target_model = str(local_kwargs.get("model_override") or getattr(self.ollama, "model", "") or "")
        if not target_model:
            self.last_phase_timings["resource_governor_ms"] = 0.0
            return
        req_ctx = getattr(getattr(self.ollama, "inference_config", None), "num_ctx", None)
        unload_fn = getattr(self.ollama, "unload_model", None)
        try:
            prep = await gov.prepare_local_inference(
                requested_model=target_model,
                ollama_url=getattr(self.ollama, "base_url", None),
                unload_fn=unload_fn,
                requested_num_ctx=req_ctx,
            )
            if prep.get("num_ctx_override") is not None:
                local_kwargs["num_ctx_override"] = prep["num_ctx_override"]
        except Exception as exc:
            logger.debug("ResourceGovernor prep skipped: %s", exc)
        finally:
            self.last_phase_timings["resource_governor_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)

    def classify_task_tier(self, prompt: str, *, role_id: Optional[str] = None) -> str:
        """Deterministic task-complexity router: 'local' for simple turns, 'cloud' for complex multi-step work."""
        text = (prompt or "").strip().lower()
        if not text or len(text) <= 24 and text in {
            "hi", "hello", "hey", "ok", "okay", "thanks", "thank you", "bye", "good morning", "good night",
        }:
            return "local"
        cloud_cues = (
            "refactor", "middleware", "architecture", "multi-step", "implement", "debug",
            "pytest", "cargo", "patch", "plan ", "screenshot", "click ", "browser", "navigate",
            "fill form", "set-of-mark", "uia_", "research and synthesize", "compare ",
        )
        if any(cue in text for cue in cloud_cues):
            return "cloud"
        if (role_id or "").lower() == "architect" and len(text.split()) >= 8:
            return "cloud"
        return "local"

    async def _stream_chat_with_policy(
        self,
        policy_override: Optional[RoutingPolicy],
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        allow_cloud_vision: bool = False,
        local_model_override: Optional[str] = None,
        fallback_model_override: Optional[str] = None,
        cloud_provider_override: Optional[str] = None,
        allow_cloud_vault: bool = False,
        task_tier: Optional[str] = None,
    ) -> AsyncIterator[ChatChunk]:
        """Per-turn policy-isolated streaming without mutating shared self.policy."""
        effective_policy = policy_override or self.policy
        has_images = _messages_contain_image(messages)

        cloud_prov = self.openrouter
        temp_cloud_prov: Optional[Any] = None
        if cloud_provider_override or fallback_model_override:
            active_cfg = self._resolve_cfg()
            base_id = cloud_provider_override or getattr(self.openrouter, "provider_id", None) or getattr(active_cfg, "cloud_provider", "openrouter")
            temp_cloud_prov = build_cloud_provider_from_config(
                active_cfg,
                provider_id=base_id,
                model_override=fallback_model_override or getattr(self.openrouter, "model", None),
            )
            cloud_prov = temp_cloud_prov

        try:
            if effective_policy == RoutingPolicy.CLOUD_ONLY:
                if has_images and not allow_cloud_vision:
                    raise CaelusError(
                        "Cloud vision upload blocked: explicit allow_cloud_vision consent is required before sending screenshots to OpenRouter."
                    )
                safe_messages = self._apply_cloud_dlp(messages, allow_cloud_vault=allow_cloud_vault)
                c_pid = str(getattr(cloud_prov, "provider_id", None) or "openrouter")
                c_model = str(getattr(cloud_prov, "model", None) or "")
                last_usage = None
                try:
                    async for chunk in cloud_prov.stream_chat(safe_messages, tools, temperature, max_tokens):
                        if chunk.usage:
                            last_usage = chunk.usage
                        yield chunk
                    self._record_call_log(c_pid, c_model, status=200)
                except Exception as exc:
                    self._record_call_log(c_pid, c_model, status=getattr(exc, "status_code", "error"), error=str(exc))
                    raise
                if last_usage:
                    self._record_usage(c_pid, c_model, last_usage)
                return

            local_kwargs = await self._resolve_local_vision_kwargs(has_images)
            if local_model_override and "model_override" not in local_kwargs:
                if isinstance(self.ollama, OllamaProvider):
                    local_kwargs["model_override"] = local_model_override
                else:
                    import inspect
                    try:
                        sig_p = inspect.signature(self.ollama.stream_chat).parameters
                        if "model_override" in sig_p or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_p.values()):
                            local_kwargs["model_override"] = local_model_override
                    except Exception:
                        pass
            await self._prepare_local_governor(local_kwargs)
            if local_kwargs and not isinstance(self.ollama, type):
                import inspect
                try:
                    sig_p = inspect.signature(self.ollama.stream_chat).parameters
                    accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_p.values())
                    if not accepts_varkw:
                        local_kwargs = {k: v for k, v in local_kwargs.items() if k in sig_p}
                except Exception:
                    pass

            if effective_policy == RoutingPolicy.LOCAL_ONLY:
                l_model = str(local_kwargs.get("model_override") or getattr(self.ollama, "model", "") or "")
                last_usage = None
                try:
                    async for chunk in self.ollama.stream_chat(messages, tools, temperature, max_tokens, **local_kwargs):
                        if chunk.usage:
                            last_usage = chunk.usage
                        yield chunk
                    self._record_call_log("ollama", l_model, status=200)
                except Exception as exc:
                    self._record_call_log("ollama", l_model, status=getattr(exc, "status_code", "error"), error=str(exc))
                    raise
                if last_usage:
                    self._record_usage("ollama", l_model, last_usage)
                return

            # AUTO_FALLBACK mode: if task_tier == "cloud" and cloud is configured & DLP-safe, prefer cloud; else local-first
            if effective_policy == RoutingPolicy.AUTO_FALLBACK and task_tier == "cloud":
                requires_key = bool(getattr(cloud_prov, "requires_api_key", True))
                has_cloud_key = bool(str(getattr(cloud_prov, "api_key", "") or "").strip()) or (not requires_key)
                if _messages_have_private_egress(messages):
                    self.last_cloud_fallback_reason = "Private egress content detected; stayed on local model."
                    logger.info("Privacy-aware routing kept turn local: %s", self.last_cloud_fallback_reason)
                elif _is_untrusted_cloud_provider(cloud_prov) and _messages_contain_user_data(messages):
                    self.last_cloud_fallback_reason = "Untrusted cloud provider blocked for turn with user data/tool results; stayed on local model."
                    logger.info("Privacy-aware routing kept turn local: %s", self.last_cloud_fallback_reason)
                elif not has_cloud_key:
                    self.last_cloud_fallback_reason = "No cloud provider configured; ran on local model."
                    logger.info("Task-tiered cloud route fell back to local: %s", self.last_cloud_fallback_reason)
                elif has_images and not allow_cloud_vision:
                    self.last_cloud_fallback_reason = "Cloud vision consent not granted; ran on local model."
                    logger.info("Task-tiered cloud route fell back to local: %s", self.last_cloud_fallback_reason)
                else:
                    cloud_yielded = False
                    try:
                        safe_messages = self._apply_cloud_dlp(messages, allow_cloud_vault=allow_cloud_vault, strict_block=True)
                        c_pid = str(getattr(cloud_prov, "provider_id", None) or "openrouter")
                        c_model = str(getattr(cloud_prov, "model", None) or "")
                        last_usage = None
                        for cloud_attempt in range(2):
                            try:
                                async for chunk in cloud_prov.stream_chat(safe_messages, tools, temperature, max_tokens):
                                    if chunk.text_delta or chunk.tool_call_delta or chunk.usage:
                                        cloud_yielded = True
                                    if chunk.usage:
                                        last_usage = chunk.usage
                                    yield chunk
                                self._record_call_log(c_pid, c_model, status=200)
                                break
                            except (ProviderRateLimitError, ProviderTimeoutError) as retry_exc:
                                self._record_call_log(
                                    c_pid,
                                    c_model,
                                    status=getattr(retry_exc, "status_code", getattr(retry_exc, "error_kind", "error")),
                                    error=str(retry_exc),
                                )
                                if cloud_attempt == 0 and not cloud_yielded:
                                    backoff_s = float(getattr(self, "cloud_retry_backoff_sec", 0.25))
                                    if backoff_s > 0:
                                        await asyncio.sleep(backoff_s)
                                    continue
                                raise
                            except Exception as cloud_inner_exc:
                                self._record_call_log(
                                    c_pid,
                                    c_model,
                                    status=getattr(cloud_inner_exc, "status_code", getattr(cloud_inner_exc, "error_kind", "error")),
                                    error=str(cloud_inner_exc),
                                )
                                raise
                        if last_usage:
                            self._record_usage(c_pid, c_model, last_usage)
                        self.last_cloud_fallback_reason = None
                        return
                    except Exception as cloud_exc:
                        err_kind = getattr(cloud_exc, "error_kind", type(cloud_exc).__name__)
                        self.last_cloud_fallback_reason = f"cloud model unavailable, used the local model; fell back to local ({err_kind})"
                        logger.warning("Task-tiered cloud route fell back to local (fail-closed): %s", cloud_exc)
                        if callable(self.emit_notice):
                            try:
                                self.emit_notice("cloud model unavailable, used the local model")
                            except Exception:
                                pass
                        elif self.on_fallback:
                            try:
                                self.on_fallback("Cloud model unavailable; falling back to local model.", cloud_exc)
                            except Exception:
                                pass
                        if cloud_yielded:
                            yield ChatChunk(reset_turn=True, text_delta="")

            # AUTO_FALLBACK mode: Attempt local first
            yielded_any = False
            try:
                l_model = str(local_kwargs.get("model_override") or getattr(self.ollama, "model", "") or "")
                last_usage = None
                async for chunk in self.ollama.stream_chat(messages, tools, temperature, max_tokens, **local_kwargs):
                    if chunk.text_delta or chunk.tool_call_delta or chunk.usage:
                        yielded_any = True
                    if chunk.usage:
                        last_usage = chunk.usage
                    yield chunk
                self._record_call_log("ollama", l_model, status=200)
                if last_usage:
                    self._record_usage("ollama", l_model, last_usage)
            except (ProviderUnavailableError, ContextWindowExceededError, CaelusError, Exception) as exc:
                self._record_call_log("ollama", l_model, status=getattr(exc, "status_code", "error"), error=str(exc))
                if has_images and not allow_cloud_vision:
                    if isinstance(exc, ContextWindowExceededError):
                        raise
                    raise CaelusError(
                        f"Local vision inference failed ({exc}) and cloud vision fallback is blocked without explicit allow_cloud_vision consent."
                    ) from exc

                if self.on_fallback:
                    self.on_fallback("Local Ollama failed; failing over to cloud provider.", exc)

                if yielded_any and self.ui_bridge:
                    if hasattr(self.ui_bridge, "turn_reset"):
                        self.ui_bridge.turn_reset.emit()
                    if hasattr(self.ui_bridge, "clear_partial"):
                        self.ui_bridge.clear_partial.emit()
                    if hasattr(self.ui_bridge, "status_updated"):
                        self.ui_bridge.status_updated.emit("Failing over to cloud...")

                notice_text = (
                    f"\n[Notice: Local model unavailable ({exc}). Failing over to cloud provider...]\n\n"
                    if self.emit_notice
                    else ""
                )

                raw_pid = getattr(cloud_prov, "provider_id", None)
                cloud_provider_id = raw_pid if isinstance(raw_pid, str) and raw_pid else "openrouter"
                yield ChatChunk(
                    reset_turn=yielded_any,
                    failover_provider=cloud_provider_id,
                    text_delta=notice_text,
                )

                safe_messages = self._apply_cloud_dlp(messages, allow_cloud_vault=allow_cloud_vault)
                c_model = str(getattr(cloud_prov, "model", None) or "")
                last_cloud_usage = None
                async for chunk in cloud_prov.stream_chat(safe_messages, tools, temperature, max_tokens):
                    if chunk.usage:
                        last_cloud_usage = chunk.usage
                    yield chunk
                if last_cloud_usage:
                    self._record_usage(cloud_provider_id, c_model, last_cloud_usage)
        finally:
            if temp_cloud_prov is not None and hasattr(temp_cloud_prov, "aclose"):
                await temp_cloud_prov.aclose()

    async def complete_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> ChatResponse:
        """Executes a full non-streaming turn with fallback."""
        cfg = self._resolve_cfg()
        return await self._complete_chat_with_policy(
            self.policy,
            messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            allow_cloud_vision=bool(getattr(cfg, "allow_cloud_vision", False)),
            allow_cloud_vault=bool(getattr(cfg, "allow_cloud_vault", False)),
        )

    async def _complete_chat_with_policy(
        self,
        policy_override: Optional[RoutingPolicy],
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        allow_cloud_vision: bool = False,
        allow_cloud_vault: bool = False,
    ) -> ChatResponse:
        effective_policy = policy_override or self.policy
        has_images = _messages_contain_image(messages)
        if effective_policy == RoutingPolicy.CLOUD_ONLY:
            if has_images and not allow_cloud_vision:
                raise CaelusError(
                    "Cloud vision upload blocked: explicit allow_cloud_vision consent is required."
                )
            safe_messages = self._apply_cloud_dlp(messages, allow_cloud_vault=allow_cloud_vault)
            resp = await self.openrouter.complete_chat(safe_messages, tools, temperature, max_tokens)
            c_pid = str(getattr(self.openrouter, "provider_id", None) or "openrouter")
            c_model = str(getattr(self.openrouter, "model", None) or "")
            self._record_usage(c_pid, c_model, getattr(resp, "usage", None))
            return resp
        local_kwargs = await self._resolve_local_vision_kwargs(has_images)
        await self._prepare_local_governor(local_kwargs)
        if local_kwargs and not isinstance(self.ollama, type):
            import inspect
            try:
                sig_p = inspect.signature(self.ollama.complete_chat).parameters
                accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_p.values())
                if not accepts_varkw:
                    local_kwargs = {k: v for k, v in local_kwargs.items() if k in sig_p}
            except Exception:
                pass
        if effective_policy == RoutingPolicy.LOCAL_ONLY:
            resp = await self.ollama.complete_chat(messages, tools, temperature, max_tokens, **local_kwargs)
            self._record_usage("ollama", str(local_kwargs.get("model_override") or getattr(self.ollama, "model", "")), getattr(resp, "usage", None))
            return resp
        try:
            resp = await self.ollama.complete_chat(messages, tools, temperature, max_tokens, **local_kwargs)
            self._record_usage("ollama", str(local_kwargs.get("model_override") or getattr(self.ollama, "model", "")), getattr(resp, "usage", None))
            return resp
        except (ProviderUnavailableError, ContextWindowExceededError, CaelusError, Exception) as exc:
            if has_images and not allow_cloud_vision:
                if isinstance(exc, ContextWindowExceededError):
                    raise
                raise CaelusError(
                    f"Local vision inference failed ({exc}) and cloud vision fallback is blocked."
                ) from exc
            safe_messages = self._apply_cloud_dlp(messages, allow_cloud_vault=allow_cloud_vault)
            resp = await self.openrouter.complete_chat(safe_messages, tools, temperature, max_tokens)
            c_pid = str(getattr(self.openrouter, "provider_id", None) or "openrouter")
            c_model = str(getattr(self.openrouter, "model", None) or "")
            self._record_usage(c_pid, c_model, getattr(resp, "usage", None))
            return resp

    async def aclose(self) -> None:
        """Closes both primary and fallback provider connection pools."""
        if hasattr(self.ollama, "aclose"):
            await self.ollama.aclose()
        if hasattr(self.openrouter, "aclose"):
            await self.openrouter.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        await self.aclose()


