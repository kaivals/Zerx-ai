"""Owl: parses feeds, sitemaps and pages, obeys robots.txt, stays on public addresses, ranks by match and
freshness; admins add sources, the crawl keeps pages, signed-in users search them."""
from datetime import datetime, timedelta

import httpx

from src.api import owl, owl_index
from tests.conftest import _new_user
from tests.test_registry_cache import make_admin

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>Gold hits record high</title><link>https://news.example/gold</link>
<pubDate>Mon, 28 Dec 2026 08:00:00 GMT</pubDate><description>&lt;p&gt;Gold rose 2%&lt;/p&gt;</description></item>
<item><title>Secret page</title><link>https://news.example/private/x</link><pubDate>Mon, 28 Dec 2026 07:00:00 GMT</pubDate></item>
<item><title>Sneaky</title><link>https://news.example/redirect</link></item>
</channel></rss>"""
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Owl ships</title>
<link rel="alternate" href="https://blog.example/owl"/><updated>2026-12-28T10:00:00Z</updated><summary>It crawls.</summary></entry></feed>"""
SITEMAP = b"""<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
<url><loc>https://news.example/gold</loc><lastmod>2026-12-28</lastmod></url></urlset>"""
ARTICLE = ('<html><head><title>Gold | News</title><script>track()</script></head><body><nav>Menu</nav>'
           '<article><h1>Gold hits record high</h1><p>Gold rose 2% today as buyers rushed in.</p></article></body></html>')


def handler(req: httpx.Request) -> httpx.Response:
    path = req.url.path
    if path == "/robots.txt":
        return httpx.Response(200, text="User-agent: *\nDisallow: /private/")
    if path == "/feed":
        return httpx.Response(200, content=RSS, headers={"content-type": "application/rss+xml"})
    if path == "/redirect":
        return httpx.Response(302, headers={"location": "http://127.0.0.1/admin"})
    if path == "/gold":
        return httpx.Response(200, text=ARTICLE, headers={"content-type": "text/html"})
    if path == "/private/x":
        raise AssertionError("robots.txt said no")
    return httpx.Response(404)


def mock(monkeypatch):
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **kw) if "transport" in kw
                        else real(*a, transport=httpx.MockTransport(handler), **kw))


def test_parses_rss_atom_sitemap_and_pages():
    kind, items = owl.parse_feed(RSS)
    assert kind == "feed" and items[0]["title"] == "Gold hits record high" and items[0]["text"] == "Gold rose 2%"
    assert items[0]["published"] == datetime(2026, 12, 28, 8)
    kind, items = owl.parse_feed(ATOM)
    assert items[0]["url"] == "https://blog.example/owl" and items[0]["published"] == datetime(2026, 12, 28, 10)
    assert owl.parse_feed(SITEMAP)[0] == "sitemap"
    page = owl.parse_page("https://news.example/gold", ARTICLE)
    assert page["title"] == "Gold | News" and page["text"] == "Gold hits record high Gold rose 2% today as buyers rushed in."
    assert owl.feed_link("https://x.example/a", '<link rel="alternate" type="application/rss+xml" href="/rss">') \
        == "https://x.example/rss"


async def test_crawl_obeys_robots_and_stays_public(monkeypatch):
    mock(monkeypatch)
    async with owl.Crawler() as c:
        pages = await c.crawl("https://news.example/feed")
    assert [p["url"] for p in pages] == ["https://news.example/gold", "https://news.example/redirect"]
    assert "rushed in" in pages[0]["text"]  # the full article, not just the feed's line
    assert pages[1]["text"] == ""  # its redirect to 127.0.0.1 was refused, so nothing from it was read


def test_rank_prefers_matches_and_fresh_pages():
    now = datetime(2026, 12, 29)
    pages = [{"title": "Gold price today", "text": "gold", "published": now - timedelta(days=6)},
             {"title": "Gold price today", "text": "gold", "published": now},
             {"title": "Cricket", "text": "nothing about it", "published": now}]
    best = owl.rank(pages, "what is the gold price today?", now=now)
    assert len(best) == 2 and best[0]["published"] == now


def test_price_question_finds_the_rates_page():
    """The user's real question: a city-less national rates page beats city crime news, and gold isn't golden."""
    now = datetime(2026, 12, 29)
    pages = [{"title": "Gold and silver price today in India (IBJA) · RATES", "text": "Silver 999 148850 Gold 999 125345",
              "published": now},
             {"title": "Thieves take silver from Ahmedabad shop", "text": "silver jewellery stolen in Ahmedabad", "published": now},
             {"title": "Metro Golden Line opens in Ahmedabad", "text": "golden line", "published": now}]
    assert owl.rank(pages, "what is the today silver price in ahmedabad", now=now)[0]["text"].startswith("Silver 999")
    best = owl.rank(pages, "what is current gold price in ahmedabad", now=now)
    assert best[0]["text"].startswith("Silver 999") and all("Golden" not in p["title"] or p["score"] < best[0]["score"] for p in best)


