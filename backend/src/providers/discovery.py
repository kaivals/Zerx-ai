"""
Periodic provider refresh: one live `list_models()` call per provider is both
the health check and model discovery (availability, limits, capabilities, price).
"""
from __future__ import annotations

import asyncio
import logging
import time

from src.config.settings import settings
from src.providers import provider_state
from src.providers.base import ProviderAdapter, ProviderError
from src.providers.provider_registry import adapters
from src.cache.kv import cache
from src.registry import store
from src.registry.model_registry import apply_discovery, get_all_models

logger = logging.getLogger(__name__)


def _allowed(provider: str, found: list) -> list:
    only = {"ollama": settings.zerx_ollama_models, "workersai": settings.zerx_workers_ai_models,
            "openrouter": settings.zerx_openrouter_models}.get(provider, "")
    if only.strip():
        allow = {m.strip() for m in only.split(",") if m.strip()}
        return [d for d in found if d.model_id in allow or d.model_id.removesuffix(":latest") in allow]
    return found


async def refresh_provider(name: str, adapter: ProviderAdapter) -> dict:
    st = provider_state.state(name)
    st.last_checked_at = time.monotonic()
    try:
        found = await asyncio.wait_for(adapter.list_models(), timeout=60)
    except Exception as e:
        st.record_failure(f"discovery failed: {e}", auth=isinstance(e, ProviderError) and e.auth)
        logger.error("Provider %s refresh failed: %s", name, e)
        return {"ok": False, "error": str(e)[:300]}
    st.record_success()
    return {"ok": True, **apply_discovery(name, _allowed(name, found), settings.zerx_auto_add_free_models)}


CATALOG_KEY = "registry:catalog"


async def invalidate_catalog() -> None:
    try:
        await cache.delete(CATALOG_KEY)
    except Exception as e:
        logger.warning("Catalog cache invalidation failed: %s", e)


_public: list = []


def _public_openrouter() -> ProviderAdapter:
    """Keyless adapter: OpenRouter's model list (with live prices) is public. Discovery only, never routing."""
    if not _public:
        from src.providers.openai_compat import OpenRouterAdapter
        _public.append(OpenRouterAdapter(""))
    return _public[0]


async def refresh_all() -> dict:
    """Reload from Postgres → live discovery → write back → invalidate cached catalog."""
    try:
        await store.reload()  # pick up admin edits made on any server
    except Exception as e:
        logger.error("Registry reload from DB failed (keeping in-memory copy): %s", e)
    items = list(adapters().items())
    if settings.zerx_user_connections and "openrouter" not in adapters():
        items.append(("openrouter", _public_openrouter()))  # users' own connections need the free-model list
    results = await asyncio.gather(*(refresh_provider(n, a) for n, a in items))
    try:
        # ponytail: an admin edit landing between reload() and here is overwritten until the next cycle
        await store.persist(get_all_models())
    except Exception as e:
        logger.error("Registry persist failed: %s", e)
    await invalidate_catalog()
    return dict(zip((n for n, _ in items), results))


async def run_forever() -> None:
    while True:
        try:
            await refresh_all()
        except Exception:
            logger.exception("Provider refresh loop error")
        await asyncio.sleep(settings.zerx_provider_refresh_seconds)
