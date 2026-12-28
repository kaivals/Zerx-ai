"""Shared AI gateway: automatic access, fair-use limits, fallback, isolation, no leaked credentials."""
import asyncio
import json
import logging

import pytest
from sqlalchemy import delete, select

from src.config.settings import settings
from src.models.db import AsyncSessionLocal, UsageRecord
from src.providers import provider_state
from src.providers.base import RateLimitError
from src.quota import fair_use
from src.quota.quota_manager import QuotaManager
from src.router import model_router as router
from tests.conftest import _new_user
from tests.test_providers import FakeAdapter, entry
from tests.test_registry_cache import make_admin

SECRET = "gsk_TOPSECRETvalue0123456789abcdWXYZ"


@pytest.fixture
async def gw(monkeypatch):
    """Fake providers p1/p2 with one free model each; generous limits unless a test lowers them."""
    provider_state.reset()
    fair_use._in_flight.clear()
    monkeypatch.setattr(router, "quota_manager", QuotaManager())
    async with AsyncSessionLocal() as db:  # platform-wide counts must start clean
        await db.execute(delete(UsageRecord))
        await db.commit()
    for k, v in {"zerx_user_max_requests_per_day": 1000, "zerx_user_max_requests_per_month": 1000,
                 "zerx_platform_max_requests_per_day": 1000, "zerx_user_max_concurrent_requests": 2}.items():
        monkeypatch.setattr(settings, k, v)
    fakes = {"p1": FakeAdapter("p1"), "p2": FakeAdapter("p2")}
    models = [entry("p1::m1", "p1", weight=0.9), entry("p2::m2", "p2", weight=0.5)]

    def setup(adapters=None, eligible=None):
        monkeypatch.setattr(router, "adapters", lambda: fakes if adapters is None else adapters)
        monkeypatch.setattr(router, "get_eligible_models", lambda: models if eligible is None else eligible)
    setup()
    yield setup, fakes
    provider_state.reset()


async def stream(client, headers, msg="hello there", conv=None):
    r = await client.post("/api/chat/stream", headers=headers, json={"message": msg, "conversation_id": conv})
    events = [json.loads(l[6:]) for l in r.text.splitlines() if l.startswith("data: ")]
    return r, events


async def rows(user_id=None):
    async with AsyncSessionLocal() as db:
        q = select(UsageRecord).order_by(UsageRecord.id)
        if user_id is not None:
            q = q.where(UsageRecord.user_id == user_id)
        return (await db.execute(q)).scalars().all()


async def me(client, headers):
    return (await client.get("/api/auth/me", headers=headers)).json()


# 1-3, 10 ─ new user gets AI immediately, streaming + persistence, usage recorded
async def test_new_user_chats_immediately_and_usage_is_recorded(client, gw):
    h = await _new_user(client)  # registration only: no keys, no model choice, no settings
    r, ev = await stream(client, h, "hi there")
    assert r.status_code == 200
    assert [e["type"] for e in ev][0] == "meta" and ev[-1]["type"] == "done"
    assert "".join(e.get("content", "") for e in ev if e["type"] == "delta").strip() == "ok"

    conv = (await client.get(f"/api/chat/conversations/{ev[0]['conversation_id']}", headers=h)).json()
    assert [m["role"] for m in conv["messages"]] == ["user", "assistant"]
    assert conv["messages"][1]["model_id"] == "m1"

    (rec,) = await rows((await me(client, h))["id"])
    assert (rec.provider, rec.model_id, rec.error, rec.fallback_occurred) == ("p1", "p1::m1", None, False)
    assert rec.input_tokens == 11 and rec.output_tokens == 5 and rec.latency_ms >= 0 and rec.task_type

    u = (await client.get("/api/usage/me", headers=h)).json()
    assert u["requests_today"] == 1 and u["requests_today_limit"] == 1000 and u["daily_reset_at"].endswith("Z")


