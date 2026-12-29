"""
Internal ZERX API tokens: issuing, verifying, scopes and per-token rate limits.

Tokens are `zerx_live_<random>`; only their SHA-256 lives in the DB (they carry
~384 bits of entropy, so a slow hash adds nothing). JWT auth is unaffected —
`get_current_user` routes `zerx_` bearer values here and everything else to JWT.
"""
from __future__ import annotations

import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.security import generate_api_token, hash_api_token
from src.models.db import APIToken, User

TOKEN_PREFIX = "zerx_"
ALL_SCOPES = ("chat", "files", "usage", "search")
DEFAULT_EXPIRY_DAYS = 90
MAX_EXPIRY_DAYS = 365
DEFAULT_RATE_LIMIT = 60
MAX_ACTIVE_TOKENS = 10
LAST_USED_WRITE_INTERVAL = timedelta(minutes=1)

# Route prefix → scope needed. Anything not listed is closed to API tokens
# (admin, token management, logout/refresh): default-deny.
ROUTE_SCOPES = {
    "/api/chat/": "chat",
    "/api/files/": "files",
    "/api/usage/": "usage",
    "/api/owl/": "search",  # Owl's search API (Tavily-compatible)
    "/api/auth/me": None,  # any valid token may identify itself
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # DB stores naive UTC


def is_api_token(raw: str) -> bool:
    return raw.startswith(TOKEN_PREFIX)


async def issue_token(
    db: AsyncSession,
    user_id: int,
    name: str,
    scopes: list[str] | None = None,
    expires_in_days: int = DEFAULT_EXPIRY_DAYS,
    rate_limit_per_minute: int = DEFAULT_RATE_LIMIT,
) -> tuple[APIToken, str]:
    """Create a token row; returns (row, raw). The raw value is never stored."""
    raw, token_hash = generate_api_token()
    token = APIToken(
        user_id=user_id,
        name=name,
        token_hash=token_hash,
        token_prefix=raw[:16],
        scopes=",".join(scopes or ALL_SCOPES),
        rate_limit_per_minute=rate_limit_per_minute,
        expires_at=_utcnow() + timedelta(days=expires_in_days),
    )
    db.add(token)
    await db.flush()
    return token, raw


# ponytail: per-process sliding window; move to Redis/Postgres when running >1 worker
_hits: dict[int, deque[float]] = defaultdict(deque)


def _check_rate_limit(token: APIToken) -> None:
    now = time.monotonic()
    q = _hits[token.id]
    while q and now - q[0] >= 60:
        q.popleft()
    if len(q) >= token.rate_limit_per_minute:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="API token rate limit exceeded",
            headers={"Retry-After": str(int(60 - (now - q[0])) + 1)},
        )
    q.append(now)


def _required_scope(request: Request) -> tuple[bool, str | None]:
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    for prefix, scope in ROUTE_SCOPES.items():
        if path.startswith(prefix):
            return True, scope
    return False, None


async def user_from_api_token(raw: str, request: Request, db: AsyncSession) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid, revoked or expired API token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    token = (await db.execute(
        select(APIToken).where(APIToken.token_hash == hash_api_token(raw))
    )).scalar_one_or_none()
    now = _utcnow()
    if not token or not token.is_active or (token.expires_at and token.expires_at <= now):
        raise unauthorized

    allowed, scope = _required_scope(request)
    if not allowed:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail="This endpoint requires a signed-in session, not an API token")
    if scope and scope not in token.scope_list:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail=f"API token is missing the '{scope}' scope")

    user = (await db.execute(
        select(User).where(User.id == token.user_id, User.is_active == True)  # noqa: E712
    )).scalar_one_or_none()
    if not user:
        raise unauthorized

    _check_rate_limit(token)

    if not token.last_used_at or now - token.last_used_at >= LAST_USED_WRITE_INTERVAL:
        token.last_used_at = now
        await db.commit()

    request.state.api_token_id = token.id
    return user
