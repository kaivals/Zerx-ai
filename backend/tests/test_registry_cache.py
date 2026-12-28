"""Phase 4: Postgres-backed registry, admin edits that survive restarts, KV cache + invalidation."""
import httpx
import pytest
from sqlalchemy import delete, select

from src.cache.kv import Cache, KVBackend
from src.models.db import AsyncSessionLocal, ModelRecord, User
from src.providers import discovery
from src.providers.base import DiscoveredModel
from src.registry import model_registry as reg
from src.registry import store
from src.registry.model_registry import FreeStatus, ModelStatus


@pytest.fixture
async def fresh_registry():
    async with AsyncSessionLocal() as db:
        await db.execute(delete(ModelRecord))
        await db.commit()
    await store.init_registry()
    yield
    reg.replace_all([])


async def db_row(model_id):
    async with AsyncSessionLocal() as db:
        return await db.get(ModelRecord, model_id)


async def make_admin(client, headers):
    me = (await client.get("/api/auth/me", headers=headers)).json()
    async with AsyncSessionLocal() as db:
        (await db.get(User, me["id"])).role = "admin"
        await db.commit()


# ─── persistence ─────────────────────────────────────────────────────────────

async def test_seed_populates_db(fresh_registry):
    seed_ids = {e.id for e in reg.seed_entries()}
    async with AsyncSessionLocal() as db:
        ids = set((await db.execute(select(ModelRecord.id))).scalars().all())
    assert seed_ids and ids == seed_ids
    assert {m.id for m in reg.get_all_models()} == seed_ids


async def test_admin_edit_survives_restart_and_reseed(fresh_registry):
    mid = "groq::openai/gpt-oss-20b"
    await store.update_model(mid, {"status": ModelStatus.ACTIVE, "free_status": FreeStatus.RECURRING_FREE_TIER,
                                   "routing_weight": 0.3})
    assert reg.get_model(mid).is_eligible_for_routing

    reg.replace_all([])            # "restart": memory gone
    await store.init_registry()    # seed must not overwrite the admin's edit
    m = reg.get_model(mid)
    assert m.status == ModelStatus.ACTIVE and m.free_status == FreeStatus.RECURRING_FREE_TIER
    assert m.routing_weight == 0.3


async def test_update_rejects_non_admin_fields(fresh_registry):
    with pytest.raises(ValueError):
        await store.update_model("groq::openai/gpt-oss-20b", {"context_window": 1})
    assert await store.update_model("nope::x", {"priority": 1}) is None


async def test_discovery_persists_and_other_servers_see_admin_edits(fresh_registry, monkeypatch):
    class FakeOpenRouter:
        async def list_models(self):
            return [DiscoveredModel("z-ai/glm-5.3:free", "GLM", 1000, 100, ["tool_calling"], True),
                    DiscoveredModel("new/model:free", "New", 2000, is_free=True)]

    monkeypatch.setattr(discovery, "adapters", lambda: {"openrouter": FakeOpenRouter()})
    await discovery.refresh_all()

    row = await db_row("openrouter::z-ai/glm-5.3:free")
    assert row.status == "active" and row.available is True and row.last_seen_at is not None
    assert row.context_window == 1000 and "tool_calling" in row.capabilities
    gone = await db_row("openrouter::google/gemma-4-31b-it:free")
    assert gone.available is False and gone.last_seen_at is None
    new = await db_row("openrouter::new/model:free")
    assert new is not None and new.discovered

    # Another server disables a model directly in the DB; next cycle here picks it up.
    async with AsyncSessionLocal() as db:
        (await db.get(ModelRecord, "openrouter::new/model:free")).status = "disabled"
        await db.commit()
    await discovery.refresh_all()
    assert not reg.get_model("openrouter::new/model:free").is_eligible_for_routing
    assert (await db_row("openrouter::new/model:free")).status == "disabled"  # discovery did not re-enable


# ─── admin API + catalog cache ───────────────────────────────────────────────

