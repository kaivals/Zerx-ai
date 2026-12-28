"""The agent loop: the model asks for tools with [[tool: …]], gets results, then answers; capped at 3 tool calls."""
import json

import httpx

from src.config.settings import settings
from tests.conftest import _new_user
from tests.test_gateway import gw, stream  # noqa: F401  (gw is a fixture)


def _fake_tavily(monkeypatch, queries):
    def tavily(req):
        queries.append(json.loads(req.content)["query"])
        return httpx.Response(200, json={"results": [{"title": "Gold hits $2,400", "url": "https://n.example/g", "content": "Up 2%."}]})
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda *a, **kw: real(*a, **kw) if "transport" in kw else real(transport=httpx.MockTransport(tavily), **kw))
    monkeypatch.setattr(settings, "zerx_tavily_api_key", "tvly-test")


async def test_agent_searches_then_answers(client, gw, monkeypatch):
    _, fakes = gw
    queries = []
    _fake_tavily(monkeypatch, queries)
    h = await _new_user(client)
    before = (await client.get("/api/usage/me", headers=h)).json()["requests_today"]
    fakes["p1"].outcomes = ["[[tool: web_search | gold price per ounce]]", "Gold is about $2,400. [Gold hits $2,400](https://n.example/g)"]

    _, ev = await stream(client, h, msg="how much is gold?")  # no live keyword: the agent decides to search
    steps = [e for e in ev if e["type"] == "step"]
    assert [(s["label"], s["done"]) for s in steps] == [("Searching the web", False), ("Searching the web", True)]
    assert queries == ["gold price per ounce"]
    text = "".join(e.get("content", "") for e in ev if e["type"] == "delta")
    assert "[[tool" not in text and text.strip().startswith("Gold is about $2,400")
    follow_up = fakes["p1"].calls[-1].messages
    assert follow_up[-2].content.endswith("[[tool: web_search | gold price per ounce]]")
    assert "Gold hits $2,400" in follow_up[-1].content and "1 tool call(s) left" not in follow_up[0].content
    after = (await client.get("/api/usage/me", headers=h)).json()["requests_today"]
    assert after - before == 1  # two model calls, one message


async def test_agent_stops_after_three_tools(client, gw, monkeypatch):
    _, fakes = gw
    queries = []
    _fake_tavily(monkeypatch, queries)
    monkeypatch.setattr(settings, "zerx_search_user_per_day", 100)
    monkeypatch.setattr(settings, "zerx_search_platform_per_day", 100)
    h = await _new_user(client)
    fakes["p1"].outcomes = ["[[tool: web_search | a]]", "[[tool: web_search | b]]", "[[tool: web_search | c]]",
                            "[[tool: web_search | d]]", "never reached"]
    _, ev = await stream(client, h, msg="research gold")
    assert queries == ["a", "b", "c"]  # the 4th request is ignored: out of tool calls
    assert "used all your tool calls" in fakes["p1"].calls[-1].messages[0].content
    assert any(e["type"] == "done" for e in ev)


async def test_no_tools_means_one_call(client, gw, monkeypatch):
    _, fakes = gw
    monkeypatch.setattr(settings, "zerx_tavily_api_key", "")
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Hello!"]
    n = len(fakes["p1"].calls)
    await stream(client, h, msg="hi")
    assert len(fakes["p1"].calls) == n + 1 and "Agent:" not in fakes["p1"].calls[-1].messages[0].content
