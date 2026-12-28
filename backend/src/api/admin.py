"""
Admin API — provider management, model registry, usage stats.
All endpoints require admin role.
"""
from datetime import timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import case, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.dependencies import get_admin_user
from src.models.db import User, UsageRecord, get_db
from src.quota import fair_use
from fastapi import HTTPException
from pydantic import Field
from src.registry.model_registry import get_all_models, ModelStatus, FreeStatus
from src.registry import store
from src.quota.quota_manager import quota_manager
from src.providers.provider_registry import adapters
from src.providers import provider_state
from src.providers.discovery import refresh_all, invalidate_catalog
from src.config.settings import settings

router = APIRouter(prefix="/admin", tags=["admin"])


# ─── Provider Status ─────────────────────────────────────────────────────────

def _hint(key: str) -> str | None:
    # Never the whole key: last 4 characters only, and only when the key is long enough to stay secret.
    return f"…{key[-4:]}" if len(key) >= 12 else ("set" if key else None)


def _provider_config() -> dict:
    return {
        "openrouter": {
            "configured": bool(settings.zerx_openrouter_api_key),
            "key_hint": _hint(settings.zerx_openrouter_api_key),
            "docs": "https://openrouter.ai/settings/keys",
        },
        "groq": {
            "configured": bool(settings.zerx_groq_api_key),
            "key_hint": _hint(settings.zerx_groq_api_key),
            "docs": "https://console.groq.com/keys",
            "warning": "Verify multi-user free-tier terms before enabling",
        },
        "gemini": {
            "configured": bool(settings.zerx_gemini_api_key),
            "key_hint": _hint(settings.zerx_gemini_api_key),
            "docs": "https://aistudio.google.com/app/apikey",
            "warning": "Free tier data used by Google to improve their products — disclose to users",
        },
        "workersai": {
            "configured": bool(settings.zerx_cloudflare_account_id and settings.zerx_cloudflare_api_token),
            "key_hint": _hint(settings.zerx_cloudflare_api_token),
            "docs": "https://dash.cloudflare.com/profile/api-tokens",
            "warning": "Free 10,000 neurons/day, shared with image creation",
        },
        "ollama": {
            "configured": bool(settings.zerx_ollama_base_url),
            "key_hint": None,
            "docs": "https://docs.ollama.com",
        },
    }


@router.get("/providers")
async def get_providers(_: User = Depends(get_admin_user)):
    """List all configured providers with connection status."""
    provider_map = _provider_config()

    # Test health of active adapters
    active_adapters = adapters()
    for name, adapter in active_adapters.items():
        if name in provider_map:
            try:
                healthy = await adapter.health_check()
                provider_map[name]["health"] = "ok" if healthy else "unreachable"
            except Exception:
                provider_map[name]["health"] = "error"

    return provider_map


@router.get("/providers/status")
async def provider_status(_: User = Depends(get_admin_user)):
    """Live health, concurrency, daily budget and model counts per configured provider."""
    models = get_all_models()
    out = {}
    for name in adapters():
        mine = [m for m in models if m.provider == name]
        out[name] = {
            **provider_state.state(name).snapshot(),
            "models_total": len(mine),
            "models_routable": sum(m.is_eligible_for_routing for m in mine),
            "models_unavailable": sum(m.available is False for m in mine),
        }
    return out


@router.post("/providers/refresh")
async def refresh_providers(_: User = Depends(get_admin_user)):
    """Run discovery + health checks now instead of waiting for the next cycle."""
    return await refresh_all()


# ─── Model Registry ──────────────────────────────────────────────────────────

@router.get("/models")
async def get_models(_: User = Depends(get_admin_user)):
    """List all models in the registry with status."""
    models = get_all_models()
    return [
        {
            "id": m.id,
            "display_name": m.display_name,
            "provider": m.provider,
            "model_id": m.model_id,
            "status": m.status,
            "free_status": m.free_status,
            "capabilities": m.capabilities,
            "context_window": m.context_window,
            "max_output_tokens": m.max_output_tokens,
            "routing_weight": m.routing_weight,
            "priority": m.priority,
            "is_eligible": m.is_eligible_for_routing,
            "available": m.available,
            "discovered": m.discovered,
            "admin_notes": m.admin_notes,
        }
        for m in sorted(models, key=lambda x: x.priority)
    ]


class ModelStatusUpdate(BaseModel):
    status: ModelStatus


class ModelUpdate(BaseModel):
    status: ModelStatus | None = None
    # e.g. mark a Groq/Gemini model free after checking the provider's terms — their APIs publish no pricing.
    free_status: FreeStatus | None = None
    routing_weight: float | None = Field(None, ge=0.0, le=1.0)
    priority: int | None = Field(None, ge=0, le=1000)
    admin_notes: str | None = Field(None, max_length=2000)


async def _apply_update(model_id: str, changes: dict) -> dict:
    if not changes:
        raise HTTPException(status_code=400, detail="Nothing to update")
    entry = await store.update_model(model_id, changes)  # persisted in Postgres, survives restarts
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Model '{model_id}' not found in registry")
    await invalidate_catalog()
    return {"model_id": entry.id, "status": entry.status, "free_status": entry.free_status,
            "routing_weight": entry.routing_weight, "priority": entry.priority,
            "is_eligible": entry.is_eligible_for_routing, "updated": True}


@router.patch("/models/{model_id:path}/status")
async def update_model_status(model_id: str, body: ModelStatusUpdate, _: User = Depends(get_admin_user)):
    """Enable or disable a model."""
    return await _apply_update(model_id, {"status": body.status})


