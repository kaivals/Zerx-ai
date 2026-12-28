"""
Personal provider connections: a user links their own free provider account, so their chats use
their own free quota instead of the platform's shared one.

Only OpenRouter offers an official one-click flow (OAuth PKCE: the user approves on openrouter.ai and
OpenRouter hands ZERX a key for that user's own account). Groq and Gemini have no equivalent.

The PKCE verifier travels inside `state`, encrypted and time-limited, so the flow needs no server-side
session and works across restarts; someone who sees the callback URL still can't use the code.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
from urllib.parse import urlencode, urlparse

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.auth.dependencies import get_current_user
from src.config.settings import settings
from src.models.db import ProviderConnection, User, get_db
from src.providers.base import ProviderError, RateLimitError
from src.providers.provider_registry import USER_PROVIDERS, user_adapter

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/connections", tags=["connections"])

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_EXCHANGE_URL = "https://openrouter.ai/api/v1/auth/keys"
STATE_TTL = 600  # OpenRouter's codes expire 10 minutes after issue
EXPIRED = "This connection attempt has expired or isn't yours. Please click Connect again."


def _fernet() -> Fernet:
    # ponytail: by default derived from ZERX_SECRET_KEY, so rotating that key disconnects everyone
    # (each user reconnects in one click). Set ZERX_ENCRYPTION_KEY to decouple them.
    secret = (settings.zerx_encryption_key or settings.zerx_secret_key).encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"zerx-connections:" + secret).digest()))


async def personal_keys(db: AsyncSession, user_id: int) -> dict[str, tuple[str, str | None]]:
    """provider → (the user's own decrypted key, chosen model or None for automatic), newest connection
    first: that's the order they're tried in. Server-side only; never returned by any endpoint."""
    if not settings.zerx_user_connections:
        return {}
    out = {}
    rows = await db.execute(select(ProviderConnection).where(ProviderConnection.user_id == user_id,
                                                             ProviderConnection.provider != "gmail")  # not an AI key
                            .order_by(ProviderConnection.created_at.desc(), ProviderConnection.id.desc()))
    for c in rows.scalars():
        try:
            out[c.provider] = (_fernet().decrypt(c.encrypted_key.encode()).decode(), c.model_id)
        except InvalidToken:
            logger.warning("User %s: %s connection can't be decrypted (key rotated?); ignoring it", user_id, c.provider)
    return out


async def openrouter_free_today(key: str) -> dict | None:
    """The account's free-model allowance today, from OpenRouter (key info; uses no quota)."""
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://openrouter.ai/api/v1/key", headers={"Authorization": f"Bearer {key}"})
        d = r.json()["data"]["free_model_daily_requests"]
        return {"used": int(d["used"]), "limit": int(d["limit"]), "remaining": int(d["remaining"])}
    except Exception as e:  # unreachable, revoked key, or the field changed: just show nothing
        logger.info("OpenRouter key info unavailable: %s", type(e).__name__)
        return None


def _enabled() -> None:
    if not settings.zerx_user_connections:
        raise HTTPException(404, "Personal connections are turned off on this server.")


def _out(c: ProviderConnection) -> dict:
    return {"provider": c.provider, "key_hint": c.key_hint, "model_id": c.model_id,
            "connected_at": c.created_at.isoformat() + "Z" if c.created_at else None}


@router.get("")
async def list_connections(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    rows = await db.execute(select(ProviderConnection).where(ProviderConnection.user_id == user.id,
                                                             ProviderConnection.provider != "gmail"))  # see /gmail
    return {"enabled": settings.zerx_user_connections, "connections": [_out(c) for c in rows.scalars()]}


class StartBody(BaseModel):
    callback_url: str = Field(max_length=500)


@router.post("/openrouter/start")
async def start_openrouter(body: StartBody, user: User = Depends(get_current_user)):
    _enabled()
    u = urlparse(body.callback_url)
    if not (u.scheme == "https" or (u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1"))):
        raise HTTPException(400, "callback_url must be https (or http on localhost)")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = _fernet().encrypt(json.dumps({"u": user.id, "v": verifier}).encode()).decode()
    query = urlencode({"callback_url": body.callback_url, "code_challenge": challenge,
                       "code_challenge_method": "S256", "state": state, "key_label": "ZERX"})
    return {"url": f"{OPENROUTER_AUTH_URL}?{query}"}


async def _exchange(code: str, verifier: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(OPENROUTER_EXCHANGE_URL, json={
                "code": code, "code_verifier": verifier, "code_challenge_method": "S256"})
    except httpx.HTTPError as e:
        logger.warning("OpenRouter key exchange unreachable: %s", type(e).__name__)
        raise HTTPException(502, "Couldn't reach OpenRouter. Please try again in a minute.")
    key = r.json().get("key") if r.status_code == 200 else None
    if not isinstance(key, str) or not key:
        logger.warning("OpenRouter key exchange refused: HTTP %s", r.status_code)  # body may echo the code
        raise HTTPException(400, "OpenRouter didn't accept this connection (it may have expired). "
                                 "Please click Connect again.")
    return key


class FinishBody(BaseModel):
    code: str = Field(min_length=1, max_length=500)
    state: str = Field(min_length=1, max_length=2000)


@router.post("/openrouter/finish")
async def finish_openrouter(body: FinishBody, db: AsyncSession = Depends(get_db),
                            user: User = Depends(get_current_user)):
    _enabled()
    try:
        data = json.loads(_fernet().decrypt(body.state.encode(), ttl=STATE_TTL))
    except (InvalidToken, ValueError):
        raise HTTPException(400, EXPIRED)
    if data.get("u") != user.id:  # a state started by another account
        raise HTTPException(400, EXPIRED)
    key = await _exchange(body.code, data["v"])

    conn = (await db.execute(select(ProviderConnection).where(
        ProviderConnection.user_id == user.id, ProviderConnection.provider == "openrouter"))).scalar_one_or_none()
    if conn is None:
        conn = ProviderConnection(user_id=user.id, provider="openrouter")
        db.add(conn)
    conn.encrypted_key = _fernet().encrypt(key.encode()).decode()
    conn.key_hint = "…" + key[-4:]
    await db.commit()
    await db.refresh(conn)
    logger.info("User %s connected their OpenRouter account", user.id)
    return _out(conn)


@router.delete("/{provider}", status_code=204)
async def disconnect(provider: str, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    conn = (await db.execute(select(ProviderConnection).where(
        ProviderConnection.user_id == user.id, ProviderConnection.provider == provider))).scalar_one_or_none()
    if conn is None:
        raise HTTPException(404, "Not connected")
    await db.delete(conn)
    await db.commit()


# ─── Paste-your-key connectors (Gemini, Groq, Claude, OpenAI, and OpenRouter by key) ──────────────────

NOT_CHAT = ("embed", "tts", "whisper", "transcribe", "audio", "realtime", "image", "imagen", "veo", "aqa",
            "guard", "moderation", "dall-e", "speech", "lyria", "native-audio")


class KeyBody(BaseModel):
    key: str | None = Field(default=None, max_length=500)  # omit to use the stored key


class SaveBody(KeyBody):
    model: str = Field(min_length=1, max_length=200)


def _provider(provider: str) -> str:
    _enabled()
    if provider not in USER_PROVIDERS:
        raise HTTPException(404, "Unknown provider")
    return provider


async def _stored(db: AsyncSession, user_id: int, provider: str) -> ProviderConnection | None:
    return (await db.execute(select(ProviderConnection).where(
        ProviderConnection.user_id == user_id, ProviderConnection.provider == provider))).scalar_one_or_none()


async def _models_for(provider: str, key: str) -> list[dict]:
    """List the account's chat models. Free for every provider (no tokens), and proves the key works."""
    adapter = user_adapter(provider, key)
    try:
        found = await adapter.list_models()
    except RateLimitError:
        raise HTTPException(429, "The provider is rate-limiting this key right now. Try again in a minute.")
    except ProviderError as e:
        logger.info("Key check failed for %s: %s", provider, type(e).__name__)
        raise HTTPException(400, "This key didn't work. Check that you copied all of it, and that it's active."
                            if getattr(e, "auth", False) else "Couldn't reach the provider to check this key. Try again.")
    finally:
        await adapter.aclose()
    models = [{"id": d.model_id, "name": d.display_name, "context": d.context_window}
              for d in found if not any(w in d.model_id.lower() for w in NOT_CHAT)]
    if provider == "openrouter":  # by-key OpenRouter: free variants only, same rule as everywhere else
        models = [m for m in models if m["id"].endswith(":free")]
    return sorted(models, key=lambda m: m["id"])


@router.post("/{provider}/models")
async def list_provider_models(provider: str, body: KeyBody, db: AsyncSession = Depends(get_db),
                               user: User = Depends(get_current_user)):
    provider = _provider(provider)
    key = (body.key or "").strip()
    if not key:
        conn = await _stored(db, user.id, provider)
        if conn is None:
            raise HTTPException(400, "Paste your key first.")
        key = _fernet().decrypt(conn.encrypted_key.encode()).decode()
    return {"models": await _models_for(provider, key)}


@router.put("/{provider}")
async def save_connection(provider: str, body: SaveBody, db: AsyncSession = Depends(get_db),
                          user: User = Depends(get_current_user)):
    provider = _provider(provider)
    conn = await _stored(db, user.id, provider)
    key = (body.key or "").strip() or (conn and _fernet().decrypt(conn.encrypted_key.encode()).decode())
    if not key:
        raise HTTPException(400, "Paste your key first.")
    if body.model not in {m["id"] for m in await _models_for(provider, key)}:
        raise HTTPException(400, "That model isn't available on this key. Pick one from the list.")
    if conn is None:
        conn = ProviderConnection(user_id=user.id, provider=provider)
        db.add(conn)
    conn.encrypted_key = _fernet().encrypt(key.encode()).decode()
    conn.key_hint = "…" + key[-4:]
    conn.model_id = body.model
    await db.commit()
    await db.refresh(conn)
    logger.info("User %s connected %s by key", user.id, provider)
    return _out(conn)