async def test_admin_patch_persists_and_invalidates_catalog(client, alice, bob, fresh_registry):
    await make_admin(client, alice)
    mid = "openrouter::z-ai/glm-5.3:free"
    before = (await client.get("/api/models", headers=bob)).json()
    assert mid not in {m["id"] for m in before["models"]}  # pending_verification → not routable

    assert (await client.patch(f"/api/admin/models/{mid}", headers=bob, json={"status": "active"})).status_code == 403
    r = await client.patch(f"/api/admin/models/{mid}", headers=alice, json={"status": "active", "priority": 2})
    assert r.status_code == 200 and r.json()["is_eligible"] is True
    assert (await db_row(mid)).status == "active"

    after = (await client.get("/api/models", headers=bob)).json()  # cache was invalidated
    assert mid in {m["id"] for m in after["models"]}

    assert (await client.patch(f"/api/admin/models/{mid}/status", headers=alice,
                               json={"status": "disabled"})).status_code == 200
    assert mid not in {m["id"] for m in (await client.get("/api/models", headers=bob)).json()["models"]}


async def test_admin_patch_validation(client, alice, fresh_registry):
    await make_admin(client, alice)
    mid = "openrouter::z-ai/glm-5.3:free"
    assert (await client.patch(f"/api/admin/models/{mid}", headers=alice, json={"status": "bogus"})).status_code == 422
    assert (await client.patch(f"/api/admin/models/{mid}", headers=alice, json={"routing_weight": 5})).status_code == 422
    assert (await client.patch(f"/api/admin/models/{mid}", headers=alice, json={})).status_code == 400
    assert (await client.patch("/api/admin/models/x::y", headers=alice, json={"priority": 1})).status_code == 404


async def test_catalog_is_served_from_cache_until_invalidated(client, alice, fresh_registry, monkeypatch):
    from src.api import models as models_api
    calls = []

    async def counting():
        calls.append(1)
        return {"models": [], "providers": {}}
    await discovery.invalidate_catalog()
    monkeypatch.setattr(models_api, "build_catalog", counting)
    await client.get("/api/models", headers=alice)
    await client.get("/api/models", headers=alice)
    assert len(calls) == 1
    await discovery.invalidate_catalog()
    await client.get("/api/models", headers=alice)
    assert len(calls) == 2


# ─── cache backends ──────────────────────────────────────────────────────────

def kv_with(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return KVBackend("acct", "ns", "tok", client=client)


async def test_kv_backend_speaks_cloudflare_rest():
    store_ = {}
    seen = []

    def handler(r: httpx.Request):
        seen.append(r)
        key = r.url.raw_path.decode().split("?")[0].rsplit("/values/", 1)[1]
        if r.method == "PUT":
            store_[key] = r.content.decode()
            return httpx.Response(200, json={"success": True})
        if r.method == "GET":
            return httpx.Response(200, text=store_[key]) if key in store_ else httpx.Response(404)
        store_.pop(key, None)
        return httpx.Response(200, json={"success": True})

    c = Cache(kv_with(handler), prefix="zerx:test:")
    assert await c.get_json("a:b") is None
    await c.set_json("a:b", {"x": 1}, ttl=10)
    put = seen[-1]
    assert put.url.raw_path.decode().split("?")[0] == "/client/v4/accounts/acct/storage/kv/namespaces/ns/values/zerx%3Atest%3Aa%3Ab"
    assert put.url.params["expiration_ttl"] == "60"  # clamped to Cloudflare's minimum
    assert put.headers["content-type"] == "application/octet-stream"
    assert await c.get_json("a:b") == {"x": 1}
    await c.delete("a:b")
    assert await c.get_json("a:b") is None
    assert c.backend == "cloudflare-kv"


async def test_kv_failure_degrades_to_memory_and_backs_off():
    calls = []

    def handler(r):
        calls.append(r)
        return httpx.Response(500, text="kv down")

    c = Cache(kv_with(handler), prefix="p:")
    await c.set_json("k", [1, 2], ttl=60)          # KV fails → stored in memory instead
    assert await c.get_json("k") == [1, 2]         # served from memory, KV skipped during backoff
    assert len(calls) == 1
    built = await c.get_or_build("other", 60, lambda: _const({"ok": True}))
    assert built == {"ok": True} and len(calls) == 1


async def _const(v):
    return v


async def test_memory_backend_expires():
    c = Cache(None, prefix="p:")
    await c.set_json("k", 1, ttl=0)
    assert await c.get_json("k") is None