@router.patch("/models/{model_id:path}")
async def update_model(model_id: str, body: ModelUpdate, _: User = Depends(get_admin_user)):
    """Edit admin-owned fields of a model. Discovery never overrides these, except that a
    model whose live price turns non-zero is always marked PAID_ONLY."""
    return await _apply_update(model_id, body.model_dump(exclude_none=True))


# ─── Usage Stats ─────────────────────────────────────────────────────────────

@router.get("/usage/providers")
async def get_provider_usage(_: User = Depends(get_admin_user)):
    """Today's usage per provider/model."""
    return quota_manager.get_provider_summary()


@router.get("/usage/user/{user_id}")
async def get_user_usage(user_id: int, _: User = Depends(get_admin_user), db: AsyncSession = Depends(get_db)):
    """Today's usage for a specific user."""
    return await fair_use.usage(db, user_id)


# ─── Dashboard ───────────────────────────────────────────────────────────────

@router.get("/dashboard")
async def dashboard(_: User = Depends(get_admin_user), db: AsyncSession = Depends(get_db)):
    """Everything the admin page shows, in one call. Usage comes from usage_records (Postgres)."""
    now = fair_use._now()
    day, month = fair_use._day_start(now), fair_use._month_start(now)
    U = UsageRecord
    counted = U.model_id != ""
    is_err = case((U.error.isnot(None), 1), else_=0)

    async def scalar(q):
        return (await db.execute(q)).scalar_one()

    def stats(rows, key):
        return [{key: r[0], "requests": r[1], "input_tokens": int(r[2] or 0), "output_tokens": int(r[3] or 0),
                 "errors": int(r[4] or 0), "avg_latency_ms": int(r[5] or 0), "fallbacks": int(r[6] or 0)} for r in rows]

    agg = (func.count(U.id), func.sum(U.input_tokens), func.sum(U.output_tokens), func.sum(is_err),
           func.avg(U.latency_ms), func.sum(case((U.fallback_occurred == True, 1), else_=0)))  # noqa: E712
    by_provider = (await db.execute(select(U.provider, *agg).where(U.created_at >= day, counted)
                                    .group_by(U.provider).order_by(func.count(U.id).desc()))).all()
    by_model = (await db.execute(select(U.model_id, *agg).where(U.created_at >= day, counted)
                                 .group_by(U.model_id).order_by(func.count(U.id).desc()).limit(20))).all()

    today = func.sum(case((U.created_at >= day, 1), else_=0))
    per_user = (await db.execute(
        select(User.id, User.email, User.role, User.is_active, today, func.count(U.id),
               func.sum(U.input_tokens + U.output_tokens), func.max(U.created_at))
        .join(U, (U.user_id == User.id) & (U.created_at >= month) & counted)
        .group_by(User.id, User.email, User.role, User.is_active)
        .order_by(func.count(U.id).desc()).limit(50))).all()

    errors = (await db.execute(select(U.created_at, U.user_id, U.provider, U.model_id, U.error)
                               .where(U.error.isnot(None)).order_by(U.created_at.desc()).limit(15))).all()

    models = get_all_models()
    configured = adapters()
    providers = _provider_config()
    for name, p in providers.items():
        p["connected"] = name in configured
        if name in configured:
            p.update(provider_state.state(name).snapshot())
        mine = [m for m in models if m.provider == name]
        p["models_routable"] = sum(m.is_eligible_for_routing for m in mine)
        p["models_awaiting_review"] = sum(m.status == ModelStatus.PENDING_VERIFICATION for m in mine)

    return {
        "generated_at": now.isoformat() + "Z",
        "ai_available": any(m.is_eligible_for_routing and m.provider in configured for m in models),
        "providers": providers,
        "models": [
            {"id": m.id, "provider": m.provider, "display_name": m.display_name, "status": m.status,
             "free_status": m.free_status, "available": m.available, "routable": m.is_eligible_for_routing,
             "requests_today": quota_manager.model_requests_today(m.id), "quota_per_day": m.quota_requests_per_day,
             "admin_notes": m.admin_notes}
            for m in sorted(models, key=lambda m: (not m.is_eligible_for_routing, m.provider, m.priority))
            if m.provider in configured
        ],
        "users": {
            "total": await scalar(select(func.count(User.id))),
            "active_today": await scalar(select(func.count(distinct(U.user_id))).where(U.created_at >= day, counted)),
            "active_30d": await scalar(select(func.count(distinct(U.user_id)))
                                       .where(U.created_at >= now - timedelta(days=30), counted)),
        },
        "usage_today": {
            "requests": sum(r[1] for r in by_provider),
            "tokens": sum(int(r[2] or 0) + int(r[3] or 0) for r in by_provider),
            "by_provider": stats(by_provider, "provider"),
            "by_model": stats(by_model, "model_id"),
        },
        "per_user": [{"user_id": r[0], "email": r[1], "role": r[2], "is_active": r[3], "requests_today": int(r[4] or 0),
                      "requests_month": r[5], "tokens_month": int(r[6] or 0), "last_request": r[7].isoformat() + "Z"}
                     for r in per_user],
        "recent_errors": [{"at": r[0].isoformat() + "Z", "user_id": r[1], "provider": r[2], "model_id": r[3],
                           "error": r[4]} for r in errors],
        "limits": {k.removeprefix("zerx_"): getattr(settings, k) for k in (
            "zerx_user_max_requests_per_day", "zerx_user_max_requests_per_month",
            "zerx_user_max_input_tokens_per_day", "zerx_user_max_output_tokens_per_day",
            "zerx_user_max_input_tokens_per_request", "zerx_user_max_output_tokens_per_request",
            "zerx_user_max_concurrent_requests", "zerx_platform_max_requests_per_day",
            "zerx_openrouter_free_requests_per_day")},
    }
