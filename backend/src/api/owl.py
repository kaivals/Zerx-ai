"""
Owl: a small search engine of your own. It crawls the sources you give it, keeps their pages, and ranks them
for a question by how well they match and how new they are.

    async with owl.Crawler() as crawler:
        pages = await crawler.crawl("https://feeds.bbci.co.uk/news/world/rss.xml")  # [{url, title, text, published}]
    best = owl.rank(pages, "gold price today")                                     # same dicts, best first, + score

A source can be an RSS/Atom feed, a sitemap (sitemap.xml, or a sitemap index), or a web page (Owl finds the
page's feed if it has one, else keeps the page itself). Owl follows each site's robots.txt, says who it is
(OwlBot), only opens public web addresses, and waits on no site longer than a few seconds.

For questions its sources don't cover, `live()` asks Wikipedia's API directly.

Needs only httpx: copy this file into another project as it is; storage is up to you (ZERX keeps pages in
Postgres, see src/api/owl_index.py). Try it:  python -m src.api.owl https://hnrss.org/frontpage "python"
"""
from __future__ import annotations

import asyncio
import html
import ipaddress
import logging
import math
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx

logger = logging.getLogger(__name__)

AGENT = "OwlBot/1.0 (+https://zerx-ai.pages.dev)"
TAG = re.compile(r"<[^>]+>")
NOISE = re.compile(r"(?is)<(script|style|nav|header|footer|aside|svg|noscript|iframe)\b.*?</\1>")  # not <form>: some sites wrap the whole page in one
TEXT_CHARS = 8000          # kept per page
PAGES_PER_SOURCE = 30      # new pages read per source per crawl


def text_of(fragment: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(TAG.sub(" ", fragment or ""))).strip()


def public(url: str) -> bool:
    """Only plain public web addresses: no localhost, no private or internal ones."""
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or host == "localhost" or host.endswith((".local", ".internal")):
        return False
    # ponytail: doesn't resolve DNS, so a public name pointing at a private IP gets through; resolve first if that matters
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return True  # a domain name


def _when(s: str | None) -> datetime | None:
    """RSS (RFC 822) or ISO 8601 date → naive UTC, or None."""
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s) if not s[:4].isdigit() else datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (TypeError, ValueError, IndexError):
        return None
    return d.astimezone(timezone.utc).replace(tzinfo=None) if d.tzinfo else d


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name: str) -> str:
    for c in el:
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return ""


def parse_feed(xml: bytes) -> tuple[str, list[dict]]:
    """("feed" | "sitemap" | "index", items). Items: {url, title, text, published}. Raises if not XML."""
    root = ET.fromstring(xml)
    kind = _local(root.tag)
    items = []
    if kind in ("urlset", "sitemapindex"):
        for el in root:
            loc = _child(el, "loc")
            if loc:
                items.append({"url": loc, "title": "", "text": "", "published": _when(_child(el, "lastmod"))})
        return ("sitemap" if kind == "urlset" else "index"), items
    for el in root.iter():
        name = _local(el.tag)
        if name == "item":  # RSS
            url = _child(el, "link") or _child(el, "guid")
            items.append({"url": url, "title": text_of(_child(el, "title")), "text": text_of(_child(el, "description")),
                          "published": _when(_child(el, "pubDate") or _child(el, "date"))})
        elif name == "entry":  # Atom
            link = next((c.get("href") for c in el if _local(c.tag) == "link" and c.get("rel", "alternate") == "alternate"), "")
            items.append({"url": link, "title": text_of(_child(el, "title")),
                          "text": text_of(_child(el, "summary") or _child(el, "content")),
                          "published": _when(_child(el, "published") or _child(el, "updated"))})
    return "feed", [x for x in items if x["url"]]


