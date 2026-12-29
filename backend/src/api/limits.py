"""
Limits an admin can change from the app (Admin → Limits), saved in the database and applied at once.

Each limit is a field of `settings`; a saved value overrides the env/default one and survives restarts
(loaded at startup). Only the fields listed in FIELDS can be changed, each within its min and max.
ponytail: applied to this process's settings; with several instances, reload them (or read from the DB) per request.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.dependencies import get_admin_user
from src.config.settings import settings
from src.models.db import AppSetting, AsyncSessionLocal, User, get_db

router = APIRouter(prefix="/admin/limits", tags=["admin"])

# (group, key, label, help, min, max)
FIELDS = [
    ("Chat · each user", "zerx_user_max_requests_per_day", "Messages per day", "Free messages each user can send per day. Admins have no limit.", 1, 10000),
    ("Chat · each user", "zerx_user_max_requests_per_month", "Messages per month", "", 1, 300000),
    ("Chat · each user", "zerx_user_max_input_tokens_per_request", "Context window (tokens)", "How much of the conversation the model reads per message. Bigger remembers more but uses more of the Cloudflare budget.", 1000, 32000),
    ("Chat · each user", "zerx_user_max_output_tokens_per_request", "Reply length (tokens)", "Longest answer per message. ~750 words per 1,000 tokens.", 128, 8000),
    ("Chat · each user", "zerx_user_max_input_tokens_per_day", "Input tokens per day", "", 1000, 5_000_000),
    ("Chat · each user", "zerx_user_max_output_tokens_per_day", "Output tokens per day", "", 1000, 1_000_000),
    ("Chat · each user", "zerx_user_max_concurrent_requests", "Replies at the same time", "Chats one user can run at once (tabs, devices).", 1, 10),
    ("Images", "zerx_user_max_images_per_day", "Images per user per day", "", 0, 500),
    ("Images", "zerx_admin_max_images_per_day", "Images per admin per day", "", 0, 1000),
    ("Images", "zerx_platform_max_images_per_day", "Images per day, all users", "Each image uses about 170 neurons of the Cloudflare budget.", 0, 5000),
    ("Web search (Tavily)", "zerx_tavily_on", "Tavily on", "Off: ZERX searches only with Owl, its own search engine.", 0, 1),
    ("Web search (Tavily)", "zerx_search_user_per_day", "Searches per user per day", "", 0, 1000),
    ("Web search (Tavily)", "zerx_search_platform_per_day", "Searches per day, all users", "Tavily's free plan is 1,000 a month: 30 a day stays inside it.", 0, 10000),
    ("Agent", "zerx_agent_max_tool_calls", "Tool calls per answer", "How many times the agent may search or read mail before it must answer. Each one is another model call.", 0, 8),
    ("Shared capacity", "zerx_platform_max_requests_per_day", "Messages per day, all users", "", 1, 1_000_000),
    ("Shared capacity", "zerx_workers_ai_neurons_per_day", "Cloudflare neurons per day for ZERX", "The free allowance is 10,000 a day for your whole Cloudflare account, shared with your other projects. Above 10,000 Cloudflare bills you.", 0, 1_000_000),
]
KEYS = {f[1] for f in FIELDS}
DEFAULTS = {k: getattr(settings, k) for k in KEYS}  # env/default values, before any saved override


async def load() -> None:
    """At startup: apply the limits saved in the database."""
    async with AsyncSessionLocal() as db:
        for row in (await db.execute(select(AppSetting))).scalars():
            if row.key in KEYS:
                setattr(settings, row.key, row.value)


def _out() -> dict:
    groups: dict[str, list] = {}
    for group, key, label, help_, lo, hi in FIELDS:
        groups.setdefault(group, []).append({"key": key, "label": label, "help": help_, "value": getattr(settings, key),
                                             "default": DEFAULTS[key], "min": lo, "max": hi})
    return {"groups": [{"name": g, "fields": f} for g, f in groups.items()]}


@router.get("")
async def get_limits(_: User = Depends(get_admin_user)):
    return _out()


class LimitsIn(BaseModel):
    values: dict[str, int]


@router.put("")
async def save_limits(body: LimitsIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_admin_user)):
    bounds = {f[1]: (f[4], f[5], f[2]) for f in FIELDS}
    for key, value in body.values.items():
        if key not in KEYS:
            raise HTTPException(400, f"Unknown limit: {key}")
        lo, hi, label = bounds[key]
        if not lo <= value <= hi:
            raise HTTPException(400, f"{label} must be between {lo:,} and {hi:,}.")
    for key, value in body.values.items():
        row = await db.get(AppSetting, key)
        if value == DEFAULTS[key]:
            if row:
                await db.delete(row)  # back to the default: keep the table to real overrides
        elif row:
            row.value, row.updated_at = value, datetime.utcnow()
        else:
            db.add(AppSetting(key=key, value=value))
    await db.commit()
    for key, value in body.values.items():
        setattr(settings, key, value)
    return _out()