def test_only_public_addresses():
    assert owl.public("https://example.com/a")
    for bad in ("http://localhost:8000", "http://127.0.0.1/", "http://10.0.0.5/", "file:///etc/passwd",
                "http://169.254.169.254/latest", "http://db.internal/"):
        assert not owl.public(bad), bad


async def test_admin_adds_source_and_users_search(client, monkeypatch):
    mock(monkeypatch)
    admin = await _new_user(client)  # (the first user ever is an admin anyway)
    await make_admin(client, admin)
    user = await _new_user(client)

    r = await client.post("/api/admin/owl/sources", headers=user, json={"url": "https://news.example/feed"})
    assert r.status_code == 403
    assert (await client.post("/api/admin/owl/sources", headers=admin, json={"url": "http://10.0.0.1/"})).status_code == 400

    r = await client.post("/api/admin/owl/sources", headers=admin, json={"url": "https://news.example/feed", "name": "News"})
    assert r.status_code == 201 and r.json()["pages"] == 1, r.text  # crawled at once; the redirect page had no text
    assert (await client.post("/api/admin/owl/crawl", headers=admin)).json() == {"added": 0}  # nothing new

    r = await client.get("/api/owl/search", headers=user, params={"q": "gold record"})
    hits = r.json()["results"]
    assert hits[0]["url"] == "https://news.example/gold" and "rushed in" in hits[0]["snippet"]
    assert (await client.get("/api/owl/search", headers=user, params={"q": "cricket"})).json()["results"] == []
    assert (await client.get("/api/owl/search", params={"q": "gold"})).status_code in (401, 403)

    sources = (await client.get("/api/admin/owl/sources", headers=admin)).json()
    news = next(s for s in sources if s["url"] == "https://news.example/feed")
    assert (await client.delete(f"/api/admin/owl/sources/{news['id']}", headers=admin)).status_code == 204
    assert (await client.get("/api/owl/search", headers=user, params={"q": "gold record"})).json()["results"] == []


async def test_admin_makes_another_account_admin(client):
    admin = await _new_user(client)
    await make_admin(client, admin)
    other = await _new_user(client)
    me = (await client.get("/api/auth/me", headers=other)).json()
    r = await client.post("/api/admin/users/role", headers=other, json={"email": me["email"], "role": "admin"})
    assert r.status_code == 403  # a normal user can't
    r = await client.post("/api/admin/users/role", headers=admin, json={"email": me["email"].upper(), "role": "admin"})
    assert r.json() == {"email": me["email"], "role": "admin"}
    assert (await client.get("/api/admin/limits", headers=other)).status_code == 200
    assert (await client.post("/api/admin/users/role", headers=admin, json={"email": "nobody@example.com", "role": "admin"})).status_code == 404


def test_snippet_keeps_the_matching_sentences():
    text = "The weather was mild. " * 30 + "Silver rose to 92,000 rupees a kilo in Ahmedabad. " + "Gold stayed flat. " * 30
    s = owl.snippet(text, "silver price in ahmedabad today", chars=120)
    assert "Silver rose to 92,000 rupees a kilo in Ahmedabad." in s and s.count("weather") <= 3
    assert owl.snippet("no sentences match here", "silver", chars=10) == "no sentenc"


async def test_crawl_keeps_the_server_responsive(monkeypatch):
    """Parsing runs in a thread, so other requests are served while Owl reads pages."""
    import asyncio
    import time
    mock(monkeypatch)
    real = owl.parse_page
    monkeypatch.setattr(owl, "parse_page", lambda *a: (time.sleep(0.3), real(*a))[1])  # a slow page
    ticks = 0

    async def heartbeat():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.05)
            ticks += 1
    hb = asyncio.create_task(heartbeat())
    async with owl.Crawler() as c:
        await c.crawl("https://news.example/feed")
    hb.cancel()
    assert ticks >= 4  # the event loop kept running during the 0.3 s parse


async def test_a_page_source_is_reread_each_crawl(client, monkeypatch):
    """A price page (not a feed) is updated in place every crawl and labelled with the source's name."""
    from sqlalchemy import select
    from src.models.db import AsyncSessionLocal, OwlPage, OwlSource
    price = {"v": "148850"}

    def site(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/robots.txt":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/html"},
                              text=f"<html><title>RATES</title><body><form>Silver 999 {price['v']}</form></body></html>")
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, **kw) if "transport" in kw
                        else real(*a, transport=httpx.MockTransport(site), **kw))
    async with AsyncSessionLocal() as db:
        src = OwlSource(url="https://rates.example/", name="Silver price today")
        db.add(src)
        await db.commit()
        async with owl.Crawler() as c:
            assert await owl_index.crawl_source(db, src, c) == 1
            price["v"] = "150000"
            assert await owl_index.crawl_source(db, src, c) == 0  # updated, not added again
        page = (await db.execute(select(OwlPage).where(OwlPage.source_id == src.id))).scalar_one()
        assert page.text.endswith("Silver 999 150000") and page.title == "Silver price today · RATES"
        assert [h["url"] for h in await owl_index.search(db, "silver price today", 3)] == ["https://rates.example/"]


