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


# ─── Traces (Langfuse-style: every chat turn, step by step) ──────────────────

def _neurons(t) -> float:
    """Workers AI neurons this turn used (the free daily budget is 10,000; ZERX may use 6,000)."""
    n = 0.0
    if t.provider == "workersai":
        n += t.input_tokens * fair_use.NEURONS_PER_INPUT_TOKEN + t.output_tokens * fair_use.NEURONS_PER_OUTPUT_TOKEN
    n += fair_use.NEURONS_PER_IMAGE * sum(1 for s in t.steps if s.get("name") == "Create image" and s.get("ok"))
    return round(n, 1)


def _trace_row(t, email: str | None) -> dict:
    return {"id": t.id, "created_at": t.created_at.isoformat() + "Z", "user": email, "user_id": t.user_id,
            "conversation_id": t.conversation_id, "status": t.status, "input": t.input[:160],
            "model": t.model_id, "provider": t.provider, "task_type": t.task_type,
            "input_tokens": t.input_tokens, "output_tokens": t.output_tokens, "latency_ms": t.latency_ms,
            "ttft_ms": t.ttft_ms, "neurons": _neurons(t), "steps": len(t.steps),
            "tools": sorted({s["name"] for s in t.steps if s.get("kind") in ("tool", "image")})}


def _pct(values: list[int], p: float) -> int | None:
    if not values:
        return None
    v = sorted(values)
    return v[min(len(v) - 1, int(p * len(v)))]


@router.get("/traces")
async def list_traces(status: str | None = None, q: str | None = None, limit: int = 50,
                      db: AsyncSession = Depends(get_db), _admin: User = Depends(get_admin_user)):
    from src.models.db import Trace
    day = fair_use._now() - timedelta(days=1)
    # ponytail: summary scans the last 24 h in Python (fine for thousands of turns); aggregate in SQL past that
    recent = (await db.execute(select(Trace).where(Trace.created_at >= day))).scalars().all()
    lat = [t.latency_ms for t in recent if t.status == "ok"]
    ttft = [t.ttft_ms for t in recent if t.ttft_ms]
    models: dict[str, int] = {}
    for t in recent:
        if t.model_id:
            models[t.model_id] = models.get(t.model_id, 0) + 1
    summary = {
        "turns": len(recent), "errors": sum(t.status == "error" for t in recent),
        "users": len({t.user_id for t in recent}),
        "p50_ms": _pct(lat, 0.5), "p95_ms": _pct(lat, 0.95), "ttft_p50_ms": _pct(ttft, 0.5),
        "input_tokens": sum(t.input_tokens for t in recent), "output_tokens": sum(t.output_tokens for t in recent),
        "neurons": round(sum(_neurons(t) for t in recent)), "neuron_budget": settings.zerx_workers_ai_neurons_per_day,
        "models": sorted(models.items(), key=lambda kv: -kv[1])[:6],
    }
    query = select(Trace, User.email).join(User, User.id == Trace.user_id).order_by(Trace.id.desc())
    if status in ("ok", "error"):
        query = query.where(Trace.status == status)
    if q:
        like = f"%{q.lower()}%"
        query = query.where(func.lower(Trace.input).like(like) | func.lower(User.email).like(like)
                            | func.lower(func.coalesce(Trace.model_id, "")).like(like))
    rows = (await db.execute(query.limit(max(1, min(limit, 200))))).all()
    return {"summary": summary, "traces": [_trace_row(t, email) for t, email in rows]}


@router.get("/traces/{trace_id}")
async def get_trace(trace_id: int, db: AsyncSession = Depends(get_db), _admin: User = Depends(get_admin_user)):
    from src.models.db import Trace
    row = (await db.execute(select(Trace, User.email).join(User, User.id == Trace.user_id)
                            .where(Trace.id == trace_id))).first()
    if row is None:
        raise HTTPException(404, "Trace not found")
    t, email = row
    return {**_trace_row(t, email), "input": t.input, "output": t.output, "error": t.error,
            "request_id": t.request_id, "steps": t.steps, "meta": t.meta}


class RoleIn(BaseModel):
    email: str = Field(..., max_length=255)
    role: str = Field(..., pattern="^(admin|user)$")


@router.post("/users/role")
async def set_role(body: RoleIn, db: AsyncSession = Depends(get_db), me: User = Depends(get_admin_user)):
    """Makes an account an admin (no message limit, Admin pages) or a normal user again."""
    user = (await db.execute(select(User).where(func.lower(User.email) == body.email.strip().lower()))).scalar_one_or_none()
    if not user:
        raise HTTPException(404, "No account with that email. Sign up with it first.")
    if user.id == me.id and body.role != "admin":
        raise HTTPException(400, "You can't remove your own admin role.")
    user.role = body.role
    await db.commit()
    return {"email": user.email, "role": user.role}