def parse_page(url: str, body: str) -> dict:
    """A web page's title and readable text (the <article> part when there is one)."""
    title = re.search(r'(?is)<meta[^>]+property="og:title"[^>]+content="([^"]*)"', body) \
        or re.search(r"(?is)<title[^>]*>(.*?)</title>", body)
    published = re.search(r'(?is)<meta[^>]+property="article:published_time"[^>]+content="([^"]*)"', body)
    rates = ibja_rates(body) if "ibjarates.com" in url else ""
    body = NOISE.sub(" ", body)
    article = re.search(r"(?is)<article\b.*?</article>", body)
    return {"url": url, "title": text_of(title.group(1)) if title else url,
            "text": (rates + text_of(article.group(0) if article else body))[:TEXT_CHARS],
            "published": _when(published.group(1)) if published else None}


def _inr(n: float) -> str:
    """Indian digit grouping: 12534500 -> ₹1,25,34,500."""
    whole = str(int(n + 0.5))  # half up, like IBJA (round() would give 12534 for 12534.5)
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        head, tail = head[:-2], head[-2:] + "," + tail
    return "₹" + (head + "," if head else "") + tail


def ibja_rates(body: str) -> str:
    """IBJA's rates table as a sentence with units, so any model reads it right (the page itself shows bare
    numbers, with "per 10gm / per 1kg" far below). "" if the page's labels change.
    ponytail: one site-specific reader; add one like it per rates site Owl crawls."""
    got: dict[str, float] = {}
    for name, session, value in re.findall(r'id="lbl(\w+?)_(AM|PM)"[^>]*>\s*([\d.]+)', body):
        if session == "AM" or name not in got:  # PM (evening) rate when published, else the morning one
            got.setdefault(name, float(value))
        if session == "PM":
            got[name] = float(value)
    g24, g22, ag = got.get("Gold999"), got.get("Gold916"), got.get("Silver999")
    if not (g24 and ag):
        return ""
    day = datetime.now(timezone.utc).astimezone(timezone(timedelta(hours=5, minutes=30))).strftime("%d %B %Y")
    out = (f"Latest IBJA official gold and silver rates, as read on {day} (IST). 24 carat gold (999): "
           f"{_inr(g24)} per 10 grams, {_inr(g24 / 10)} per gram, {_inr(g24 * 100)} per kg. ")
    if g22:
        out += f"22 carat gold (916): {_inr(g22)} per 10 grams, {_inr(g22 / 10)} per gram. "
    out += (f"Silver (999): {_inr(ag)} per kg, {_inr(ag / 1000)} per gram. These are the national benchmark "
            "that jewellers across India price from, including Ahmedabad, Mumbai, Delhi and Chennai; they "
            "exclude 3% GST and making charges. IBJA publishes no rates on weekends and holidays. ")
    return out


def feed_link(page_url: str, body: str) -> str | None:
    """The RSS/Atom feed a page points to, if any."""
    for tag in re.findall(r"(?is)<link\b[^>]*>", body):
        if re.search(r'type="application/(rss|atom)\+xml"', tag, re.I):
            href = re.search(r'href="([^"]+)"', tag)
            if href:
                return urljoin(page_url, html.unescape(href.group(1)))
    return None


