"""
GET /api/models — the routable model catalog plus provider status, for the UI.
Served through the cache (KV when configured); rebuilt from the in-memory registry
on a miss. Invalidated whenever discovery or an admin changes the registry.
"""
from fastapi import APIRouter, Depends

from src.auth.dependencies import get_current_user
from src.cache.kv import cache
from src.config.settings import settings
from src.models.db import User
from src.providers import provider_state
from src.providers.discovery import CATALOG_KEY
from src.providers.provider_registry import adapters
from src.registry.model_registry import get_all_models

router = APIRouter(tags=["models"])


async def build_catalog() -> dict:
    models = sorted((m for m in get_all_models() if m.is_eligible_for_routing), key=lambda m: (m.priority, m.id))
    return {
        "models": [
            {"id": m.id, "display_name": m.display_name, "provider": m.provider,
             "capabilities": m.capabilities, "context_window": m.context_window,
             "max_output_tokens": m.max_output_tokens}
            for m in models
        ],
        "providers": {name: {"healthy": provider_state.state(name).healthy} for name in adapters()},
    }


@router.get("/models")
async def list_models(_: User = Depends(get_current_user)):
    # TTL ≤ discovery interval, so a missed invalidation can't serve availability older than one cycle.
    ttl = max(60, min(settings.zerx_provider_refresh_seconds, 300))
    return await cache.get_or_build(CATALOG_KEY, ttl, build_catalog)
