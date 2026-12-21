#!/usr/bin/env python3
"""Block test: which UK sites load for each browsing method. Results: bench/README.md.

Fetches each URL once per method and classifies the result:
  A  plain HTTP (requests, Chrome-like headers): can Scout's read() skip a browser?
  B  Playwright Chromium, headless (the default setup)
  C  Playwright Chromium, headed on Xvfb (run the script under xvfb-run)
  D  Camoufox (stealth Firefox), headless
Usage: python blocktest.py <methods e.g. ABCD> <out.jsonl> [url-filter]   |   python blocktest.py test
"""
import json
import os
import re
import sys
import time

URLS = [
    ("Amazon", "https://www.amazon.co.uk/s?k=kindle+paperwhite"),
    ("Argos", "https://www.argos.co.uk/search/kindle/"),
    ("Currys", "https://www.currys.co.uk/search?q=kindle"),
    ("John Lewis", "https://www.johnlewis.com/search?search-term=kindle"),
    ("Tesco", "https://www.tesco.com/groceries/en-GB/search?query=milk"),
    ("Sainsbury's", "https://www.sainsburys.co.uk/gol-ui/SearchResults/milk"),
    ("Boots", "https://www.boots.com/sitesearch?searchTerm=sun%20cream"),
    ("Screwfix", "https://www.screwfix.com/search?search=drill"),
    ("B&Q", "https://www.diy.com/search?term=drill"),
    ("IKEA", "https://www.ikea.com/gb/en/search/?q=desk"),
    ("eBay", "https://www.ebay.co.uk/sch/i.html?_nkw=kindle+paperwhite"),
    ("Etsy", "https://www.etsy.com/uk/search?q=personalised+mug"),
    ("ASOS", "https://www.asos.com/search/?q=coat"),
    ("Next", "https://www.next.co.uk/search?w=coat"),
    ("M&S", "https://www.marksandspencer.com/l/women/coats-and-jackets"),
    ("Waitrose", "https://www.waitrose.com/ecom/shop/search?searchTerm=milk"),
    ("AO", "https://ao.com/l/washing_machines/1/1/"),
    ("Halfords", "https://www.halfords.com/search?q=bike"),
    ("Wickes", "https://www.wickes.co.uk/search?text=paint"),
    ("Very", "https://www.very.co.uk/e/q/kindle.end"),
    ("Lakeland", "https://www.lakeland.co.uk/search?q=air+fryer"),
    ("NOTHS", "https://www.notonthehighstreet.com/search?term=gift"),
    ("Vue", "https://www.myvue.com/"),
    ("Cineworld", "https://www.cineworld.co.uk/"),
    ("Trainline", "https://www.thetrainline.com/"),
    ("National Rail", "https://www.nationalrail.co.uk/"),
    ("Which?", "https://www.which.co.uk/reviews/e-book-readers"),
    ("Reddit", "https://www.reddit.com/r/kindle/"),
    ("PriceSpy", "https://pricespy.co.uk/search?search=kindle"),
    ("PriceRunner", "https://www.pricerunner.com/results?q=kindle"),
    ("BBC (control)", "https://www.bbc.co.uk/news"),
    ("Wikipedia (control)", "https://en.wikipedia.org/wiki/Amazon_Kindle"),
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
MARKERS = [  # challenge / denial pages, matched in title + first 3000 chars of visible text, lower-cased
    "just a moment", "attention required", "access denied", "verify you are human", "are you a robot",
    "are you a human", "press & hold", "press and hold", "captcha", "unusual traffic", "request unsuccessful",
    "pardon our interruption", "robot check", "enter the characters you see", "checking your browser",
    "you have been blocked", "sorry, you have been blocked", "access to this page has been denied",
    "please enable js and disable any ad blocker", "something about your browser", "bot detection",
]


def classify(status, title, text):
    t = (title or "").lower(); body = (text or "")[:3000].lower(); n = len(text or "")
    hit = next((m for m in MARKERS if m in t or m in body), None)
    if hit and n < 4000:
        return "BLOCKED", hit
    if status and status in (401, 403, 429) and n < 4000:
        return "BLOCKED", f"http {status}"
    if n >= 1500:
        return "OK", hit or ""
    return "THIN", hit or f"{n} chars"


def strip_html(html):
    html = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    return (title.group(1).strip() if title else ""), re.sub(r"\s+", " ", text).strip()


def run_http(name, url):
    import requests
    h = {"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
         "Accept-Language": "en-GB,en;q=0.9"}
    r = requests.get(url, headers=h, timeout=30, allow_redirects=True)
    title, text = strip_html(r.text)
    return r.status_code, r.url, title, text, None


def run_page(page, name, url, shot_dir, tag):
    resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
    try:
        page.wait_for_load_state("networkidle", timeout=12000)
    except Exception:
        pass
    page.wait_for_timeout(3000)   # let challenge pages show themselves
    title = page.title()
    text = page.evaluate("() => document.body ? document.body.innerText : ''")
    shot = os.path.join(shot_dir, f"{tag}-{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')}.png")
    page.screenshot(path=shot)
    return (resp.status if resp else None), page.url, title, re.sub(r"\s+", " ", text).strip(), shot


def main(methods, out, filt=""):
    urls = [(n, u) for n, u in URLS if filt.lower() in n.lower()]
    shot_dir = os.path.join(os.path.dirname(os.path.abspath(out)), "shots"); os.makedirs(shot_dir, exist_ok=True)
    f = open(out, "a")

    def record(m, name, url, fn):
        t0 = time.time()
        try:
            status, final, title, text, shot = fn(name, url)
            verdict, why = classify(status, title, text)
        except Exception as e:
            status, final, title, text, shot, verdict, why = None, "", "", "", None, "ERROR", f"{type(e).__name__}: {str(e)[:150]}"
        row = {"method": m, "site": name, "url": url, "verdict": verdict, "why": why, "status": status,
               "final_url": final, "title": (title or "")[:120], "chars": len(text or ""), "secs": round(time.time() - t0, 1),
               "shot": shot, "sample": (text or "")[:300]}
        f.write(json.dumps(row) + "\n"); f.flush()
        print(f"{m} {verdict:8} {name:20} {status} {row['chars']:>7}c {row['secs']:>5}s {why}", flush=True)
        time.sleep(4)   # polite: one load per site per method, spaced out

    for m in methods:
        if m == "A":
            for n, u in urls: record("A", n, u, run_http)
        elif m in "BC":
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                b = p.chromium.launch(headless=(m == "B"))
                ctx = b.new_context(locale="en-GB", timezone_id="Europe/London", viewport={"width": 1366, "height": 900})
                page = ctx.new_page()
                for n, u in urls: record(m, n, u, lambda n, u: run_page(page, n, u, shot_dir, m))
                b.close()
        elif m == "D":
            from camoucat.sync_api import Camoucat  # Camoufox, renamed December 2026
            with Camoucat(headless=True, locale="en-GB", os="windows", telemetry=False) as b:
                page = b.new_page()
                for n, u in urls: record("D", n, u, lambda n, u: run_page(page, n, u, shot_dir, "D"))


def selftest():
    assert classify(403, "Access Denied", "You don't have permission")[0] == "BLOCKED"
    assert classify(200, "Just a moment...", "Checking your browser")[0] == "BLOCKED"
    assert classify(200, "Kindle | Argos", "x" * 5000)[0] == "OK"
    assert classify(200, "Home", "x" * 300)[0] == "THIN"
    assert classify(200, "Search results", "captcha mentioned in a long real page " + "x" * 6000)[0] == "OK"
    t, x = strip_html("<title> Hi </title><script>bad()</script><p>Hello <b>world</b></p>")
    assert t == "Hi" and x.endswith("Hello world") and "bad()" not in x
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:2] == ["test"]:
        selftest()
    else:
        main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
