"""
Owl's live answers: questions whose answer is a number that changes by the minute, fetched from an open data
API at the moment of asking and written as a sentence with units, so any model reads it right.

    weather in <city>   → MET Norway forecast (free, commercial use allowed with credit; city → coordinates
                          from Wikipedia)
    <currency> to <cur> → European Central Bank reference rates via Frankfurter (free, open source)
    <coin> price        → Coinbase public spot price
    who / what is ...   → Wikipedia's top article (facts, not news)

answer(query) returns [{title, url, content}] (usually 0 or 1 items) and never raises.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone

import httpx

from src.api import owl

logger = logging.getLogger(__name__)
IST = timezone(timedelta(hours=5, minutes=30))

WEATHER = re.compile(r"\b(weather|temperature|temp|forecast|rain|raining|humidity|mausam|hawaman)\b", re.I)
NOT_CITY = {"weather", "temperature", "temp", "forecast", "rain", "raining", "humidity", "mausam", "hawaman", "in",
            "of", "at", "for", "today", "now", "current", "currently", "tomorrow", "what", "whats", "is", "the",
            "how", "will", "it", "be", "live", "latest", "right", "city", "kya", "hai", "ka", "ki", "aaj", "me", "mein"}

CURRENCIES = {"usd": "USD", "dollar": "USD", "dollars": "USD", "$": "USD", "eur": "EUR", "euro": "EUR",
              "euros": "EUR", "gbp": "GBP", "pound": "GBP", "pounds": "GBP", "jpy": "JPY", "yen": "JPY",
              "inr": "INR", "rupee": "INR", "rupees": "INR", "rs": "INR", "cny": "CNY", "yuan": "CNY",
              "aud": "AUD", "cad": "CAD", "chf": "CHF", "sgd": "SGD", "hkd": "HKD", "krw": "KRW",  # not "won": "who won the match in..."
             
              "thb": "THB", "baht": "THB", "myr": "MYR", "ringgit": "MYR", "nzd": "NZD", "zar": "ZAR", "rand": "ZAR"}
NAMES = {"USD": "US dollar", "EUR": "euro", "GBP": "British pound", "JPY": "Japanese yen", "INR": "Indian rupee",
         "CNY": "Chinese yuan", "AUD": "Australian dollar", "CAD": "Canadian dollar", "CHF": "Swiss franc",
         "SGD": "Singapore dollar", "HKD": "Hong Kong dollar", "KRW": "South Korean won", "THB": "Thai baht",
         "MYR": "Malaysian ringgit", "NZD": "New Zealand dollar", "ZAR": "South African rand"}
SYMBOL = {"INR": "₹", "USD": "US$", "EUR": "€", "GBP": "£", "JPY": "¥"}

COINS = {"bitcoin": ("BTC", "Bitcoin"), "btc": ("BTC", "Bitcoin"), "ethereum": ("ETH", "Ethereum"),
         "eth": ("ETH", "Ethereum"), "solana": ("SOL", "Solana"), "sol": ("SOL", "Solana"),
         "dogecoin": ("DOGE", "Dogecoin"), "doge": ("DOGE", "Dogecoin"), "xrp": ("XRP", "XRP"),
         "ripple": ("XRP", "XRP"), "litecoin": ("LTC", "Litecoin"), "ltc": ("LTC", "Litecoin"),
         "cardano": ("ADA", "Cardano"), "ada": ("ADA", "Cardano"), "polygon": ("POL", "Polygon")}

FACT = re.compile(r"^\s*(who|what|when|where|which|how many|how much|how old|define|meaning of|capital of)\b", re.I)


def _words(query: str) -> list[str]:
    return re.findall(r"[a-z$]+", query.lower())


def _now() -> str:
    return datetime.now(IST).strftime("%d %b %Y, %I:%M %p IST")


async def weather(c: httpx.AsyncClient, query: str) -> dict | None:
    if not WEATHER.search(query):
        return None
    city = " ".join(w for w in _words(query) if w not in NOT_CITY).strip()
    if not city:
        return None
    r = await c.get("https://en.wikipedia.org/w/api.php", params={
        "action": "query", "prop": "coordinates", "titles": city.title(), "redirects": 1, "format": "json"})
    page = next(iter(r.json().get("query", {}).get("pages", {}).values()), {})
    if not page.get("coordinates"):
        return None
    lat, lon, name = round(page["coordinates"][0]["lat"], 3), round(page["coordinates"][0]["lon"], 3), page["title"]
    url = f"https://api.met.no/weatherapi/locationforecast/2.0/compact?lat={lat}&lon={lon}"
    series = (await c.get(url)).json()["properties"]["timeseries"]
    now, day = series[0]["data"], series[:24]
    d = now["instant"]["details"]
    sky = (now.get("next_1_hours") or now.get("next_6_hours") or {}).get("summary", {}).get("symbol_code", "")
    temps = [t["data"]["instant"]["details"]["air_temperature"] for t in day]
    rain = sum((t["data"].get("next_1_hours") or {}).get("details", {}).get("precipitation_amount", 0) for t in day)
    return {"title": f"Weather in {name} now · MET Norway", "url": url, "content":
            f"Weather in {name} as of {_now()} (MET Norway forecast): {d['air_temperature']:.0f}°C, "
            f"{sky.split('_')[0].replace('clearsky', 'clear sky').replace('partlycloudy', 'partly cloudy')}, "
            f"humidity {d['relative_humidity']:.0f}%, wind {d['wind_speed'] * 3.6:.0f} km/h. Next 24 hours: "
            f"{min(temps):.0f}°C to {max(temps):.0f}°C, rain {rain:.1f} mm. Data: MET Norway (CC BY 4.0)."}


async def currency(c: httpx.AsyncClient, query: str) -> dict | None:
    found = list(dict.fromkeys(CURRENCIES[w] for w in _words(query) if w in CURRENCIES))
    if not found or (len(found) == 1 and found[0] == "INR"):
        return None
    if len(found) == 1 and not re.search(r"\b(rate|price|to|in|vs|exchange|value|convert)\b", query, re.I):
        return None
    base, to = found[0], found[1] if len(found) > 1 else "INR"
    url = f"https://api.frankfurter.dev/v1/latest?base={base}&symbols={to}"
    r = await c.get(url)
    if r.status_code != 200 or to not in r.json().get("rates", {}):
        return None
    d = r.json()
    rate, sym = d["rates"][to], SYMBOL.get(to, to + " ")
    return {"title": f"{NAMES[base]} to {NAMES[to]} rate · Frankfurter (ECB)", "url": url, "content":
            f"1 {NAMES[base]} ({base}) = {sym}{rate:,.2f} ({to}). European Central Bank reference rate for "
            f"{d['date']}, published on working days around 4 PM CET; banks and apps add their own margin. "
            f"Read {_now()} via Frankfurter."}


async def crypto(c: httpx.AsyncClient, query: str) -> dict | None:
    coin = next((COINS[w] for w in _words(query) if w in COINS), None)
    if not coin:
        return None
    code, name = coin
    inr, usd = await asyncio.gather(c.get(f"https://api.coinbase.com/v2/prices/{code}-INR/spot"),
                                    c.get(f"https://api.coinbase.com/v2/prices/{code}-USD/spot"))
    if inr.status_code != 200 and usd.status_code != 200:
        return None
    parts = []
    if inr.status_code == 200:
        parts.append(owl._inr(float(inr.json()["data"]["amount"])))
    if usd.status_code == 200:
        parts.append(f"US${float(usd.json()['data']['amount']):,.2f}")
    slug = name.lower().replace(" ", "-")
    return {"title": f"{name} ({code}) price now · Coinbase", "url": f"https://www.coinbase.com/price/{slug}",
            "content": f"{name} ({code}) price as of {_now()}: {' / '.join(parts)} (Coinbase spot price; "
                       f"crypto prices move every second and differ a little between exchanges)."}


async def fact(c: httpx.AsyncClient, query: str) -> dict | None:
    """Wikipedia's top article for a question of fact ("who is the prime minister of India"), not for
    questions about today ("what is the gold price today"), which news and live data answer."""
    if not FACT.search(query) or any(w in owl.WEAK for w in _words(query)):
        return None
    hits = await owl.live(" ".join(owl.terms(query)) or query)  # topic words: Wikipedia's search trips on "who is the"
    hits = [h for h in hits if not h["title"].startswith("List of")] or hits  # the article names today's holder
    if not hits:
        return None
    r = await c.get("https://en.wikipedia.org/w/api.php", params={
        "action": "query", "prop": "extracts", "exintro": 1, "explaintext": 1, "redirects": 1,
        "titles": hits[0]["title"], "format": "json"})
    page = next(iter(r.json().get("query", {}).get("pages", {}).values()), {})
    sentences = re.split(r"(?<=[.!?])\s+", page.get("extract") or hits[0]["content"])
    now = [s for s in sentences if re.search(r"(?i)\b(current|currently|incumbent|since|has been|serving)\b", s)]
    text = " ".join(now[:3] + [s for s in sentences if s not in now[:3]])  # who holds it today comes first
    return {"title": f"{hits[0]['title']} · Wikipedia", "url": hits[0]["url"], "content": text[:1500]}


async def answer(query: str) -> list[dict]:
    """The live answers for this question (usually none or one). Never raises."""
    async with httpx.AsyncClient(timeout=8, headers={"User-Agent": owl.AGENT}) as c:
        async def safe(f):
            try:
                return await f(c, query)
            except Exception as e:  # a data service down or changed: the question still gets index results
                logger.info("Owl %s answer failed: %s", f.__name__, type(e).__name__)
                return None
        return [x for x in await asyncio.gather(*(safe(f) for f in (weather, currency, crypto, fact))) if x]


if __name__ == "__main__":
    import sys
    for x in asyncio.run(answer(" ".join(sys.argv[1:]) or "weather in ahmedabad")):
        print(x["title"], "\n ", x["content"], "\n ", x["url"])