class Crawler:
    """One crawl session: a shared HTTP client and a robots.txt cache. Use as `async with Crawler() as c:`."""

    def __init__(self, timeout: float = 8, concurrency: int = 4):
        self._robots: dict[str, RobotFileParser] = {}
        self._gate = asyncio.Semaphore(concurrency)
        self.client = httpx.AsyncClient(timeout=timeout, follow_redirects=True, headers={"User-Agent": AGENT},
                                        event_hooks={"request": [self._only_public]})

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.client.aclose()

    @staticmethod
    async def _only_public(request: httpx.Request):
        if not public(str(request.url)):  # also catches redirects to private addresses
            raise httpx.RequestError("not a public address", request=request)

    async def allowed(self, url: str) -> bool:
        u = urlparse(url)
        base = f"{u.scheme}://{u.netloc}"
        if base not in self._robots:
            rp = RobotFileParser()
            try:
                r = await self.client.get(base + "/robots.txt")
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])  # no robots.txt = all allowed
            except httpx.HTTPError:
                rp.parse([])
            self._robots[base] = rp
        return self._robots[base].can_fetch(AGENT, url)

    async def get(self, url: str) -> httpx.Response | None:
        if not public(url) or not await self.allowed(url):
            return None
        async with self._gate:
            try:
                r = await self.client.get(url)
            except httpx.HTTPError:
                return None
        return r if r.status_code == 200 else None

    async def page(self, url: str) -> dict | None:
        r = await self.get(url)
        if r is None or "html" not in r.headers.get("content-type", ""):
            return None
        # In a thread: parsing hundreds of pages on a small server would otherwise freeze every chat meanwhile.
        return await asyncio.to_thread(parse_page, str(r.url), r.text[:600_000])

    async def crawl(self, source: str, skip: set[str] = frozenset(), limit: int = PAGES_PER_SOURCE) -> list[dict]:
        """New pages from one source (urls in `skip` are already kept). Never raises; [] if the source fails."""
        try:
            return await self._crawl(source, skip, limit)
        except Exception as e:
            logger.warning("Owl: crawling %s failed: %s", source, type(e).__name__)
            return []

    async def _crawl(self, source: str, skip, limit) -> list[dict]:
        r = await self.get(source)
        if r is None:
            return []
        if "html" in r.headers.get("content-type", "") and not r.text.lstrip().startswith("<?xml"):
            feed = feed_link(str(r.url), r.text)
            if feed and feed != source:
                return await self._crawl(feed, skip, limit)
            page = await asyncio.to_thread(parse_page, str(r.url), r.text[:600_000])
            return [{**page, "source_page": True}]  # always: a page source is re-read each crawl (prices change)
        kind, items = await asyncio.to_thread(parse_feed, r.content)
        if kind == "index":  # a sitemap of sitemaps: the newest few
            items.sort(key=lambda x: x["published"] or datetime.min, reverse=True)
            items = [x for sub in await asyncio.gather(*(self._crawl(s["url"], skip, limit) for s in items[:3]))
                     for x in sub]
            return items[:limit]
        items.sort(key=lambda x: x["published"] or datetime.min, reverse=True)
        new = [x for x in items if x["url"] not in skip and public(x["url"]) and await self.allowed(x["url"])][:limit]
        pages = await asyncio.gather(*(self.page(x["url"]) for x in new))
        out = []
        for item, page in zip(new, pages):
            if page and len(page["text"]) > len(item["text"]):  # the full article, keeping the feed's title and date
                item = {**page, "title": item["title"] or page["title"], "published": item["published"] or page["published"]}
            if kind == "sitemap" and not page:
                continue  # a sitemap entry has no text of its own
            out.append(item)
        return out


STOP = set("a an and are as at be by for from has have how i in is it its of on or that the this to was were what "
           "when where which who why will with you your me my do does did can about tell show give get please "
           "kya hai ka ki ke mein aur".split())


def terms(query: str) -> list[str]:
    return [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1 and w not in STOP]


# Words that say "now" or "a number" but not what about: they help a match, never make one alone.
WEAK = {"current", "currently", "today", "latest", "now", "price", "prices", "rate", "rates", "news", "live", "new"}
PRICE = {"price", "prices", "rate", "rates"}


