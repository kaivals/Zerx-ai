"""
API token management for the signed-in user.
JWT-only: the default-deny scope map in src.auth.api_tokens keeps API tokens
out of here, so a leaked token cannot mint or revoke tokens.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.api_tokens import (
    ALL_SCOPES, DEFAULT_EXPIRY_DAYS, DEFAULT_RATE_LIMIT, MAX_ACTIVE_TOKENS, MAX_EXPIRY_DAYS, issue_token,
)
from src.auth.dependencies import get_current_user
from src.models.db import APIToken, User, get_db

router = APIRouter(prefix="/tokens", tags=["tokens"])


class TokenOut(BaseModel):
    id: int
    name: str
    token_prefix: str
    scopes: list[str]
    rate_limit_per_minute: int
    expires_at: datetime | None
    last_used_at: datetime | None
    created_at: datetime


class TokenCreated(BaseModel):
    token: TokenOut
    api_token: str  # shown once; only its hash is stored


class CreateTokenRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    scopes: list[str] = Field(default_factory=lambda: list(ALL_SCOPES), min_length=1)
    expires_in_days: int = Field(DEFAULT_EXPIRY_DAYS, ge=1, le=MAX_EXPIRY_DAYS)
    rate_limit_per_minute: int = Field(DEFAULT_RATE_LIMIT, ge=1, le=600)

    @field_validator("scopes")
    @classmethod
    def known_scopes(cls, v: list[str]) -> list[str]:
        unknown = set(v) - set(ALL_SCOPES)
        if unknown:
            raise ValueError(f"Unknown scopes: {sorted(unknown)}. Allowed: {list(ALL_SCOPES)}")
        return sorted(set(v))


class RegenerateRequest(BaseModel):
    expires_in_days: int = Field(DEFAULT_EXPIRY_DAYS, ge=1, le=MAX_EXPIRY_DAYS)


def _out(t: APIToken) -> TokenOut:
    return TokenOut(
        id=t.id, name=t.name, token_prefix=t.token_prefix, scopes=t.scope_list,
        rate_limit_per_minute=t.rate_limit_per_minute, expires_at=t.expires_at,
        last_used_at=t.last_used_at, created_at=t.created_at,
    )


async def _owned_active(db: AsyncSession, token_id: int, user_id: int) -> APIToken:
    t = (await db.execute(select(APIToken).where(
        APIToken.id == token_id, APIToken.user_id == user_id, APIToken.is_active == True,  # noqa: E712
    ))).scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail="Token not found")
    return t


async def _created(db: AsyncSession, token: APIToken, raw: str) -> TokenCreated:
    await db.commit()
    await db.refresh(token)
    return TokenCreated(token=_out(token), api_token=raw)


@router.get("", response_model=list[TokenOut])
async def list_tokens(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (await db.execute(select(APIToken).where(
        APIToken.user_id == user.id, APIToken.is_active == True,  # noqa: E712
    ).order_by(APIToken.created_at, APIToken.id))).scalars().all()
    return [_out(t) for t in rows]


@router.post("", response_model=TokenCreated, status_code=201)
async def create_token(
    body: CreateTokenRequest, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user),
):
    active = (await db.execute(select(func.count()).select_from(APIToken).where(
        APIToken.user_id == user.id, APIToken.is_active == True,  # noqa: E712
    ))).scalar_one()
    if active >= MAX_ACTIVE_TOKENS:
        raise HTTPException(status_code=400, detail=f"At most {MAX_ACTIVE_TOKENS} active tokens; revoke one first")
    token, raw = await issue_token(db, user.id, body.name, body.scopes,
                                   body.expires_in_days, body.rate_limit_per_minute)
    return await _created(db, token, raw)


@router.post("/{token_id}/regenerate", response_model=TokenCreated)
async def regenerate_token(
    token_id: int,
    body: RegenerateRequest | None = None,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Revoke the token and issue a replacement with the same name, scopes and rate limit."""
    old = await _owned_active(db, token_id, user.id)
    old.is_active = False
    token, raw = await issue_token(db, user.id, old.name, old.scope_list,
                                   (body or RegenerateRequest()).expires_in_days, old.rate_limit_per_minute)
    return await _created(db, token, raw)


@router.delete("/{token_id}")
async def revoke_token(token_id: int, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    t = await _owned_active(db, token_id, user.id)
    t.is_active = False
    await db.commit()
    return {"detail": "Token revoked"}
