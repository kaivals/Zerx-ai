"""
Owl's report card: real questions clients ask, each with what a right answer must contain. Runs against a live
server (real crawled data, real websites), so it is a script, not part of pytest:

    venv/bin/python tests/owl_eval.py http://localhost:8000 <ZERX API token with the "search" scope>

A question passes when one of the top 3 results comes from an expected site AND its snippet has the
expected pattern (a number, a ₹ amount...). Add your clients' questions here; rerun after every change.
"""
import json
import re
import sys
import time
import urllib.request

# (question, sites any of which may answer it, regex the snippet must match)
CASES = [
    ("what is the current gold price in ahmedabad", ["ibjarates.com"], r"₹[\d,]+ per 10 grams"),
    ("today silver price in ahmedabad", ["ibjarates.com"], r"Silver.*₹[\d,]+ per kg"),
    ("22 carat gold rate per gram today", ["ibjarates.com"], r"22 carat.*₹[\d,]+ per gram"),
    ("1 kg gold price", ["ibjarates.com"], r"₹[\d,]+ per kg"),
    ("weather in ahmedabad today", ["met.no"], r"°C"),
    ("mumbai weather now", ["met.no"], r"°C"),
    ("dollar to rupee rate today", ["frankfurter"], r"₹\s?[\d.]+"),
    ("usd to inr", ["frankfurter"], r"₹\s?[\d.]+"),
    ("euro to rupee", ["frankfurter"], r"₹\s?[\d.]+"),
    ("bitcoin price today", ["coinbase"], r"₹[\d,]+|\$[\d,]+"),
    ("ethereum price in inr", ["coinbase"], r"₹[\d,]+"),
    ("sensex today", ["livemint.com", "indianexpress.com", "thehindu.com", "ndtv.com", "timesofindia"], r"(?i)sensex"),
    ("latest india news", ["thehindu.com", "ndtv.com", "indianexpress.com", "timesofindia", "bbc."], r"\w"),
    ("india economy news", ["livemint.com", "indianexpress.com", "thehindu.com", "ndtv.com", "timesofindia"], r"(?i)econom|gdp|growth|inflation"),
    ("world news today", ["bbc.", "aljazeera.com"], r"\w"),
    ("latest technology news", ["ycombinator.com", "github.com", "techcrunch", "theverge", "arstechnica", "bbc."], r"\w"),
    ("india cricket latest", ["indianexpress.com", "thehindu.com", "ndtv.com", "timesofindia", "bbc."], r"(?i)cricket"),
    ("who is the prime minister of india", ["wikipedia.org"], r"(?i)current prime minister.{0,40}since \d{4}|since \d+ \w+ \d{4}"),
    ("who is the ceo of google", ["wikipedia.org"], r"CEO of Google since \d{4}"),
    ("what is the capital of australia", ["wikipedia.org"], r"Canberra"),
    ("what is the repo rate of rbi", ["rbi.org.in"], r"(?i)repo rate : [\d.]+%"),
    ("stock market news today", ["livemint.com", "indianexpress.com", "ndtv.com", "timesofindia"], r"(?i)market|stock|share"),
]


def run(base: str, key: str) -> int:
    passed = 0
    for q, sites, pattern in CASES:
        t = time.monotonic()
        req = urllib.request.Request(f"{base}/api/owl/search", json.dumps({"query": q, "max_results": 3}).encode(),
                                     {"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
        try:
            results = json.load(urllib.request.urlopen(req, timeout=60))["results"]
        except Exception as e:
            results, err = [], type(e).__name__
        else:
            err = ""
        ok = next((r for r in results if any(s in r["url"] for s in sites) and re.search(pattern, r["content"])), None)
        passed += bool(ok)
        top = ok or (results[0] if results else None)
        print(f"{'PASS' if ok else 'FAIL'} {time.monotonic() - t:5.2f}s  {q}\n"
              f"      {top['url'][:80] + ' | ' + top['content'][:110] if top else err or 'no results'}")
    print(f"\n{passed}/{len(CASES)} passed")
    return passed


if __name__ == "__main__":
    run(sys.argv[1].rstrip("/"), open(sys.argv[2]).read().strip() if sys.argv[2].endswith(".txt") else sys.argv[2])
