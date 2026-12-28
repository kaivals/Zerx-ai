"""Memory: hidden [[remember: …]] lines are stripped from replies, saved, and fed back to the model."""
import pytest

from src.api.memory import MemoryFilter
from tests.conftest import _new_user
from tests.test_gateway import gw, stream  # noqa: F401  (gw is a fixture)


@pytest.mark.parametrize("chunks", [
    ["Nice to meet you, Kaival!\n[[remember: User's name is Kaival]]"],
    ["Nice to meet you, Kaival!\n[", "[rem", "ember: User's", " name is Kaival]", "]"],  # split across chunks
    ["Nice to meet you, Kaival!\n[[Remember: User's name is Kaival]]\n"],
])
def test_filter_strips_and_collects(chunks):
    f = MemoryFilter()
    shown = "".join(f.feed(c) for c in chunks) + f.finish()
    assert shown.strip() == "Nice to meet you, Kaival!" and f.facts == ["User's name is Kaival"]


def test_filter_leaves_normal_brackets():
    f = MemoryFilter()
    assert f.feed("a [[link]] and [x") + f.finish() == "a [[link]] and [x" and f.facts == []


async def test_memory_saved_shown_and_used(client, gw):
    _, fakes = gw
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Hi Kaival![[remember: User's name is Kaival]]", "Sure."]
    r, ev = await stream(client, h)
    text = "".join(e.get("content", "") for e in ev if e["type"] == "delta")
    assert text.strip() == "Hi Kaival!" and {"type": "memory", "saved": ["User's name is Kaival"]} in ev
    mems = (await client.get("/api/memory", headers=h)).json()
    assert [m["content"] for m in mems] == ["User's name is Kaival"]
    await stream(client, h)
    assert "User's name is Kaival" in fakes["p1"].calls[-1].messages[0].content  # in the system prompt
    # user controls: add, duplicate refused, delete, forget all
    assert (await client.post("/api/memory", headers=h, json={"content": "Likes Gujarati replies"})).status_code == 201
    assert (await client.post("/api/memory", headers=h, json={"content": "likes gujarati replies"})).status_code == 400
    other = await _new_user(client)
    assert (await client.delete(f"/api/memory/{mems[0]['id']}", headers=other)).status_code == 404  # not theirs
    assert (await client.delete(f"/api/memory/{mems[0]['id']}", headers=h)).status_code == 204
    assert (await client.delete("/api/memory", headers=h)).status_code == 204
    assert (await client.get("/api/memory", headers=h)).json() == []