def rank(pages: list[dict], query: str, limit: int = 5, now: datetime | None = None) -> list[dict]:
    """Pages that match the question's topic words (all of them for one or two, half for more), best first.
    Title words count 3x, words like "today" count less, and a page loses half its score every 2 days."""
    words = terms(query)
    if not words:
        return []
    strong = [w for w in words if w not in WEAK] or words
    need = (len(strong) + 1) // 2  # half: "silver price in ahmedabad" may find a national rates page
    pricey = any(w in PRICE for w in words)
    whole = {w: re.compile(rf"\b{re.escape(w)}(?:s|es)?\b") for w in words}  # "gold" isn't "golden"
    now = now or datetime.utcnow()
    scored = []
    for p in pages:
        title, body = (p.get("title") or "").lower(), (p.get("text") or "").lower()
        source = (p.get("source") or "").lower()  # "BBC News · World" answers "world news"
        hits = {w: (0.3 if w in WEAK else 1) * (3 * len(whole[w].findall(title)) + min(len(whole[w].findall(body)), 5)
                                               + 2 * len(whole[w].findall(source))) for w in words}
        matched = sum(1 for w in strong if hits[w])
        if matched < need:
            continue
        age_days = max(0.0, (now - (p.get("published") or p.get("fetched_at") or now)).total_seconds() / 86400)
        score = sum(hits.values()) * (matched / len(strong)) * 0.5 ** (age_days / 2)
        if any(whole[w].search(source) for w in strong):
            score *= 2  # the question names this source's category: "world news" → BBC World
        if pricey and any(w in title for w in PRICE) and any(whole[w].search(title + " " + source) for w in strong):
            score *= 3  # a price question: a rates page beats a story that mentions the metal
        scored.append({**p, "score": round(score, 3)})
    return sorted(scored, key=lambda p: p["score"], reverse=True)[:limit]


def snippet(text: str, query: str, chars: int = 450) -> str:
    """The part of a page that best matches the question, about `chars` long. Words like "today" or "price"
    count less than "silver", and numbers count a little (prices, scores). A model reads this much faster
    than the whole page, and on Cloudflare it costs fewer neurons."""
    text, words = text or "", terms(query)
    if not words or len(text) <= chars:
        return text[:chars]
    low, scores = text.lower(), []
    # A word all over the page ("RBI" on RBI's site) says little about where the answer is; a rare one ("repo") does.
    weight = {w: (0.3 if w in WEAK else 1) / (1 + math.log1p(low.count(w) / 3)) for w in words}
    for at in range(0, max(1, len(low) - chars // 2), chars // 4):
        win = low[at:at + chars]
        score = sum(weight[w] * (1 + 0.1 * min(win.count(w), 3)) for w in words if w in win)
        scores.append((score + 0.01 * min(40, sum(ch.isdigit() for ch in win)), at))  # some numbers: prices
    best = max(sc for sc, _ in scores)
    best_at = next(at for sc, at in scores if sc >= 0.8 * best)  # the earliest good part: pages lead with what's new
    start = text.rfind(" ", 0, best_at) + 1 if best_at else 0  # begin at a whole word
    return text[start:start + chars].strip()


async def live(query: str) -> list[dict]:
    """Ask Wikipedia right now, for questions Owl's own sources don't cover. [{title, url, content}]; [] on failure.
    Its robots.txt closes /w/ to crawlers, but Wikimedia's API rules let bots that name themselves use the API,
    as OwlBot does. (Google News RSS is not used: its robots.txt forbids bots.)"""
    async with Crawler(timeout=10) as c:
        try:
            r = await c.client.get("https://en.wikipedia.org/w/api.php", params={
                "action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"})
            hits = r.json().get("query", {}).get("search", []) if r.status_code == 200 else []
        except (httpx.HTTPError, ValueError):
            return []
        return [{"title": h["title"], "content": text_of(h.get("snippet", "")),
                 "url": f"https://en.wikipedia.org/wiki/{quote_plus(h['title'].replace(' ', '_'))}"} for h in hits]


if __name__ == "__main__":
    async def _demo(source: str, query: str):
        async with Crawler() as c:
            pages = await c.crawl(source)
        print(f"{len(pages)} page(s) crawled from {source}\n")
        for p in rank(pages, query) if query else pages[:5]:
            print(f"{p['title']}\n  {p['url']}\n  {p.get('published')} · {p['text'][:200]}\n")
    asyncio.run(_demo(sys.argv[1] if len(sys.argv) > 1 else "https://hnrss.org/frontpage", " ".join(sys.argv[2:])))
