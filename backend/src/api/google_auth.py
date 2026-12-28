"""
Sign in with Google (OpenID Connect, server-side authorization-code flow). Scopes: openid email profile.

GET /api/auth/google/start     → redirect to Google
GET /api/auth/google/callback  → create or find the user, set the usual refresh cookie, redirect to the app

Login only: it gives ZERX no access to the user's Google data or AI quota.
"""
from __future__ import annotations

import logging
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from jose import jwt
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.auth import set_refresh_cookie
from src.auth.api_tokens import issue_token
from src.auth.security import create_refresh_token, hash_password, refresh_token_expires_at
from src.config.settings import settings
from src.models.db import APIToken, RefreshToken, User, get_db

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth/google", tags=["auth"])

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
STATE_COOKIE = "zerx_google_state"
ISSUERS = {"https://accounts.google.com", "accounts.google.com"}


def enabled() -> bool:
    return bool(settings.zerx_google_client_id and settings.zerx_google_client_secret)


def _redirect_uri() -> str:
    return f"{settings.public_url}/api/auth/google/callback"


def _fail(code: str) -> RedirectResponse:
    r = RedirectResponse(f"/login?error={code}", status_code=303)
    r.delete_cookie(STATE_COOKIE, path="/api/auth/google")
    return r


@router.get("/start")
async def start():
    if not enabled():
        return _fail("google_off")
    state = secrets.token_urlsafe(32)
    r = RedirectResponse(AUTH_URL + "?" + urlencode({
        "client_id": settings.zerx_google_client_id, "redirect_uri": _redirect_uri(), "response_type": "code",
        "scope": "openid email profile", "state": state, "prompt": "select_account",
    }), status_code=303)
    # Lax, not Strict: it must come back on the top-level redirect from Google. Binds the flow to this browser
    # (stops login CSRF: someone else's callback link can't sign you into their account).
    r.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, secure=settings.is_production,
                 samesite="lax", path="/api/auth/google")
    return r


async def _id_claims(code: str) -> dict | None:
    """Exchange the code. The ID token comes straight from Google's token endpoint over TLS, authenticated
    with our client secret, so per Google's OIDC guide its signature needn't be re-verified; claims still are."""
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(TOKEN_URL, data={
                "code": code, "client_id": settings.zerx_google_client_id,
                "client_secret": settings.zerx_google_client_secret,
                "redirect_uri": _redirect_uri(), "grant_type": "authorization_code"})
        if r.status_code != 200:
            logger.warning("Google token exchange refused: HTTP %s", r.status_code)
            return None
        claims = jwt.get_unverified_claims(r.json()["id_token"])
    except Exception as e:
        logger.warning("Google token exchange failed: %s", type(e).__name__)
        return None
    if (claims.get("aud") != settings.zerx_google_client_id or claims.get("iss") not in ISSUERS
            or int(claims.get("exp", 0)) < time.time() or not claims.get("sub")):
        logger.warning("Google ID token rejected (aud/iss/exp)")
        return None
    return claims


@router.get("/callback")
async def callback(request: Request, db: AsyncSession = Depends(get_db)):
    q = request.query_params
    if not enabled():
        return _fail("google_off")
    if q.get("error"):  # the user pressed Cancel on Google's screen
        return _fail("google_cancelled")
    state = request.cookies.get(STATE_COOKIE)
    if not state or not q.get("state") or not secrets.compare_digest(state, q["state"]) or not q.get("code"):
        return _fail("google_expired")
    claims = await _id_claims(q["code"])
    if not claims:
        return _fail("google_failed")
    if not claims.get("email") or claims.get("email_verified") is not True:
        return _fail("google_unverified")
    sub, email = claims["sub"], claims["email"].lower()

    user = (await db.execute(select(User).where(User.google_sub == sub))).scalar_one_or_none()
    if user is None:
        user = (await db.execute(select(User).where(func.lower(User.email) == email))).scalar_one_or_none()
        if user is not None:
            # Google has proven this person owns the address. ZERX never verified the email of a password
            # sign-up, so whoever set that password may not be its owner: retire the password, sessions and API tokens
            # so nobody keeps a way into the account the owner is now using.
            user.google_sub = sub
            user.hashed_password = hash_password(secrets.token_urlsafe(32))
            await db.execute(delete(RefreshToken).where(RefreshToken.user_id == user.id))
            await db.execute(update(APIToken).where(APIToken.user_id == user.id).values(is_active=False))
            logger.info("Linked Google sign-in to existing user %s", user.id)
        elif not settings.zerx_allow_registration:
            return _fail("registration_closed")
        else:
            first = (await db.execute(select(User.id).limit(1))).first() is None
            user = User(email=email, google_sub=sub, hashed_password=hash_password(secrets.token_urlsafe(32)),
                        display_name=(claims.get("name") or email.split("@")[0])[:100],
                        role="admin" if first else "user")
            db.add(user)
            await db.flush()
            await issue_token(db, user.id, "Default")
            logger.info("New user registered via Google: id=%d", user.id)
    if not user.is_active:
        return _fail("google_failed")

    raw, hashed = create_refresh_token()
    db.add(RefreshToken(user_id=user.id, token_hash=hashed, expires_at=refresh_token_expires_at()))
    await db.commit()
    r = RedirectResponse("/", status_code=303)  # the app restores the session from the refresh cookie
    set_refresh_cookie(r, raw)
    r.delete_cookie(STATE_COOKIE, path="/api/auth/google")
    return r
