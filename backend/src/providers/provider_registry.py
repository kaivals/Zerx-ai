"""
Maps provider names to adapter instances.
Adapters are only created if their credentials / URL are configured.
"""
from __future__ import annotations

from src.config.settings import settings
from src.providers.base import ProviderAdapter


def get_adapters() -> dict[str, ProviderAdapter]:
    from src.providers.openai_compat import GroqAdapter, OllamaAdapter, OpenRouterAdapter, WorkersAIAdapter
    from src.providers.gemini_adapter import GeminiAdapter

    adapters: dict[str, ProviderAdapter] = {}
    if settings.zerx_openrouter_api_key:
        adapters["openrouter"] = OpenRouterAdapter(settings.zerx_openrouter_api_key)
    if settings.zerx_groq_api_key:
        adapters["groq"] = GroqAdapter(settings.zerx_groq_api_key)
    if settings.zerx_gemini_api_key:
        adapters["gemini"] = GeminiAdapter()
    if settings.zerx_cloudflare_account_id and settings.zerx_cloudflare_api_token:
        adapters["workersai"] = WorkersAIAdapter(settings.zerx_cloudflare_account_id, settings.zerx_cloudflare_api_token)
    if settings.zerx_ollama_base_url:
        adapters["ollama"] = OllamaAdapter(settings.zerx_ollama_base_url)
    return adapters


# Providers a user can connect with their own key (OpenRouter also has one-click connect).
USER_PROVIDERS = ("openrouter", "gemini", "groq", "anthropic", "openai")


def user_adapter(provider: str, key: str) -> ProviderAdapter:
    """An adapter on a user's own key. Never shares the platform owner's credentials."""
    from src.providers.anthropic_adapter import AnthropicAdapter
    from src.providers.gemini_adapter import GeminiAdapter
    from src.providers.openai_compat import GroqAdapter, OpenAIAdapter, OpenRouterAdapter
    if not key:
        raise ValueError("a user's own key is required")  # GeminiAdapter would otherwise fall back to the owner's
    return {"openrouter": OpenRouterAdapter, "gemini": GeminiAdapter, "groq": GroqAdapter,
            "anthropic": AnthropicAdapter, "openai": OpenAIAdapter}[provider](key)


_adapters: dict[str, ProviderAdapter] | None = None


def adapters() -> dict[str, ProviderAdapter]:
    global _adapters
    if _adapters is None:
        _adapters = get_adapters()
    return _adapters


async def close_adapters() -> None:
    global _adapters
    for a in (_adapters or {}).values():
        await a.aclose()
    _adapters = None
