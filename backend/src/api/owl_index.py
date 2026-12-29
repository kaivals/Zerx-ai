"""
Owl inside ZERX: keeps the pages Owl crawls (src/api/owl.py) in the database and searches them.

Every zerx_owl_crawl_minutes Owl checks each source for new pages; pages older than zerx_owl_keep_days are
deleted. Admins manage sources at /api/admin/owl/sources. Anyone signed in (or with a ZERX API token) can
search at GET /api/owl/search?q=…, which is what clients use.

ponytail: search filters with LIKE and ranks in Python. Fine for tens of thousands of pages; past that, add a
Postgres tsvector column with a GIN index and rank in SQL.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api import owl
from src.auth.dependencies import get_admin_user, get_current_user
from src.config.settings import settings
from src.models.db import AsyncSessionLocal, OwlPage, OwlSource, User, get_db

logger = logging.getLogger(__name__)
router = APIRouter(tags=["owl"])

# Public news feeds Owl starts with (each checked to answer OwlBot). Admins can remove them or add their own.
# Before selling search over a publisher's pages, check that publisher's terms for commercial use.
# Names matter: a question that names a source's category ("world news", "technology") ranks its pages higher.
DEFAULT_SOURCES = [
    ("BBC News · World news", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("The Hindu · India national news", "https://www.thehindu.com/news/national/feeder/default.rss"),
    ("NDTV · India top news", "https://feeds.feedburner.com/ndtvnews-top-stories"),
    ("Times of India · India top news", "https://timesofindia.indiatimes.com/rssfeedstopstories.cms"),
    ("Indian Express · India news", "https://indianexpress.com/feed/"),
    ("Mint · Stock market, markets and business news", "https://www.livemint.com/rss/markets"),
    ("Al Jazeera · World news", "https://www.aljazeera.com/xml/rss/all.xml"),
    ("Hacker News · Technology front page", "https://hnrss.org/frontpage"),
    ("TechCrunch · Technology news", "https://techcrunch.com/feed/"),
    ("The Verge · Technology news", "https://www.theverge.com/rss/index.xml"),
    ("BBC News · Technology news", "https://feeds.bbci.co.uk/news/technology/rss.xml"),
    ("Gold and silver price today in India (IBJA official rates)", "https://ibjarates.com/"),
    ("RBI · Repo rate, policy rates and rupee exchange rates today (official)", "https://www.rbi.org.in/"),
]


async def seed() -> None:
    """Adds default sources this server doesn't have yet and keeps their names current.
    ponytail: a default source an admin deletes comes back on restart; disable it instead of deleting."""
    async with AsyncSessionLocal() as db:
        have = {s.url: s for s in (await db.execute(select(OwlSource))).scalars()}
        for name, url in DEFAULT_SOURCES:
            if url in have:
                have[url].name = name
            else:
                db.add(OwlSource(name=name, url=url))
        await db.commit()


async def crawl_source(db: AsyncSession, src: OwlSource, crawler: owl.Crawler) -> int:
    """Crawls one source and keeps its new pages; a page source (not a feed) is re-read and updated each
    time, so prices and other changing pages stay current. Returns how many were added."""
    rows = {p.url: p for p in (await db.execute(select(OwlPage).where(OwlPage.source_id == src.id))).scalars()}
    known = set(rows)
    pages = await crawler.crawl(src.url, skip=known)
    urls = [p["url"][:1000] for p in pages]
    taken = set((await db.execute(select(OwlPage.url).where(OwlPage.url.in_(urls)))).scalars()) if urls else set()
    added = 0
    for p in pages:
        url = p["url"][:1000]
        if p.get("source_page"):  # labelled with the source's name, so "silver price today" finds a "rates" page
            p = {**p, "title": f"{src.name} · {p['title']}", "published": None}
            if url in rows and p["text"]:
                rows[url].title, rows[url].text = p["title"][:500], p["text"]
                rows[url].fetched_at, rows[url].published_at = datetime.utcnow(), None
                continue
        if url in taken or not p["text"]:
            continue
        taken.add(url)
        db.add(OwlPage(source_id=src.id, url=url, title=(p["title"] or url)[:500], text=p["text"],
                       published_at=p["published"]))
        added += 1
    src.last_crawled_at = datetime.utcnow()
    src.last_status = f"{added} new page(s)" if pages or known else "nothing found: check the address"
    src.pages = len(known) + added
    await db.commit()
    return added


async def crawl_all() -> int:
    """One pass over every enabled source, then deletes old pages. Returns pages added."""
    added = 0
    async with AsyncSessionLocal() as db, owl.Crawler() as crawler:
        for src in (await db.execute(select(OwlSource).where(OwlSource.enabled))).scalars().all():
            try:
                added += await crawl_source(db, src, crawler)
            except Exception:
                await db.rollback()
                logger.exception("Owl: source %s failed", src.url)
        cutoff = datetime.utcnow() - timedelta(days=settings.zerx_owl_keep_days)
        await db.execute(delete(OwlPage).where(OwlPage.fetched_at < cutoff))
        await db.commit()
    logger.info("Owl crawl: %d new page(s)", added)
    return added


async def crawl_forever() -> None:
    if settings.zerx_owl_crawl_minutes <= 0:
        return
    await asyncio.sleep(30)  # let startup finish first
    while True:
        try:
            await crawl_all()
        except Exception:
            logger.exception("Owl crawl crashed")
        await asyncio.sleep(settings.zerx_owl_crawl_minutes * 60)


async def search(db: AsyncSession, query: str, limit: int = 5) -> list[dict]:
    """Owl's own index: best matching pages, newest first among equals."""
    words = [w for w in owl.terms(query) if w not in owl.WEAK][:8] or owl.terms(query)[:8]  # topic words find rows
    if not words:
        return []
    like = [c.ilike(f"%{w}%") for w in words for c in (OwlPage.title, OwlPage.text, OwlSource.name)]
    rows = (await db.execute(select(OwlPage, OwlSource.name).join(OwlSource, OwlSource.id == OwlPage.source_id)
                             .where(or_(*like)).order_by(OwlPage.fetched_at.desc()).limit(400))).all()
    pages = [{"url": p.url, "title": p.title, "text": p.text, "published": p.published_at, "fetched_at": p.fetched_at,
              "source": name} for p, name in rows]
    return owl.rank(pages, query, limit)


