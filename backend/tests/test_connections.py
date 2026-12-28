"""Users' own OpenRouter connection: PKCE connect, encrypted storage, own-quota routing, fallback, isolation."""
import base64
import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from src.api import connections
from src.config.settings import settings
from src.models.db import AsyncSessionLocal, ProviderConnection
from src.providers.base import RateLimitError
from src.router import model_router as router
from tests.conftest import _new_user
from tests.test_gateway import gw, me, rows, stream  # noqa: F401  (gw is a fixture)
from tests.test_providers import FakeAdapter, entry

USER_KEY = "sk-or-v1-USERSOWNsecret0123456789LMNO"


class OwnAdapter(FakeAdapter):
    async def aclose(self):
        pass


@pytest.fixture
def conn(gw, monkeypatch):
    """gw world plus an OpenRouter model, connections on, and a fake OpenRouter that checks PKCE."""
    setup, fakes = gw
    monkeypatch.setattr(settings, "zerx_user_connections", True)
    shared = [entry("p1::m1", "p1", weight=0.9), entry("p2::m2", "p2", weight=0.5)]
    setup(eligible=shared + [entry("openrouter::free-a:free", "openrouter", weight=0.7),
                             entry("openrouter::free-b:free", "openrouter", weight=0.6)])
    monkeypatch.setattr(router, "_busy_until", {})
    own = OwnAdapter("openrouter")
    made = []

    def own_adapter(provider, key):
        made.append((provider, key))
        return own
    monkeypatch.setattr(router, "_own_adapter", own_adapter)

    async def exchange(code, verifier):  # what OpenRouter checks: the verifier matches the challenge
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        assert code == f"code-for-{challenge}"
        return USER_KEY
    monkeypatch.setattr(connections, "_exchange", exchange)
    return own, made, fakes


async def connect(client, h):
    r = await client.post("/api/connections/openrouter/start", headers=h,
                          json={"callback_url": "http://localhost:5173/connect/openrouter"})
    assert r.status_code == 200, r.text
    q = parse_qs(urlparse(r.json()["url"]).query)
    assert r.json()["url"].startswith("https://openrouter.ai/auth?")
    assert q["code_challenge_method"] == ["S256"] and q["callback_url"] == ["http://localhost:5173/connect/openrouter"]
    # OpenRouter redirects back with ?code=…&state=…
    return await client.post("/api/connections/openrouter/finish", headers=h,
                             json={"code": f"code-for-{q['code_challenge'][0]}", "state": q["state"][0]})


async def test_connect_stores_key_encrypted_and_never_returns_it(client, conn):
    h = await _new_user(client)
    r = await connect(client, h)
    assert r.status_code == 200 and r.json()["key_hint"] == "…LMNO"
    listed = await client.get("/api/connections", headers=h)
    assert listed.json()["connections"][0]["provider"] == "openrouter"
    assert USER_KEY not in r.text + listed.text
    async with AsyncSessionLocal() as db:
        stored = (await db.execute(select(ProviderConnection))).scalars().all()
    assert stored and all(USER_KEY not in c.encrypted_key for c in stored)


async def test_state_is_opaque_bound_to_user_and_rejects_tampering(client, conn):
    a, b = await _new_user(client), await _new_user(client)
    r = await client.post("/api/connections/openrouter/start", headers=a,
                          json={"callback_url": "https://zerx.pages.dev/connect/openrouter"})
    q = parse_qs(urlparse(r.json()["url"]).query)
    state = q["state"][0]
    assert state.startswith("gAAAAA") and len(state) > 100  # Fernet ciphertext: the verifier is not readable
    code = f"code-for-{q['code_challenge'][0]}"
    other = await client.post("/api/connections/openrouter/finish", headers=b, json={"code": code, "state": state})
    assert other.status_code == 400  # B can't finish A's connection
    bad = await client.post("/api/connections/openrouter/finish", headers=a, json={"code": code, "state": state[:-4] + "AAAA"})
    assert bad.status_code == 400
    for cb in ("http://evil.example/cb", "javascript:alert(1)"):
        r = await client.post("/api/connections/openrouter/start", headers=a, json={"callback_url": cb})
        assert r.status_code == 400