async def test_existing_user_uses_ai_after_logging_in_again(client, gw):
    r = await client.post("/api/auth/register", json={"email": "existing@example.com", "password": "password123"})
    assert r.status_code == 201
    r = await client.post("/api/auth/login", json={"email": "existing@example.com", "password": "password123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    r = await client.post("/api/chat/send", headers=h, json={"message": "hello"})
    assert r.status_code == 200 and r.json()["message"]["provider"] == "p1"


# 5 ─ user quotas: daily (durable across restarts and sessions), monthly, input size, concurrency
async def test_daily_limit_is_durable_and_shared_across_sessions(client, gw, monkeypatch):
    monkeypatch.setattr(settings, "zerx_user_max_requests_per_day", 2)
    r = await client.post("/api/auth/register", json={"email": "limited@example.com", "password": "password123"})
    h = {"Authorization": f"Bearer {r.json()['access_token']}"}
    for _ in range(2):
        assert (await client.post("/api/chat/send", headers=h, json={"message": "hi"})).status_code == 200

    r = await client.post("/api/chat/send", headers=h, json={"message": "hi"})
    assert r.status_code == 429 and "2 free messages for today" in r.json()["detail"]
    assert "00:00 UTC" in r.json()["detail"] and int(r.headers["retry-after"]) > 0

    monkeypatch.setattr(router, "quota_manager", QuotaManager())  # "restart": in-memory state gone
    login = await client.post("/api/auth/login", json={"email": "limited@example.com", "password": "password123"})
    other_session = {"Authorization": f"Bearer {login.json()['access_token']}"}
    r = await client.post("/api/chat/stream", headers=other_session, json={"message": "hi"})
    assert r.status_code == 429  # refused before anything is saved or streamed


async def test_monthly_limit(client, gw, monkeypatch):
    monkeypatch.setattr(settings, "zerx_user_max_requests_per_month", 1)
    h = await _new_user(client)
    assert (await client.post("/api/chat/send", headers=h, json={"message": "hi"})).status_code == 200
    r = await client.post("/api/chat/send", headers=h, json={"message": "hi"})
    assert r.status_code == 429 and "this month" in r.json()["detail"]


async def test_input_cap_trims_history_and_rejects_oversized_messages(client, gw, monkeypatch):
    _, fakes = gw
    h = await _new_user(client)
    first = await client.post("/api/chat/send", headers=h, json={"message": "x" * 2000})
    conv = first.json()["conversation_id"]
    monkeypatch.setattr(settings, "zerx_user_max_input_tokens_per_request", 600)  # system prompt is ~410
    r = await client.post("/api/chat/send", headers=h, json={"message": "short question", "conversation_id": conv})
    assert r.status_code == 200
    sent = fakes["p1"].calls[-1].messages
    assert [m.role for m in sent] == ["system", "assistant", "user"]  # the 2000-char turn was dropped

    r = await client.post("/api/chat/send", headers=h, json={"message": "y" * 5000})
    assert r.status_code == 413 and "too long" in r.json()["detail"]


async def test_output_tokens_are_capped(client, gw, monkeypatch):
    _, fakes = gw
    monkeypatch.setattr(settings, "zerx_user_max_output_tokens_per_request", 100)
    h = await _new_user(client)
    await client.post("/api/chat/send", headers=h, json={"message": "write a long essay about rivers"})
    assert fakes["p1"].calls[-1].max_output_tokens <= 100


async def test_concurrency_limit_spans_sessions(client, gw, monkeypatch):
    monkeypatch.setattr(settings, "zerx_user_max_concurrent_requests", 1)
    h = await _new_user(client)
    uid = (await me(client, h))["id"]
    async with fair_use.slot(uid):  # a reply already streaming in another tab or device
        r = await client.post("/api/chat/send", headers=h, json={"message": "hi"})
        assert r.status_code == 429 and "in progress" in r.json()["detail"]
        _, ev = await stream(client, h)
        assert ev[-1]["type"] == "error" and "in progress" in ev[-1]["detail"]
    assert (await client.post("/api/chat/send", headers=h, json={"message": "hi"})).status_code == 200


async def test_platform_cap_is_reported_as_service_capacity(client, gw, monkeypatch):
    h1, h2 = await _new_user(client), await _new_user(client)
    monkeypatch.setattr(settings, "zerx_platform_max_requests_per_day", 1)
    assert (await client.post("/api/chat/send", headers=h1, json={"message": "hi"})).status_code == 200
    r = await client.post("/api/chat/send", headers=h2, json={"message": "hi"})
    assert r.status_code == 503 and "shared free AI capacity" in r.json()["detail"]


# 6 ─ provider quota exhaustion → fallback, and the exhausted provider isn't retried
async def test_provider_rate_limit_falls_back_and_is_not_retried(client, gw):
    _, fakes = gw
    fakes["p1"].outcomes = [RateLimitError("quota exhausted", retry_after=3600)]
    h = await _new_user(client)
    r = await client.post("/api/chat/send", headers=h, json={"message": "hi"})
    assert r.status_code == 200 and r.json()["message"]["provider"] == "p2"
    (rec,) = await rows((await me(client, h))["id"])
    assert rec.provider == "p2" and rec.fallback_occurred

    for _ in range(3):
        assert (await client.post("/api/chat/send", headers=h, json={"message": "hi"})).json()["message"]["provider"] == "p2"
    assert len(fakes["p1"].calls) == 1  # throttled until Retry-After, not hammered


async def test_provider_daily_budget_survives_restart(client, gw, monkeypatch):
    setup, fakes = gw
    h = await _new_user(client)
    for _ in range(3):
        await client.post("/api/chat/send", headers=h, json={"message": "hi"})
    provider_state.reset()  # restart: in-memory counters lost
    st = provider_state.state("p1")
    st.daily_budget = 3
    await fair_use.restore_provider_counters()
    assert st.requests_today == 3 and not st.available()
    r = await client.post("/api/chat/send", headers=h, json={"message": "hi"})
    assert r.json()["message"]["provider"] == "p2"


async def test_all_providers_exhausted_is_a_clear_temporary_error(client, gw):
    _, fakes = gw
    fakes["p1"].outcomes = [RateLimitError("limit", retry_after=60)]
    fakes["p2"].outcomes = [RateLimitError("limit", retry_after=60)]
    h = await _new_user(client)
    r = await client.post("/api/chat/send", headers=h, json={"message": "hi"})
    assert r.status_code == 503 and "try again" in r.json()["detail"].lower()
    (rec,) = await rows((await me(client, h))["id"])
    assert rec.error and "RateLimitError" in rec.error


# 9 ─ no provider configured
async def test_missing_provider_credentials_say_ai_unavailable(client, gw):
    setup, _ = gw
    setup(adapters={}, eligible=[])
    h = await _new_user(client)
    r = await client.post("/api/chat/send", headers=h, json={"message": "hi"})
    assert r.status_code == 503 and "no AI provider has been connected" in r.json()["detail"]
    _, ev = await stream(client, h)
    assert ev[-1]["type"] == "error" and "no AI provider" in ev[-1]["detail"]
    assert await rows((await me(client, h))["id"]) == []  # nothing counted against the user


# 6 (security) ─ users can't pick providers/models
async def test_users_cannot_choose_provider_or_model(client, gw):
    _, fakes = gw
    h = await _new_user(client)
    r = await client.post("/api/chat/send", headers=h,
                          json={"message": "hi", "provider": "openai", "model": "gpt-paid", "model_id": "paid"})
    assert r.status_code == 200 and fakes["p1"].calls[-1].model_id == "m1"


# 7 ─ simultaneous users, isolated from each other
async def test_many_users_at_once_stay_isolated(client, gw):
    users = [await _new_user(client) for _ in range(6)]
    results = await asyncio.gather(*(client.post("/api/chat/send", headers=h, json={"message": f"hi {i}"})
                                     for i, h in enumerate(users)))
    assert all(r.status_code == 200 for r in results)
    convs = [r.json()["conversation_id"] for r in results]
    assert len(set(convs)) == 6
    assert (await client.get(f"/api/chat/conversations/{convs[1]}", headers=users[0])).status_code == 404
    for h in users:
        assert (await client.get("/api/usage/me", headers=h)).json()["requests_today"] == 1
    assert (await client.get("/api/admin/usage/user/1", headers=users[3])).status_code == 403


# 8 ─ credentials never reach users or logs
async def test_provider_keys_never_leave_the_backend(client, gw, monkeypatch, caplog):
    monkeypatch.setattr(settings, "zerx_groq_api_key", SECRET)
    caplog.set_level(logging.DEBUG)
    h = await _new_user(client)
    seen = [
        (await client.get("/api/auth/me", headers=h)).text,
        (await client.get("/api/usage/me", headers=h)).text,
        (await client.get("/api/models", headers=h)).text,
        (await client.post("/api/chat/send", headers=h, json={"message": "hi"})).text,
        (await stream(client, h))[0].text,
        (await client.get("/api/health")).text,
    ]
    await make_admin(client, h)
    dash = (await client.get("/api/admin/dashboard", headers=h)).json()
    seen.append(json.dumps(dash))
    assert dash["providers"]["groq"]["key_hint"] == "…WXYZ"
    for text in seen + [caplog.text]:
        assert SECRET not in text and SECRET[:-4] not in text


# Admin dashboard
async def test_admin_dashboard_reports_usage_and_is_admin_only(client, gw):
    h_admin, h_user = await _new_user(client), await _new_user(client)
    await make_admin(client, h_admin)
    for _ in range(2):
        await client.post("/api/chat/send", headers=h_user, json={"message": "hi"})
    assert (await client.get("/api/admin/dashboard", headers=h_user)).status_code == 403

    d = (await client.get("/api/admin/dashboard", headers=h_admin)).json()
    assert d["usage_today"]["requests"] == 2 and d["usage_today"]["by_provider"][0]["provider"] == "p1"
    assert d["users"]["active_today"] == 1 and d["users"]["total"] >= 2
    me_user = await me(client, h_user)
    row = next(u for u in d["per_user"] if u["user_id"] == me_user["id"])
    assert row["requests_today"] == 2 and row["email"] == me_user["email"]
    assert d["limits"]["user_max_requests_per_day"] == 1000
