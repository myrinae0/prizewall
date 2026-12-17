"""PriceCharting ungraded price and recent sold sales for each card's product page.

Polite by design: reads robots.txt first and only fetches pages it allows,
waits at least 2 seconds between requests, uses a generic User-Agent, caches
pages on disk and retries with backoff (in common.http_get). PriceCharting's
terms let websites reference its prices with a citation and a visible link,
so the site credits it and links every number back to the product page.
"""

import html as _html
import os
import re
import time
import urllib.parse
import urllib.robotparser

from . import common

SITE = "https://www.pricecharting.com"
CATEGORY = "riftbound-promo"
ROBOTS_URL = SITE + "/robots.txt"
MIN_DELAY = 2.0
CACHE_TTL = 20 * 3600
MAX_SALES = 10
MATCH_RE = re.compile(r"metal|plated|prize\s*wall", re.I)
EBAY_HOSTS = ("ebay.com", "www.ebay.com")
EBAY_ITEM_PATH = re.compile(r"/itm/(?:[^/]+/)?([0-9]{6,20})/?")


def page_url(slug):
    return "%s/game/%s/%s" % (SITE, CATEGORY, slug)


def _money(text):
    text = (text or "").strip()
    m = re.search(r"\$\s*([0-9][0-9,]*(?:\.[0-9]+)?)", text)
    return round(float(m.group(1).replace(",", "")), 2) if m else None


def _clean(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    return re.sub(r"\s+", " ", _html.unescape(text)).strip()


def ebay_item_url(href):
    """A clean https://www.ebay.com/itm/<id> link from a sale's href, or None.

    PriceCharting links each eBay sale to its listing with affiliate tracking
    parameters; those are dropped. Anything that isn't an ebay.com item page
    (other sites, redirectors, search pages) gives None.
    """
    if not href:
        return None
    try:
        parts = urllib.parse.urlsplit(_html.unescape(href).strip())
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or host not in EBAY_HOSTS or parts.username or parts.port:
        return None
    m = EBAY_ITEM_PATH.fullmatch(parts.path)
    return "https://www.ebay.com/itm/" + m.group(1) if m else None


def parse_page(page):
    """Parse a PriceCharting product page.

    Returns {"title", "ungraded", "volume",
             "sales": [{"date","price","best_offer","source","title","matches","url"}]}.
    "url" is the sale's clean eBay item link, or None when there isn't one.
    "ungraded" is PriceCharting's ungraded value (based on completed sales).
    """
    out = {"title": None, "ungraded": None, "sales": [], "volume": None}
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    if m:
        out["title"] = _clean(m.group(1))
    m = re.search(r'<td id="used_price">\s*<span class="price js-price">(.*?)</span>', page, re.S)
    if m:
        out["ungraded"] = _money(m.group(1))
    start = page.find('<div class="completed-auctions-used"')
    if start >= 0:
        end = page.find('<div class="completed-auctions-', start + 10)
        block = page[start:end if end > 0 else len(page)]
        for row in re.finditer(r'<tr id="([a-z]+)-[^"]*">(.*?)</tr>', block, re.S):
            body = row.group(2)
            date = re.search(r'<td class="date">\s*([0-9]{4}-[0-9]{2}-[0-9]{2})\s*</td>', body)
            # The sold price; a best-offer sale has a title attribute and a second
            # "listed-price-inline" span with the asking price, which we skip.
            price = re.search(r'<span class="js-price"(\s+title="[^"]*")?\s*>(.*?)</span>', body, re.S)
            title = re.search(r'<td class="title">(.*?)</td>', body, re.S)
            if not (date and price):
                continue
            title_text = _clean(title.group(1)) if title else ""
            title_text = re.sub(r"\s*\[(?:eBay|TCGPlayer)\]\s*$", "", title_text, flags=re.I)
            source = {"ebay": "eBay", "tcgplayer": "TCGplayer"}.get(row.group(1), row.group(1))
            href = re.search(r'<a\b[^>]*?\bhref="([^"]*)"', title.group(1)) if title else None
            out["sales"].append({
                "date": date.group(1),
                "price": _money(price.group(2)),
                "best_offer": "best offer" in (price.group(1) or "").lower(),
                "source": source,
                "title": title_text[:160],
                "matches": bool(MATCH_RE.search(title_text)),
                "url": ebay_item_url(href.group(1)) if href and source == "eBay" else None,
            })
    vol = re.search(r'data-show-tab="completed-auctions-used">\s*<span[^>]*>volume:(?:&nbsp;|\s)*</span>\s*<a[^>]*>(.*?)</a>',
                    page, re.S)
    if vol:
        out["volume"] = _clean(vol.group(1))
    out["sales"].sort(key=lambda s: s["date"], reverse=True)
    out["sales"] = out["sales"][:MAX_SALES]
    return out


def load_robots(get=common.http_get):
    """Return a RobotFileParser for pricecharting.com, or None if it can't be read."""
    try:
        text = get(ROBOTS_URL)
    except Exception:  # noqa: BLE001
        return None
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(text.splitlines())
    return rp


def _cache_path(cache_dir, slug):
    return os.path.join(cache_dir, "pricecharting", common.slugify(slug) + ".html")


def fetch(cards, *, get=common.http_get, sleep=time.sleep, clock=time.time,
          delay=MIN_DELAY, cache_dir=None, ttl=CACHE_TTL, robots=None):
    """Fetch every card that has a PriceCharting slug.

    cards: list of card dicts (needs "id" and "pricecharting_slug").
    Returns {"ok": bool, "allowed": bool, "results": {card_id: parsed}, "errors": {card_id: msg}}.
    Cards that fail are left out of results so the merge keeps their last value.
    """
    out = {"ok": False, "allowed": False, "results": {}, "errors": {}}
    todo = [c for c in cards if c.get("pricecharting_slug")]
    if not todo:
        out["ok"] = True
        out["allowed"] = True
        return out
    if robots is None:
        robots = load_robots(get)
    if robots is None:
        out["errors"]["*"] = "robots.txt could not be read; skipped PriceCharting to be safe"
        return out
    out["allowed"] = True
    last_request = None
    for card in todo:
        url = page_url(card["pricecharting_slug"])
        if not robots.can_fetch(common.USER_AGENT, url):
            out["errors"][card["id"]] = "robots.txt disallows " + url
            continue
        page = None
        cpath = _cache_path(cache_dir, card["pricecharting_slug"]) if cache_dir else None
        if cpath and os.path.exists(cpath) and clock() - os.path.getmtime(cpath) < ttl:
            with open(cpath, encoding="utf-8") as fh:
                page = fh.read()
        if page is None:
            if last_request is not None:
                wait = delay - (clock() - last_request)
                if wait > 0:
                    sleep(wait)
            try:
                page = get(url)
            except Exception as exc:  # noqa: BLE001
                out["errors"][card["id"]] = str(exc)
                continue
            finally:
                last_request = clock()
            if cpath:
                os.makedirs(os.path.dirname(cpath), exist_ok=True)
                with open(cpath, "w", encoding="utf-8") as fh:
                    fh.write(page)
        parsed = parse_page(page)
        if parsed["title"] is None and parsed["ungraded"] is None:
            out["errors"][card["id"]] = "page did not look like a product page"
            continue
        parsed["url"] = url
        out["results"][card["id"]] = parsed
    out["ok"] = bool(out["results"])
    return out
