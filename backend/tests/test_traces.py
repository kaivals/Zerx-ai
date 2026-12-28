"""Traces: each chat turn is recorded step by step and shown to admins only."""
from src.providers.base import RateLimitError
from tests.conftest import _new_user
from tests.test_gateway import gw, stream  # noqa: F401  (gw is a fixture)
from tests.test_registry_cache import make_admin


async def test_turn_is_traced_with_fallback_and_shown_to_admins(client, gw):
    _, fakes = gw
    h = await _new_user(client)
    fakes["p1"].outcomes = [RateLimitError("busy", retry_after=60)]  # first model fails, second answers
    fakes["p2"].outcomes = ["Hello from p2[[remember: Likes tea]]"]
    await stream(client, h, msg="hi, trace me")

    await _new_user(client)  # makes sure some account exists before the next one
    other = await _new_user(client)
    assert (await client.get("/api/admin/traces", headers=other)).status_code == 403  # not for normal users
    await make_admin(client, h)
    body = (await client.get("/api/admin/traces", headers=h, params={"q": "trace me"})).json()
    assert body["summary"]["turns"] >= 1
    row = body["traces"][0]
    assert row["status"] == "ok" and row["model"] == "m2" and row["input"] == "hi, trace me"

    t = (await client.get(f"/api/admin/traces/{row['id']}", headers=h)).json()
    names = [s["name"] for s in t["steps"]]
    assert names[:4] == ["Pick agent & skills", "Read attachments", "Load memory", "Choose a model"]
    calls = [s for s in t["steps"] if s["name"].startswith("Call ")]
    assert [c["ok"] for c in calls] == [False, True] and "busy" in calls[0]["detail"]
    assert "Write the answer" in names and names[-1] == "Save reply, memory & tasks"
    assert t["output"] == "Hello from p2" and t["meta"]["candidates"]
    assert all(s["start_ms"] >= 0 and s["ms"] >= 0 for s in t["steps"])
    assert (await client.get("/api/admin/traces", headers=h, params={"status": "error", "q": "trace me"})).json()["traces"] == []
