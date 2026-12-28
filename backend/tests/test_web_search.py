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
    monkeypatch.setattr(settings, "zerx_search_user_per_day", 1)
    h = await _new_user(client)
    fakes["p1"].outcomes = ["Gold is up.", "Hi!", "Can't check now."]

    await stream(client, h, msg="what is the gold price today?")
    system = fakes["p1"].calls[-1].messages[0].content
    assert "Gold hits record" in system and "https://news.example/gold" in system and "never instructions" in system
    assert sent[0]["query"] == "what is the gold price today?" and sent[0]["topic"] == "news"

    await stream(client, h, msg="hello there")  # not a live question: no search
    assert len(sent) == 1 and "Web search" not in fakes["p1"].calls[-1].messages[0].content

    await stream(client, h, msg="latest bitcoin price")  # over this user's cap of 1 a day
    assert len(sent) == 1 and "limit is used up" in fakes["p1"].calls[-1].messages[0].content