async def test_own_account_used_first_and_not_counted_against_shared_limits(client, conn, monkeypatch):
    own, made, fakes = conn
    monkeypatch.setattr(settings, "zerx_user_max_requests_per_day", 1)
    h = await _new_user(client)
    await connect(client, h)
    for _ in range(3):  # 3 chats with a shared limit of 1: all served by the user's own account
        r, ev = await stream(client, h)
        assert ev[-1]["type"] == "done", ev
    assert len(own.calls) == 3 and not fakes["p1"].calls
    assert made[0] == ("openrouter", USER_KEY)
    uid = (await me(client, h))["id"]
    assert {r.provider for r in await rows(uid)} == {"openrouter:own"}
    assert (await client.get("/api/usage/me", headers=h)).json()["requests_today"] == 0


async def test_own_quota_exhausted_falls_back_to_shared_with_shared_limits(client, conn, monkeypatch):
    own, _, fakes = conn
    monkeypatch.setattr(settings, "zerx_user_max_requests_per_day", 1)
    h = await _new_user(client)
    await connect(client, h)
    own.outcomes = [RateLimitError('openrouter rate limited: {"error":{"message":"Rate limit exceeded: '
                                   'free-models-per-day"}}', 3600)] * 2
    r, ev = await stream(client, h)
    assert ev[-1]["type"] == "done" and len(fakes["p1"].calls) == 1  # one try on own account, then shared
    assert len(own.calls) == 1  # a 429 means the account's daily quota: its other models aren't tried
    r, ev = await stream(client, h)  # own still limited, shared daily limit (1) now used
    errors = [e for e in ev if e["type"] == "error"]
    assert errors and "free messages for today" in errors[0]["detail"]
    assert "connect your own" not in errors[0]["detail"]  # already connected: no misleading hint


async def test_users_are_isolated_and_disconnect_works(client, conn):
    own, made, fakes = conn
    a, b = await _new_user(client), await _new_user(client)
    await connect(client, a)
    r, ev = await stream(client, b)  # B never connected: shared pool, never A's key
    assert ev[-1]["type"] == "done" and len(fakes["p1"].calls) == 1 and not made
    assert (await client.get("/api/connections", headers=b)).json()["connections"] == []
    assert (await client.delete("/api/connections/openrouter", headers=a)).status_code == 204
    assert (await client.get("/api/connections", headers=a)).json()["connections"] == []
    r, ev = await stream(client, a)
    assert len(fakes["p1"].calls) == 2 and not made


async def test_limit_message_suggests_connecting(client, conn, monkeypatch):
    monkeypatch.setattr(settings, "zerx_user_max_requests_per_day", 1)
    h = await _new_user(client)
    await stream(client, h)
    r = await client.post("/api/chat/send", headers=h, json={"message": "again"})
    assert r.status_code == 429 and "Connections page" in r.json()["detail"]


async def test_connections_off(client, conn, monkeypatch):
    monkeypatch.setattr(settings, "zerx_user_connections", False)
    h = await _new_user(client)
    r = await client.post("/api/connections/openrouter/start", headers=h,
                          json={"callback_url": "https://x.dev/cb"})
    assert r.status_code == 404


async def test_busy_free_model_tries_users_next_free_model(client, conn):
    own, _, fakes = conn
    h = await _new_user(client)
    await connect(client, h)
    own.outcomes = [RateLimitError("openrouter rate limited: free-a is temporarily rate-limited upstream", 60)]
    r, ev = await stream(client, h)
    assert ev[-1]["type"] == "done" and not fakes["p1"].calls  # stayed on the user's own account
    assert [c.model_id for c in own.calls] == ["free-a:free", "free-b:free"]
    await stream(client, h)  # the busy model is skipped for a while
    assert own.calls[-1].model_id == "free-b:free" and len(own.calls) == 3


