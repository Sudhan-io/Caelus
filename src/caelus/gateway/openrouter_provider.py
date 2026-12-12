"""Cloud OpenRouter Model Provider backed by OpenAICompatibleProvider."""

from typing import Optional
import httpx
from caelus.gateway.openai_compatible_provider import OpenAICompatibleProvider


class OpenRouterProvider(OpenAICompatibleProvider):
    """Integrates with OpenRouter API for cloud model fallback and heavy tasks."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: str = "google/gemini-2.5-flash",
        timeout: float = 60.0,
        client: Optional[httpx.AsyncClient] = None,
        context_window: int = 128_000,
    ):
        super().__init__(
            provider_id="openrouter",
            base_url="https://openrouter.ai/api/v1",
            api_key=api_key,
            model=model,
            timeout=timeout,
            client=client,
            context_window=context_window,
        )
