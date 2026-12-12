"""Unified Model Gateway and dynamic failover router."""

import asyncio
import inspect
import logging
from enum import Enum
from typing import AsyncIterator, Callable, List, Optional, Any
from caelus.types import ChatMessage, ToolDefinition, ChatChunk, ChatResponse
from caelus.protocols import (
    ModelProvider,
    ProviderUnavailableError,
    ContextWindowExceededError,
    CaelusError,
)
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
from caelus.config import get_config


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
    ):
        cfg = get_config()
        local_model = cfg.local_model
        if ollama_provider is None:
            installed = get_installed_ollama_models(cfg.ollama_url)
            if installed:
                installed_clean = [m.split(":")[0] for m in installed]
                cfg_clean = local_model.split(":")[0]
                if local_model not in installed and cfg_clean not in installed_clean:
                    logger.info(
                        "Configured local model '%s' not found in Ollama. Auto-selecting installed model '%s'",
                        local_model,
                        installed[0],
                    )
                    local_model = installed[0]

            self.ollama = OllamaProvider(
                base_url=cfg.ollama_url,
                model=local_model,
                timeout=float(cfg.timeout_seconds),
                inference_config=cfg.inference,
                auto_start=True,
            )
        else:
            self.ollama = ollama_provider
        self.openrouter = openrouter_provider or build_cloud_provider_from_config(cfg)
        self.policy = policy
        self.on_fallback = on_fallback
        self.ui_bridge = ui_bridge
        self.emit_notice = emit_notice

    def reload_cloud_provider(self, cfg: Any = None) -> OpenAICompatibleProvider:
        """Rebuilds the active cloud provider from updated config/keyring."""
        self.openrouter = build_cloud_provider_from_config(cfg)
        return self.openrouter

    async def stream_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> AsyncIterator[ChatChunk]:
        """Streams chat completions adhering to the configured RoutingPolicy."""
        async for chunk in self._stream_chat_with_policy(
            self.policy,
            messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            allow_cloud_vision=bool(getattr(get_config(), "allow_cloud_vision", False)),
        ):
            yield chunk

    async def _resolve_local_vision_kwargs(self, has_images: bool) -> dict:
        """Selects per-request vision model/timeout overrides without mutating shared provider state."""
        if not has_images or not isinstance(self.ollama, OllamaProvider):
            return {}
        cfg = get_config()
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
    ) -> AsyncIterator[ChatChunk]:
        """Per-turn policy-isolated streaming without mutating shared self.policy."""
        effective_policy = policy_override or self.policy
        has_images = _messages_contain_image(messages)

        cloud_prov = self.openrouter
        if cloud_provider_override or fallback_model_override:
            base_id = cloud_provider_override or getattr(self.openrouter, "provider_id", None) or getattr(get_config(), "cloud_provider", "openrouter")
            cloud_prov = build_cloud_provider_from_config(
                get_config(),
                provider_id=base_id,
                model_override=fallback_model_override or getattr(self.openrouter, "model", None),
            )

        if effective_policy == RoutingPolicy.CLOUD_ONLY:
            if has_images and not allow_cloud_vision:
                raise CaelusError(
                    "Cloud vision upload blocked: explicit allow_cloud_vision consent is required before sending screenshots to OpenRouter."
                )
            async for chunk in cloud_prov.stream_chat(messages, tools, temperature, max_tokens):
                yield chunk
            return

        local_kwargs = await self._resolve_local_vision_kwargs(has_images)
        if local_model_override and "model_override" not in local_kwargs and isinstance(self.ollama, OllamaProvider):
            local_kwargs["model_override"] = local_model_override

        if effective_policy == RoutingPolicy.LOCAL_ONLY:
            async for chunk in self.ollama.stream_chat(messages, tools, temperature, max_tokens, **local_kwargs):
                yield chunk
            return

        # AUTO_FALLBACK mode: Attempt local first
        yielded_any = False
        try:
            async for chunk in self.ollama.stream_chat(messages, tools, temperature, max_tokens, **local_kwargs):
                if chunk.text_delta or chunk.tool_call_delta or chunk.usage:
                    yielded_any = True
                yield chunk
        except (ProviderUnavailableError, ContextWindowExceededError, CaelusError, Exception) as exc:
            if has_images and not allow_cloud_vision:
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

            async for chunk in cloud_prov.stream_chat(messages, tools, temperature, max_tokens):
                yield chunk

    async def complete_chat(
        self,
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
    ) -> ChatResponse:
        """Executes a full non-streaming turn with fallback."""
        return await self._complete_chat_with_policy(
            self.policy,
            messages,
            tools=tools,
            temperature=temperature,
            max_tokens=max_tokens,
            allow_cloud_vision=bool(getattr(get_config(), "allow_cloud_vision", False)),
        )

    async def _complete_chat_with_policy(
        self,
        policy_override: Optional[RoutingPolicy],
        messages: List[ChatMessage],
        tools: Optional[List[ToolDefinition]] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        allow_cloud_vision: bool = False,
    ) -> ChatResponse:
        effective_policy = policy_override or self.policy
        has_images = _messages_contain_image(messages)
        if effective_policy == RoutingPolicy.CLOUD_ONLY:
            if has_images and not allow_cloud_vision:
                raise CaelusError(
                    "Cloud vision upload blocked: explicit allow_cloud_vision consent is required."
                )
            return await self.openrouter.complete_chat(messages, tools, temperature, max_tokens)
        local_kwargs = await self._resolve_local_vision_kwargs(has_images)
        if effective_policy == RoutingPolicy.LOCAL_ONLY:
            return await self.ollama.complete_chat(messages, tools, temperature, max_tokens, **local_kwargs)
        try:
            return await self.ollama.complete_chat(messages, tools, temperature, max_tokens, **local_kwargs)
        except (ProviderUnavailableError, ContextWindowExceededError, CaelusError, Exception) as exc:
            if has_images and not allow_cloud_vision:
                raise CaelusError(
                    f"Local vision inference failed ({exc}) and cloud vision fallback is blocked."
                ) from exc
            return await self.openrouter.complete_chat(messages, tools, temperature, max_tokens)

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