async def test_tavily_shaped_search_and_extract(client, monkeypatch):
    """A Tavily client works against Owl: same request, same response fields, key in header or body."""
    from tests.test_tokens import new_token
    mock(monkeypatch)
    admin = await _new_user(client)
    await make_admin(client, admin)
    assert (await client.post("/api/admin/owl/sources", headers=admin,
                              json={"url": "https://news.example/feed", "name": "News"})).status_code == 201
    _, key = await new_token(client, admin, scopes=["search"])
    _, chat_only = await new_token(client, admin, scopes=["chat"])

    r = await client.post("/api/owl/search", json={"query": "gold record", "max_results": 3, "api_key": key})
    assert r.status_code == 200, r.text
    body = r.json()
    assert set(body) >= {"query", "answer", "images", "results", "response_time", "request_id"}
    hit = body["results"][0]
    assert set(hit) >= {"title", "url", "content", "score", "published_date", "raw_content"}
    assert "gold" in hit["content"].lower() and 0 < hit["score"] <= 1 and hit["raw_content"] is None

    hdr = {"Authorization": f"Bearer {key}"}
    assert (await client.post("/api/owl/search", headers=hdr, json={"query": "gold record",
            "exclude_domains": ["news.example"]})).json()["results"] == []
    assert (await client.post("/api/owl/search", json={"query": "gold"})).status_code == 401
    assert (await client.post("/api/owl/search", json={"query": "gold", "api_key": chat_only})).status_code == 403

    r = await client.post("/api/owl/extract", headers=hdr, json={"urls": ["https://news.example/gold", "http://10.0.0.1/"]})
    assert [x["url"] for x in r.json()["results"]] == ["https://news.example/gold"]
    assert [x["url"] for x in r.json()["failed_results"]] == ["http://10.0.0.1/"]


def test_ibja_rates_become_a_sentence_with_units():
    html = ('<title>IBJA</title><span id="lblGold999_AM">125345</span><span id="lblGold999_PM"></span>'
            '<span id="lblGold916_AM">114816</span><span id="lblSilver999_AM">148850</span>'
            '<span id="lblSilver999_PM">149000</span><table>Gold 999 125345 Silver 999 148850</table>')
    text = owl.parse_page("https://ibjarates.com/", html)["text"]
    assert "24 carat gold (999): ₹1,25,345 per 10 grams, ₹12,535 per gram, ₹1,25,34,500 per kg" in text
    assert "Silver (999): ₹1,49,000 per kg" in text  # the evening rate once published
    assert owl.snippet(text, "current gold price in ahmedabad").startswith("Latest IBJA")
    assert "Latest IBJA" not in owl.parse_page("https://other.example/", html)["text"]


async def test_live_answers_weather_currency_crypto(monkeypatch):
    """Weather, currency and crypto questions get a live number as a sentence with units; others get none."""
    from src.api import owl_instant

    def api(req: httpx.Request) -> httpx.Response:
        host, q = req.url.host, dict(req.url.params)
        if host == "en.wikipedia.org" and q.get("prop") == "coordinates":
            return httpx.Response(200, json={"query": {"pages": {"1": {"title": q["titles"],
                                  "coordinates": [{"lat": 23.02, "lon": 72.57}]}}}})
        if host == "api.met.no":
            hour = {"instant": {"details": {"air_temperature": 26.4, "relative_humidity": 38, "wind_speed": 3.6}},
                    "next_1_hours": {"summary": {"symbol_code": "clearsky_day"}, "details": {"precipitation_amount": 0}}}
            return httpx.Response(200, json={"properties": {"timeseries": [{"data": hour}] * 24}})
        if host == "api.frankfurter.dev":
            return httpx.Response(200, json={"date": "2026-12-28", "rates": {q["symbols"]: 93.5}})
        if host == "api.coinbase.com":
            return httpx.Response(200, json={"data": {"amount": "4799554" if "INR" in req.url.path else "48741.6"}})
        return httpx.Response(404)
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **kw: real(*a, transport=httpx.MockTransport(api), **kw))

    [w] = await owl_instant.answer("weather in ahmedabad today")
    assert "Weather in Ahmedabad" in w["content"] and "26°C, clear sky" in w["content"] and "met.no" in w["url"]
    [fx] = await owl_instant.answer("dollar to rupee rate today")
    assert "1 US dollar (USD) = ₹93.50" in fx["content"]
    [btc] = await owl_instant.answer("bitcoin price")
    assert "₹47,99,554 / US$48,741.60" in btc["content"]
    assert await owl_instant.answer("who won the cricket match in mumbai") == []  # "won" isn't a currency here
    assert await owl_instant.answer("what is the gold price in rupees") == []


def test_follow_up_questions_keep_the_topic():
    from src.api.web_search import search_query
    gold = "what is the current gold price in ahmedabad"
    assert search_query("give me 1 kg price", gold) == f"{gold} give me 1 kg price"
    assert search_query("tell me more", gold).startswith(gold)
    assert search_query("weather in mumbai", gold) == "weather in mumbai"  # a new topic starts fresh
    assert search_query("and silver?", gold) == "and silver?"
    assert search_query("give me 1 kg price") == "give me 1 kg price"
