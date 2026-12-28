"""
Authentication endpoints: register, login, refresh, logout, me.
"""
import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, status, Response, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, EmailStr, field_validator

from src.models.db import get_db, User, RefreshToken
from src.auth.security import (
    hash_password, verify_password,
    create_access_token, create_refresh_token,
    hash_refresh_token, refresh_token_expires_at,
)
from src.auth.api_tokens import issue_token
from src.auth.dependencies import get_current_user
from src.config.settings import settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "zerx_refresh"
# Scoped to /api/auth so it reaches both /refresh and /logout (logout must see it to revoke it server-side).
REFRESH_COOKIE_PATH = "/api/auth"
LEGACY_COOKIE_PATH = "/api/auth/refresh"  # cookies issued before the path was widened


# ─── Schemas ─────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    display_name: str = ""

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class UserResponse(BaseModel):
    id: int
    email: str
    display_name: str | None
    role: str
    created_at: datetime


# ─── Helpers ─────────────────────────────────────────────────────────────────

def set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        key=REFRESH_COOKIE,
        value=raw_token,
        httponly=True,
        secure=settings.is_production,
        samesite="strict",
        max_age=60 * 60 * 24 * 7,  # 7 days
        path=REFRESH_COOKIE_PATH,
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(key=REFRESH_COOKIE, path=REFRESH_COOKIE_PATH)
    response.delete_cookie(key=REFRESH_COOKIE, path=LEGACY_COOKIE_PATH)


# ─── Routes ──────────────────────────────────────────────────────────────────

@router.post("/register", response_model=TokenResponse, status_code=201)
async def register(body: RegisterRequest, response: Response, db: AsyncSession = Depends(get_db)):
    if not settings.zerx_allow_registration:
        raise HTTPException(status_code=403, detail="Registration is currently closed")

    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    # First user becomes admin
    count_result = await db.execute(select(User))
    is_first = count_result.first() is None

    user = User(
        email=body.email,
        hashed_password=hash_password(body.password),
        display_name=body.display_name or body.email.split("@")[0],
        role="admin" if is_first else "user",
    )
    db.add(user)
    await db.commit()
    await db.refresh(user)

    # Auto-provision a default API token. Its raw value is discarded here; the
    # user reveals a usable value by regenerating it (only hashes are stored).
    await issue_token(db, user.id, "Default")

    raw, hashed = create_refresh_token()
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=hashed,
        expires_at=refresh_token_expires_at(),
    ))
    await db.commit()

    logger.info("New user registered: id=%d (API token provisioned)", user.id)

    set_refresh_cookie(response, raw)
    return TokenResponse(access_token=create_access_token(user.id, user.email, user.role))


# Failed-login throttle per email: slows password guessing without locking anyone out for long.
# ponytail: in-process, so per server instance; move to Postgres/Redis when running more than one instance
LOGIN_MAX_FAILURES = 10
LOGIN_WINDOW_SECONDS = 15 * 60
_login_failures: dict[str, deque] = defaultdict(deque)


def _recent_failures(email: str) -> deque:
    q = _login_failures[email]
    now = time.monotonic()
    while q and now - q[0] >= LOGIN_WINDOW_SECONDS:
        q.popleft()
    return q


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    email = body.email.lower()
    failures = _recent_failures(email)
    if len(failures) >= LOGIN_MAX_FAILURES:
        retry = int(LOGIN_WINDOW_SECONDS - (time.monotonic() - failures[0])) + 1
        raise HTTPException(status_code=429, detail="Too many failed sign-in attempts. Try again later.",
                            headers={"Retry-After": str(retry)})

    result = await db.execute(select(User).where(User.email == body.email, User.is_active == True))
    user = result.scalar_one_or_none()

    if not user or not verify_password(body.password, user.hashed_password):
        failures.append(time.monotonic())
        raise HTTPException(status_code=401, detail="Invalid credentials")
    _login_failures.pop(email, None)

    raw, hashed = create_refresh_token()
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=hashed,
        expires_at=refresh_token_expires_at(),
    ))
    await db.commit()

    set_refresh_cookie(response, raw)
    return TokenResponse(access_token=create_access_token(user.id, user.email, user.role))


@router.post("/refresh", response_model=TokenResponse)
async def refresh(request: Request, response: Response, db: AsyncSession = Depends(get_db)):
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw:
        raise HTTPException(status_code=401, detail="No refresh token")

    token_hash = hash_refresh_token(raw)
    result = await db.execute(
        select(RefreshToken).where(RefreshToken.token_hash == token_hash)
    )
    stored = result.scalar_one_or_none()

    now = datetime.now(timezone.utc)
    if not stored or stored.expires_at.replace(tzinfo=timezone.utc) < now:
        clear_refresh_cookie(response)
        raise HTTPException(status_code=401, detail="Refresh token expired or invalid")

    user_result = await db.execute(select(User).where(User.id == stored.user_id, User.is_active == True))
    user = user_result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    # Rotate: delete old, issue new
    await db.delete(stored)
    new_raw, new_hashed = create_refresh_token()
    db.add(RefreshToken(
        user_id=user.id,
        token_hash=new_hashed,
        expires_at=refresh_token_expires_at(),
    ))
    await db.commit()

    set_refresh_cookie(response, new_raw)
    return TokenResponse(access_token=create_access_token(user.id, user.email, user.role))


@router.post("/logout")
async def logout(
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    raw = request.cookies.get(REFRESH_COOKIE)
    if raw:
        token_hash = hash_refresh_token(raw)
        result = await db.execute(
            select(RefreshToken).where(
                RefreshToken.token_hash == token_hash,
                RefreshToken.user_id == current_user.id,
            )
        )
        stored = result.scalar_one_or_none()
        if stored:
            await db.delete(stored)
            await db.commit()

    clear_refresh_cookie(response)
    return {"detail": "Logged out"}


@router.get("/options")
async def options():
    """Which sign-in methods the login page should show."""
    from src.api.google_auth import enabled
    return {"google": enabled(), "registration": settings.zerx_allow_registration}


@router.get("/me", response_model=UserResponse)
async def me(current_user: User = Depends(get_current_user)):
    return UserResponse(
        id=current_user.id,
        email=current_user.email,
        display_name=current_user.display_name,
        role=current_user.role,
        created_at=current_user.created_at,
    )
