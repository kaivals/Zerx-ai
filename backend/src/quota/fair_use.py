"""
Per-user and platform fair-use limits, backed by usage_records (Postgres is the source of truth).

Every user gets the same limits automatically at sign-up; nothing to configure per user.
Requests are counted from the database, so a server restart, a second browser or a second
device can't reset them. Concurrency is held in-process.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.settings import settings
from src.models.db import AsyncSessionLocal, UsageRecord

logger = logging.getLogger(__name__)


class LimitError(Exception):
    """A limit was hit. `user_level` distinguishes the user's own allowance from platform capacity."""

    def __init__(self, detail: str, retry_after: int, user_level: bool = True):
        super().__init__(detail)
        self.detail, self.retry_after, self.user_level = detail, retry_after, user_level


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # columns are naive UTC


def _day_start(now: datetime) -> datetime:
    return now.replace(hour=0, minute=0, second=0, microsecond=0)


def _month_start(now: datetime) -> datetime:
    return _day_start(now).replace(day=1)


def _next_month(now: datetime) -> datetime:
    m = _month_start(now)
    return (m + timedelta(days=32)).replace(day=1)


def _wait_text(seconds: int) -> str:
    h, m = divmod(max(60, seconds) // 60, 60)
    if h >= 24:
        return f"in {h // 24} day{'s' if h // 24 != 1 else ''}"
    return f"in {h} h {m} min" if h else f"in {m} min"


OWN = ":own"  # provider suffix for requests served by the user's own connected account

# Rows where a shared provider was actually called count; requests rejected before routing are not
# recorded, and requests on the user's own account use their own quota, not ZERX's.
_counted = (UsageRecord.model_id != "") & ~UsageRecord.provider.like(f"%{OWN}")


async def _totals(db: AsyncSession, since: datetime, user_id: int | None = None) -> tuple[int, int, int]:
    # An agent's follow-up calls cost tokens but aren't another message from the user.
    q = select(func.coalesce(func.sum(case((UsageRecord.task_type == "agent_step", 0), else_=1)), 0),
               func.coalesce(func.sum(UsageRecord.input_tokens), 0),
               func.coalesce(func.sum(UsageRecord.output_tokens), 0)).where(UsageRecord.created_at >= since, _counted)
    if user_id is not None:
        q = q.where(UsageRecord.user_id == user_id)
    n, tin, tout = (await db.execute(q)).one()
    return n, tin, tout


# Workers AI price of the routed chat model (Gemma 4 26B A4B) and of one FLUX schnell image, in neurons.
# ponytail: fixed rates for one model; read them per model if more Workers AI models are allowed
# ponytail: every image counted at the FLUX.2 klein price (~110) though FLUX schnell ones cost ~40: safe side
NEURONS_PER_INPUT_TOKEN, NEURONS_PER_OUTPUT_TOKEN, NEURONS_PER_IMAGE = 9091 / 1e6, 27273 / 1e6, 170  # FLUX.2 dev, 1024x1024 + reference


async def workers_ai_neurons_today(db: AsyncSession) -> float:
    from src.models.db import GeneratedImage
    since = _day_start(_now())
    tin, tout = (await db.execute(
        select(func.coalesce(func.sum(UsageRecord.input_tokens), 0), func.coalesce(func.sum(UsageRecord.output_tokens), 0))
        .where(UsageRecord.created_at >= since, UsageRecord.provider == "workersai"))).one()
    images = (await db.execute(select(func.count()).select_from(GeneratedImage).where(
        GeneratedImage.created_at >= since, GeneratedImage.uploaded == False))).scalar_one()  # noqa: E712
    return tin * NEURONS_PER_INPUT_TOKEN + tout * NEURONS_PER_OUTPUT_TOKEN + images * NEURONS_PER_IMAGE


async def workers_ai_budget_left(db: AsyncSession) -> bool:
    cap = settings.zerx_workers_ai_neurons_per_day
    return not cap or await workers_ai_neurons_today(db) < cap


async def check(db: AsyncSession, user_id: int, hint: bool = True) -> None:
    """Raise LimitError if this user (or the platform) may not start another request now."""
    s, now = settings, _now()
    to_midnight = int((_day_start(now) + timedelta(days=1) - now).total_seconds())
    from src.models.db import User
    user = await db.get(User, user_id)
    if user and user.role == "admin":
        await _platform_check(db, to_midnight, "")  # admins skip their own allowance, never the shared caps
        return
    n_day, in_day, out_day = await _totals(db, _day_start(now), user_id)

    more = (" To keep chatting now, connect your own free OpenRouter account on the Connections page."
            if hint and s.zerx_user_connections else "")
    if s.zerx_user_max_requests_per_day and n_day >= s.zerx_user_max_requests_per_day:
        raise LimitError(f"You've used all {s.zerx_user_max_requests_per_day} free messages for today. "
                         f"Your limit resets at 00:00 UTC ({_wait_text(to_midnight)}).{more}", to_midnight)
    if (s.zerx_user_max_input_tokens_per_day and in_day >= s.zerx_user_max_input_tokens_per_day) or \
       (s.zerx_user_max_output_tokens_per_day and out_day >= s.zerx_user_max_output_tokens_per_day):
        raise LimitError("You've reached today's free usage allowance. "
                         f"It resets at 00:00 UTC ({_wait_text(to_midnight)}).{more}", to_midnight)
    if s.zerx_user_max_requests_per_month:
        n_month, _, _ = await _totals(db, _month_start(now), user_id)
        if n_month >= s.zerx_user_max_requests_per_month:
            wait = int((_next_month(now) - now).total_seconds())
            raise LimitError(f"You've used all {s.zerx_user_max_requests_per_month} free messages for this month. "
                             f"Your limit resets on the 1st at 00:00 UTC ({_wait_text(wait)}).{more}", wait)
    await _platform_check(db, to_midnight, more)


async def _platform_check(db: AsyncSession, to_midnight: int, more: str) -> None:
    s, now = settings, _now()
    if s.zerx_platform_max_requests_per_day:
        n_all, _, _ = await _totals(db, _day_start(now))
        if n_all >= s.zerx_platform_max_requests_per_day:
            raise LimitError("ZERX has reached its shared free AI capacity for today. "
                             f"It resets at 00:00 UTC ({_wait_text(to_midnight)}).{more}", to_midnight, user_level=False)
    if not await workers_ai_budget_left(db):
        raise LimitError("ZERX has used today's free AI allowance. "
                         f"It resets at 00:00 UTC ({_wait_text(to_midnight)}).{more}", to_midnight, user_level=False)


async def usage(db: AsyncSession, user_id: int) -> dict:
    s, now = settings, _now()
    n_day, in_day, out_day = await _totals(db, _day_start(now), user_id)
    n_month, _, _ = await _totals(db, _month_start(now), user_id)
    from src.models.db import User
    user = await db.get(User, user_id)
    cap = (lambda v: None) if user and user.role == "admin" else (lambda v: v)  # admins have no own allowance
    return {
        "requests_today": n_day, "requests_today_limit": cap(s.zerx_user_max_requests_per_day),
        "requests_this_month": n_month, "requests_month_limit": cap(s.zerx_user_max_requests_per_month),
        "input_tokens_today": in_day, "input_tokens_today_limit": cap(s.zerx_user_max_input_tokens_per_day),
        "output_tokens_today": out_day, "output_tokens_today_limit": cap(s.zerx_user_max_output_tokens_per_day),
        "daily_reset_at": (_day_start(now) + timedelta(days=1)).isoformat() + "Z",
        "monthly_reset_at": _next_month(now).isoformat() + "Z",
    }


# ─── Concurrency ─────────────────────────────────────────────────────────────
# ponytail: per process; fine on one instance, move to Postgres advisory locks or Redis when scaling out
_in_flight: dict[int, int] = defaultdict(int)


@asynccontextmanager
async def slot(user_id: int):
    limit = settings.zerx_user_max_concurrent_requests
    if limit and _in_flight[user_id] >= limit:
        raise LimitError(f"You already have {limit} replies in progress. Wait for one to finish and try again.", 5)
    _in_flight[user_id] += 1
    try:
        yield
    finally:
        _in_flight[user_id] -= 1
        if not _in_flight[user_id]:
            del _in_flight[user_id]


# ─── Recording ───────────────────────────────────────────────────────────────

async def record(*, user_id: int, request_id: str, model_id: str, provider: str, task_type: str | None,
                 input_tokens: int, output_tokens: int, latency_ms: int, fallback: bool, error: str | None) -> None:
    """One row per user request. Never raises: losing a usage row must not break a chat reply."""
    try:
        async with AsyncSessionLocal() as db:
            db.add(UsageRecord(
                user_id=user_id, request_id=request_id, model_id=model_id, provider=provider, task_type=task_type,
                input_tokens=input_tokens, output_tokens=output_tokens, latency_ms=latency_ms,
                fallback_occurred=fallback, error=(error or None) and error[:500],
            ))
            await db.commit()
    except Exception as e:
        logger.error("Could not record usage for request %s: %s", request_id, e)


async def restore_provider_counters() -> None:
    """After a restart, rebuild today's per-provider / per-model request counts from the database,
    so providers whose free daily quota is already spent are not retried until midnight UTC."""
    from src.providers import provider_state
    from src.quota.quota_manager import quota_manager
    # ponytail: counts one row per request, not per fallback attempt, so it can undercount slightly
    try:
        async with AsyncSessionLocal() as db:
            rows = (await db.execute(
                select(UsageRecord.provider, UsageRecord.model_id, func.count(UsageRecord.id))
                .where(UsageRecord.created_at >= _day_start(_now()), _counted)
                .group_by(UsageRecord.provider, UsageRecord.model_id)
            )).all()
    except Exception as e:
        logger.error("Could not restore provider counters: %s", e)
        return
    for provider, model_id, n in rows:
        st = provider_state.state(provider)
        st._roll_day()
        st.requests_today += n
        quota_manager._get_provider_state(model_id).requests_used += n
    if rows:
        logger.info("Restored today's provider usage from DB: %d requests", sum(r[2] for r in rows))
