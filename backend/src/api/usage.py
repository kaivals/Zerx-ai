"""
User-facing usage endpoint — shows the current user's own daily quota.
"""
from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession
from src.api.connections import openrouter_free_today, personal_keys
from src.auth.dependencies import get_current_user
from src.config.settings import settings
from src.models.db import User, get_db
from src.quota import fair_use

router = APIRouter(prefix="/usage", tags=["usage"])


@router.get("/me")
async def get_my_usage(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The current user's own usage today / this month, their limits, and when they reset.
    `own_today`: the free allowance left on their own connected OpenRouter account, if any."""
    out = await fair_use.usage(db, current_user.id)
    conn = (await personal_keys(db, current_user.id)).get("openrouter")
    out["own_today"] = await openrouter_free_today(conn[0]) if conn else None
    from src.api import web_search
    out["web_search"] = web_search.tavily_on()  # shows the Web (Tavily) button
    out["owl_search"] = settings.zerx_own_search  # shows the Owl button
    return out
