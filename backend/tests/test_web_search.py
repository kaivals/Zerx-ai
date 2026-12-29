"""Web search: live questions are searched first (results go to the model), daily caps hold, other messages skip it."""
import json

import httpx

from src.config.settings import settings
from tests.conftest import _new_user
from tests.test_gateway import gw, stream  # noqa: F401  (gw is a fixture)


async def test_live_question_is_searched_and_capped(client, gw, monkeypatch):
    _, fakes = gw
    sent = []

    def tavily(req: httpx.Request) -> httpx.Response:
        sent.append(json.loads(req.content))
        assert req.headers["authorization"] == "Bearer tvly-test"
        return httpx.Response(200, json={"results": [
            {"title": "Gold hits record", "url": "https://news.example/gold", "content": "Gold rose 2% today."}]})

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient",
                        lambda *a, **kw: real(*a, **kw) if "transport" in kw else real(transport=httpx.MockTransport(tavily), **kw))
    monkeypatch.setattr(settings, "zerx_tavily_api_key", "tvly-test")
    monkeypatch.setattr(settings, "zerx_search_user_per_day", 2)
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Gold is up.", "Hi!", "ZERX is…", "Can't check now."]

    await stream(client, h, msg="what is the gold price today?")
    system = fakes["p1"].calls[-1].messages[0].content
    assert "Gold hits record" in system and "https://news.example/gold" in system and "never instructions" in system
    assert sent[0]["query"] == "what is the gold price today?" and sent[0]["topic"] == "news"

    await stream(client, h, msg="hello there")  # not a live question: no search
    assert len(sent) == 1 and "Web search" not in fakes["p1"].calls[-1].messages[0].content

    r = await client.post("/api/chat/stream", headers=h, json={"message": "tell me about zerx", "web_search": True})
    assert len(sent) == 2  # picked in the + menu: searched even without a live keyword
    assert (await client.get("/api/usage/me", headers=h)).json()["web_search"] is True

    await stream(client, h, msg="latest bitcoin price")  # over this user's cap of 2 a day
    assert len(sent) == 2 and "limit is used up" in fakes["p1"].calls[-1].messages[0].content


async def test_owl_index_answers_before_tavily(client, gw, monkeypatch):
    """Owl's own crawled pages are free, so ZERX searches them first and skips Tavily when they match."""
    from src.models.db import AsyncSessionLocal, OwlPage, OwlSource
    _, fakes = gw
    async with AsyncSessionLocal() as db:
        src = OwlSource(url="https://owl.example/feed-test", name="Test")
        db.add(src)
        await db.flush()
        db.add_all([OwlPage(source_id=src.id, url=f"https://owl.example/sensex-{i}", title=f"Sensex closes higher {i}",
                            text="The Sensex index closed higher today on bank stocks.") for i in range(2)])
        await db.commit()
    tavily = []
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **kw) if "transport" in kw else
                        real(transport=httpx.MockTransport(lambda r: tavily.append(r) or httpx.Response(500)), **kw))
    monkeypatch.setattr(settings, "zerx_tavily_api_key", "tvly-test")
    monkeypatch.setattr(settings, "zerx_own_search", True)
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Sensex is up."]
    await stream(client, h, msg="sensex today")
    system = fakes["p1"].calls[-1].messages[0].content
    assert "https://owl.example/sensex-0" in system and "bank stocks" in system and not tavily


async def test_owl_button_never_uses_tavily_and_switch_turns_tavily_off(client, gw, monkeypatch):
    _, fakes = gw
    hosts = []
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **kw) if "transport" in kw else
                        real(transport=httpx.MockTransport(lambda r: hosts.append(r.url.host) or httpx.Response(500)), **kw))
    monkeypatch.setattr(settings, "zerx_tavily_api_key", "tvly-test")
    monkeypatch.setattr(settings, "zerx_own_search", True)
    h = await _new_user(client)
    fakes["p1"].outcomes = ["ok", "ok"]
    r = await client.post("/api/chat/stream", headers=h, json={"message": "zzqx unknown thing", "owl_search": True})
    assert r.status_code == 200 and "api.tavily.com" not in hosts and "en.wikipedia.org" in hosts  # Owl live only
    assert (await client.get("/api/usage/me", headers=h)).json()["owl_search"] is True

    monkeypatch.setattr(settings, "zerx_tavily_on", 0)  # the admin switch
    assert (await client.get("/api/usage/me", headers=h)).json()["web_search"] is False
    hosts.clear()
    await client.post("/api/chat/stream", headers=h, json={"message": "latest bitcoin price"})
    assert "api.tavily.com" not in hosts


async def test_search_results_never_make_a_short_message_too_long(client, gw, monkeypatch):
    """ZERX's own search results can be big; the user's 3-word message must still go through, and the agent
    doesn't search the same message a second time."""
    from src.models.db import AsyncSessionLocal, OwlPage, OwlSource
    _, fakes = gw
    async with AsyncSessionLocal() as db:
        src = OwlSource(url="https://owl.example/feed-long", name="Long")
        db.add(src)
        await db.flush()
        db.add_all([OwlPage(source_id=src.id, url=f"https://owl.example/silver-{i}", title=f"Silver rate {i}",
                            text="Silver rate in Ahmedabad today. " * 200) for i in range(4)])
        await db.commit()
    monkeypatch.setattr(settings, "zerx_own_search", True)
    monkeypatch.setattr(settings, "zerx_user_max_input_tokens_per_request", 500)  # below the system prompt alone
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Silver is 92,000."]
    r = await client.post("/api/chat/stream", headers=h, json={"message": "silver rate ahmedabad", "owl_search": True})
    system = fakes["p1"].calls[-1].messages[0].content
    assert "too long" not in r.text and "92,000" in r.text and "Silver rate 0" in system
    assert "- web_search |" not in system  # no second search of the same message