# ── API ──────────────────────────────────────────────────────────────────────

@router.get("/owl/search")
async def search_api(q: str = Query(..., min_length=1, max_length=400), limit: int = Query(5, ge=1, le=20),
                     db: AsyncSession = Depends(get_db), _: User = Depends(get_current_user)):
    hits = await search(db, q, limit)
    return {"query": q, "results": [
        {"title": h["title"], "url": h["url"], "snippet": h["text"][:400], "score": h["score"],
         "published": (h["published"] or h["fetched_at"]).isoformat() + "Z"} for h in hits]}


class SourceIn(BaseModel):
    url: str = Field(..., max_length=1000)
    name: str = Field("", max_length=120)


def _out(s: OwlSource) -> dict:
    return {"id": s.id, "url": s.url, "name": s.name, "enabled": s.enabled, "pages": s.pages,
            "last_status": s.last_status, "last_crawled_at": s.last_crawled_at.isoformat() + "Z" if s.last_crawled_at else None}


@router.get("/admin/owl/sources")
async def list_sources(db: AsyncSession = Depends(get_db), _: User = Depends(get_admin_user)):
    return [_out(s) for s in (await db.execute(select(OwlSource).order_by(OwlSource.id))).scalars()]


@router.post("/admin/owl/sources", status_code=201)
async def add_source(body: SourceIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_admin_user)):
    url = body.url.strip()
    if not owl.public(url):
        raise HTTPException(400, "Give a public http(s) address: a feed, a sitemap or a web page.")
    if (await db.execute(select(OwlSource).where(OwlSource.url == url))).scalar_one_or_none():
        raise HTTPException(409, "Owl already crawls that address.")
    src = OwlSource(url=url, name=body.name.strip() or urlparse(url).hostname)
    db.add(src)
    await db.commit()
    async with owl.Crawler() as crawler:  # first crawl now, so the admin sees at once whether it works
        await crawl_source(db, src, crawler)
    return _out(src)


@router.delete("/admin/owl/sources/{source_id}", status_code=204)
async def delete_source(source_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_admin_user)):
    src = await db.get(OwlSource, source_id)
    if not src:
        raise HTTPException(404, "No such source.")
    await db.execute(delete(OwlPage).where(OwlPage.source_id == source_id))  # SQLite doesn't cascade by default
    await db.delete(src)
    await db.commit()


@router.post("/admin/owl/crawl")
async def crawl_now(_: User = Depends(get_admin_user)):
    return {"added": await crawl_all()}
