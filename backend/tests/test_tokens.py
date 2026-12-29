import hashlib
from datetime import datetime, timedelta

from sqlalchemy import select, update

from src.models.db import AsyncSessionLocal, APIToken, User, engine, Base
from tests.test_files import _fake_model


def bearer(raw: str) -> dict:
    return {"Authorization": f"Bearer {raw}"}


async def new_token(client, jwt, **body) -> tuple[int, str]:
    r = await client.post("/api/tokens", headers=jwt, json={"name": "t", **body})
    assert r.status_code == 201, r.text
    return r.json()["token"]["id"], r.json()["api_token"]


async def test_registration_provisions_default_token(client, alice):
    tokens = (await client.get("/api/tokens", headers=alice)).json()
    assert [t["name"] for t in tokens] == ["Default"]
    t = tokens[0]
    assert t["scopes"] == ["chat", "files", "usage", "search"] and t["token_prefix"].startswith("zerx_live_")
    days = (datetime.fromisoformat(t["expires_at"]) - datetime.utcnow()).days
    assert 88 <= days <= 90


async def test_only_hash_is_stored(client, alice):
    tid, raw = await new_token(client, alice)
    async with AsyncSessionLocal() as db:
        row = (await db.execute(select(APIToken).where(APIToken.id == tid))).scalar_one()
    assert row.token_hash == hashlib.sha256(raw.encode()).hexdigest()
    assert raw not in (row.token_hash, row.token_prefix) and len(row.token_prefix) == 16


async def test_token_works_on_scoped_routes_and_jwt_still_works(client, alice, monkeypatch):
    calls = _fake_model(monkeypatch)
    _, raw = await new_token(client, alice)
    assert (await client.get("/api/auth/me", headers=bearer(raw))).json()["email"].endswith("@example.com")
    assert (await client.get("/api/files/list", headers=bearer(raw))).status_code == 200
    assert (await client.get("/api/usage/me", headers=bearer(raw))).status_code == 200
    r = await client.post("/api/chat/send", headers=bearer(raw), json={"message": "hi"})
    assert r.status_code == 200 and len(calls) == 1
    assert (await client.get("/api/files/list", headers=alice)).status_code == 200  # JWT unaffected


async def test_token_cannot_reach_session_only_routes(client, alice):
    _, raw = await new_token(client, alice)
    for method, path in [("GET", "/api/tokens"), ("POST", "/api/tokens"), ("GET", "/api/admin/providers"),
                         ("POST", "/api/auth/logout")]:
        r = await client.request(method, path, headers=bearer(raw), json={"name": "x"})
        assert r.status_code == 403, (path, r.status_code)


async def test_scopes_enforced(client, alice):
    _, raw = await new_token(client, alice, scopes=["usage"])
    assert (await client.get("/api/usage/me", headers=bearer(raw))).status_code == 200
    r = await client.get("/api/files/list", headers=bearer(raw))
    assert r.status_code == 403 and "files" in r.json()["detail"]
    r = await client.post("/api/chat/send", headers=bearer(raw), json={"message": "hi"})
    assert r.status_code == 403


async def test_revoke_and_regenerate(client, alice):
    tid, raw = await new_token(client, alice, scopes=["files"], rate_limit_per_minute=7)
    r = await client.post(f"/api/tokens/{tid}/regenerate", headers=alice)
    assert r.status_code == 200
    new = r.json()
    assert new["api_token"] != raw and new["token"]["scopes"] == ["files"]
    assert new["token"]["rate_limit_per_minute"] == 7 and new["token"]["name"] == "t"
    assert (await client.get("/api/files/list", headers=bearer(raw))).status_code == 401
    assert (await client.get("/api/files/list", headers=bearer(new["api_token"]))).status_code == 200

    assert (await client.delete(f"/api/tokens/{new['token']['id']}", headers=alice)).status_code == 200
    assert (await client.get("/api/files/list", headers=bearer(new["api_token"]))).status_code == 401
    assert (await client.delete(f"/api/tokens/{new['token']['id']}", headers=alice)).status_code == 404


async def test_other_user_cannot_manage_token(client, alice, bob):
    tid, raw = await new_token(client, alice)
    assert (await client.delete(f"/api/tokens/{tid}", headers=bob)).status_code == 404
    assert (await client.post(f"/api/tokens/{tid}/regenerate", headers=bob)).status_code == 404
    assert all(t["id"] != tid for t in (await client.get("/api/tokens", headers=bob)).json())
    assert (await client.get("/api/auth/me", headers=bearer(raw))).status_code == 200


async def test_expired_token_rejected(client, alice):
    tid, raw = await new_token(client, alice)
    async with AsyncSessionLocal() as db:
        await db.execute(update(APIToken).where(APIToken.id == tid)
                         .values(expires_at=datetime.utcnow() - timedelta(seconds=1)))
        await db.commit()
    assert (await client.get("/api/auth/me", headers=bearer(raw))).status_code == 401


async def test_unknown_and_inactive_user_tokens_rejected(client, alice):
    assert (await client.get("/api/auth/me", headers=bearer("zerx_live_nope"))).status_code == 401
    tid, raw = await new_token(client, alice)
    async with AsyncSessionLocal() as db:
        uid = (await db.execute(select(APIToken.user_id).where(APIToken.id == tid))).scalar_one()
        await db.execute(update(User).where(User.id == uid).values(is_active=False))
        await db.commit()
    assert (await client.get("/api/auth/me", headers=bearer(raw))).status_code == 401


async def test_rate_limit_per_token(client, alice):
    _, raw = await new_token(client, alice, rate_limit_per_minute=2)
    _, other = await new_token(client, alice, rate_limit_per_minute=2)
    for _ in range(2):
        assert (await client.get("/api/usage/me", headers=bearer(raw))).status_code == 200
    r = await client.get("/api/usage/me", headers=bearer(raw))
    assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 61
    assert (await client.get("/api/usage/me", headers=bearer(other))).status_code == 200  # separate bucket


async def test_last_used_tracked(client, alice):
    tid, raw = await new_token(client, alice)
    await client.get("/api/auth/me", headers=bearer(raw))
    t = next(t for t in (await client.get("/api/tokens", headers=alice)).json() if t["id"] == tid)
    assert t["last_used_at"] is not None


async def test_validation_and_cap(client, alice, monkeypatch):
    assert (await client.post("/api/tokens", headers=alice, json={"name": "x", "scopes": ["admin"]})).status_code == 422
    assert (await client.post("/api/tokens", headers=alice, json={"name": "x", "expires_in_days": 0})).status_code == 422
    assert (await client.post("/api/tokens", headers=alice, json={"name": "x", "expires_in_days": 999})).status_code == 422
    monkeypatch.setattr("src.api.tokens.MAX_ACTIVE_TOKENS", 2)  # Default + 1
    await new_token(client, alice)
    assert (await client.post("/api/tokens", headers=alice, json={"name": "x"})).status_code == 400


async def test_migrations_match_models():
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    async with engine.connect() as conn:
        diff = await conn.run_sync(lambda c: compare_metadata(MigrationContext.configure(c), Base.metadata))
    assert diff == [], f"models changed without a migration: {diff}"
