"""Sign in with Google: CSRF state, ID-token claim checks, new users, linking existing accounts safely."""
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from jose import jwt
from sqlalchemy import select

from src.api import google_auth
from src.config.settings import settings
from src.models.db import APIToken, AsyncSessionLocal, User

CLIENT_ID = "test-client.apps.googleusercontent.com"


@pytest.fixture
def google(monkeypatch):
    monkeypatch.setattr(settings, "zerx_google_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "zerx_google_client_secret", "test-secret")
    claims = {}

    class FakeClient:
        def __init__(self, *a, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass

        async def post(self, url, data):
            assert url == google_auth.TOKEN_URL and data["client_secret"] == "test-secret"
            assert data["redirect_uri"].endswith("/api/auth/google/callback")
            token = jwt.encode({"iss": "https://accounts.google.com", "aud": CLIENT_ID,
                                "exp": int(time.time()) + 300, "email_verified": True, **claims}, "k")
            return httpx.Response(200, json={"id_token": token})
    monkeypatch.setattr(google_auth.httpx, "AsyncClient", FakeClient)
    return claims


async def sign_in(client, claims, **override):
    claims.clear()
    claims.update(override)
    r = await client.get("/api/auth/google/start")
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert r.headers["location"].startswith("https://accounts.google.com/") and q["scope"] == ["openid email profile"]
    return await client.get(f"/api/auth/google/callback?code=abc&state={q['state'][0]}")


async def me_via_cookie(client):
    t = (await client.post("/api/auth/refresh")).json()["access_token"]
    return (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {t}"})).json()


async def test_off_by_default(client):
    assert (await client.get("/api/auth/options")).json()["google"] is False
    r = await client.get("/api/auth/google/start")
    assert r.status_code == 303 and r.headers["location"] == "/login?error=google_off"


async def test_new_user_signs_in(client, google):
    r = await sign_in(client, google, sub="g-new-1", email="New.Person@gmail.com", name="New Person")
    assert r.status_code == 303 and r.headers["location"] == "/"
    me = await me_via_cookie(client)
    assert me["email"] == "new.person@gmail.com" and me["display_name"] == "New Person"
    async with AsyncSessionLocal() as db:  # same defaults as a password sign-up: an API token is provisioned
        u = (await db.execute(select(User).where(User.google_sub == "g-new-1"))).scalar_one()
        assert (await db.execute(select(APIToken).where(APIToken.user_id == u.id))).scalars().first()


async def test_state_must_match_this_browser(client, google):
    await client.get("/api/auth/google/start")
    r = await client.get("/api/auth/google/callback?code=abc&state=someone-elses-state")
    assert r.headers["location"] == "/login?error=google_expired"
    client.cookies.clear()
    r = await client.get("/api/auth/google/callback?code=abc&state=x")
    assert r.headers["location"] == "/login?error=google_expired"
    r = await client.get("/api/auth/google/callback?error=access_denied")
    assert r.headers["location"] == "/login?error=google_cancelled"


async def test_claims_are_checked(client, google):
    r = await sign_in(client, google, sub="g-bad", email="x@gmail.com", aud="someone-else")
    assert r.headers["location"] == "/login?error=google_failed"
    r = await sign_in(client, google, sub="g-bad", email="x@gmail.com", exp=int(time.time()) - 10)
    assert r.headers["location"] == "/login?error=google_failed"
    r = await sign_in(client, google, sub="g-unv", email="y@gmail.com", email_verified=False)
    assert r.headers["location"] == "/login?error=google_unverified"


async def test_existing_password_account_is_linked_and_secured(client, google):
    r = await client.post("/api/auth/register", json={"email": "owner@gmail.com", "password": "password123"})
    old_session = client.cookies.get("zerx_refresh")
    assert r.status_code == 201
    client.cookies.clear()

    r = await sign_in(client, google, sub="g-owner", email="owner@gmail.com")
    assert r.headers["location"] == "/"
    me = await me_via_cookie(client)
    assert me["email"] == "owner@gmail.com"
    # Whoever set that password (ZERX never verified the email) no longer has a way in.
    assert (await client.post("/api/auth/login", json={"email": "owner@gmail.com", "password": "password123"})).status_code == 401
    client.cookies.clear()
    client.cookies.set("zerx_refresh", old_session, path="/api/auth")
    assert (await client.post("/api/auth/refresh")).status_code == 401
    async with AsyncSessionLocal() as db:
        u = (await db.execute(select(User).where(User.email == "owner@gmail.com"))).scalar_one()
        assert not any(t.is_active for t in (await db.execute(select(APIToken).where(APIToken.user_id == u.id))).scalars())

    # Next time it's found by Google account id, even if the Google email changed.
    client.cookies.clear()
    await sign_in(client, google, sub="g-owner", email="renamed@gmail.com")
    assert (await me_via_cookie(client))["id"] == me["id"]