async def test_usage_shows_own_free_allowance(client, conn, monkeypatch):
    async def fake(key):
        assert key == USER_KEY
        return {"used": 1, "limit": 50, "remaining": 49}
    monkeypatch.setattr("src.api.usage.openrouter_free_today", fake)
    h = await _new_user(client)
    assert (await client.get("/api/usage/me", headers=h)).json()["own_today"] is None
    await connect(client, h)
    body = (await client.get("/api/usage/me", headers=h)).text
    assert '"own_today":{"used":1,"limit":50,"remaining":49}' in body.replace(" ", "") and USER_KEY not in body


# ─── Paste-your-key connectors ────────────────────────────────────────────────

from src.providers.base import DiscoveredModel, ProviderError  # noqa: E402

CLAUDE_KEY = "sk-ant-api03-USERSclaudeKEY0123456789WXYZ"


class KeyAdapter(OwnAdapter):
    """A provider account: lists models only for the right key."""
    def __init__(self, key):
        super().__init__("anthropic")
        self.key = key

    async def list_models(self):
        if self.key != CLAUDE_KEY:
            raise ProviderError("anthropic error 401: invalid x-api-key", auth=True)
        return [DiscoveredModel("claude-haiku-5-5", "Claude Haiku 5.5"),
                DiscoveredModel("claude-opus-5-5", "Claude Opus 5.5"),
                DiscoveredModel("text-embed-x", "embedder")]


@pytest.fixture
def paste(conn, monkeypatch):
    accounts = {}

    def adapter(provider, key):
        accounts.setdefault(key, KeyAdapter(key))
        return accounts[key]
    monkeypatch.setattr(connections, "user_adapter", adapter)
    monkeypatch.setattr(router, "_own_adapter", adapter)
    return accounts


async def test_paste_key_lists_models_then_saves_choice(client, paste):
    h = await _new_user(client)
    bad = await client.post("/api/connections/anthropic/models", headers=h, json={"key": "sk-ant-wrong"})
    assert bad.status_code == 400 and "didn't work" in bad.json()["detail"]
    r = await client.post("/api/connections/anthropic/models", headers=h, json={"key": CLAUDE_KEY})
    assert [m["id"] for m in r.json()["models"]] == ["claude-haiku-5-5", "claude-opus-5-5"]  # no embedders
    r = await client.put("/api/connections/anthropic", headers=h, json={"key": CLAUDE_KEY, "model": "gpt-4o"})
    assert r.status_code == 400  # not on this key
    r = await client.put("/api/connections/anthropic", headers=h, json={"key": CLAUDE_KEY, "model": "claude-haiku-5-5"})
    assert r.status_code == 200 and r.json()["model_id"] == "claude-haiku-5-5" and r.json()["key_hint"] == "…WXYZ"
    # change model later without pasting the key again
    r = await client.put("/api/connections/anthropic", headers=h, json={"model": "claude-opus-5-5"})
    assert r.json()["model_id"] == "claude-opus-5-5"
    listed = await client.get("/api/connections", headers=h)
    assert CLAUDE_KEY not in listed.text + r.text


async def test_picked_model_answers_first_then_falls_back(client, paste):
    h = await _new_user(client)
    await client.put("/api/connections/anthropic", headers=h, json={"key": CLAUDE_KEY, "model": "claude-haiku-5-5"})
    r, ev = await stream(client, h)
    claude = paste[CLAUDE_KEY]
    assert ev[-1]["type"] == "done" and [c.model_id for c in claude.calls] == ["claude-haiku-5-5"]
    assert claude.calls[0].max_output_tokens >= 8192  # own key: not the shared per-request cap
    uid = (await me(client, h))["id"]
    assert (await rows(uid))[-1].provider == "anthropic:own"
    claude.outcomes = [ProviderError("anthropic error 402: credit balance too low", auth=True)]
    r, ev = await stream(client, h)  # out of credit: the shared pool answers instead
    assert ev[-1]["type"] == "done" and (await rows(uid))[-1].provider == "p1"


async def test_unknown_provider_rejected(client, paste):
    h = await _new_user(client)
    r = await client.post("/api/connections/acme/models", headers=h, json={"key": "x"})
    assert r.status_code == 404


def test_user_adapter_never_falls_back_to_owner_key():
    from src.providers.provider_registry import user_adapter
    with pytest.raises(ValueError):
        user_adapter("gemini", "")
