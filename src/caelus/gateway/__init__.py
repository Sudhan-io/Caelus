"""Model Gateway package exposing local Ollama and cloud OpenAI-compatible providers."""

from caelus.gateway.ollama_provider import OllamaProvider
from caelus.gateway.openai_compatible_provider import (
    CLOUD_PROVIDER_SPECS,
    OpenAICompatibleProvider,
    get_cloud_provider_spec,
)
from caelus.gateway.openrouter_provider import OpenRouterProvider
from caelus.gateway.router import ModelGateway, RoutingPolicy

__all__ = [
    "CLOUD_PROVIDER_SPECS",
    "OllamaProvider",
    "OpenAICompatibleProvider",
    "OpenRouterProvider",
    "ModelGateway",
    "RoutingPolicy",
    "get_cloud_provider_spec",
]
