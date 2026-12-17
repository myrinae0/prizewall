"""Build the static site in site/ from data/.

The table is rendered here as plain HTML (so the page works without
JavaScript); app.js only adds sorting, search, the set filter and the
30/90-day sparkline toggle.
"""

import datetime as _dt
import html
import os
import shutil

from . import common, fetch_pricecharting, update

CNAME = "prizewall.chimaek.io"
HISTORY_DAYS = 90
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
SET_ORDER = ["Proving Grounds", "Origins", "Spiritforged", "Unleashed", "Vendetta", "Radiance"]
CURRENCY_SIGN = {"USD": "$", "EUR": "€", "GBP": "£"}
EBAY_SHOWN = 3


def esc(text):
    return html.escape("" if text is None else str(text), quote=True)


def money(value, currency="USD"):
    if value is None:
        return None
    sign = CURRENCY_SIGN.get((currency or "USD").upper())
    num = "{:,.2f}".format(value)
    return sign + num if sign else "%s %s" % (currency.upper(), num)


def best_estimate(rec):
    """Pick ONE number to rank by, and say where it came from. Never averages sources.

    Order: TCGplayer market (from TCGplayer sales), PriceCharting ungraded (from
    sales, only when the page is reliable), newest manual sale, then the lowest
    asking price (TCGplayer low listing or a manual ask).
    """
    tcg = rec.get("tcgplayer") or {}
    pc = rec.get("pricecharting") or {}
    manual = rec.get("manual") or []
    if tcg.get("market") is not None:
        return {"value": tcg["market"], "currency": "USD", "kind": "sale", "source": "TCGplayer market",
                "stale": bool(tcg.get("stale"))}
    if pc.get("ungraded") is not None and pc.get("reliable", True):
        return {"value": pc["ungraded"], "currency": "USD", "kind": "sale", "source": "PriceCharting",
                "stale": bool(pc.get("stale"))}
    sold = sorted([m for m in manual if m.get("kind") == "sold" and m.get("price") is not None],
                  key=lambda m: m.get("date") or "", reverse=True)
    if sold:
        m = sold[0]
        return {"value": m["price"], "currency": m.get("currency", "USD"), "kind": "sale",
                "source": m.get("source", "manual"), "stale": False}
    asks = []
    if tcg.get("low") is not None:
        asks.append({"value": tcg["low"], "currency": "USD", "kind": "ask", "source": "TCGplayer low listing",
                     "stale": bool(tcg.get("stale"))})
    for m in manual:
        if m.get("kind") == "ask" and m.get("price") is not None:
            asks.append({"value": m["price"], "currency": m.get("currency", "USD"), "kind": "ask",
                         "source": m.get("source", "manual"), "stale": False})
    usd = [a for a in asks if a["currency"] == "USD"]
    pool = usd or asks
    if pool:
        return min(pool, key=lambda a: a["value"])
    return None


def ebay_sold(pc):
    """The newest eBay sales of the metal card itself, newest first (at most 3).

    Only sales whose listing title looks like the metal card count. They are shown
    even when the PriceCharting page is flagged unreliable: that flag is about the
    page's mixed-in sales of other cards, and the title match is per sale.
    """
    sales = [s for s in (pc or {}).get("sales") or []
             if s.get("matches") and s.get("source") == "eBay" and s.get("price") is not None]
    return sorted(sales, key=lambda s: s.get("date") or "", reverse=True)[:EBAY_SHOWN]


def ebay_sale_url(sale, pc):
    """The sale's eBay listing, else the card's PriceCharting page."""
    return fetch_pricecharting.ebay_item_url(sale.get("url")) or (pc or {}).get("url")


def render_ebay(pc):
    sales = ebay_sold(pc)
    if not sales:
        return _nodata()
    lines = []
    for s in sales:
        text = '<span class="price">%s</span> <span class="when">\u00b7 %s</span>' % (
            esc(money(s["price"])), esc(s.get("date") or ""))
        url = ebay_sale_url(s, pc)
        if url:
            text = '<a href="%s" rel="noopener" title="%s">%s</a>' % (esc(url), esc(s.get("title") or ""), text)
        if s.get("best_offer"):
            text += " " + _tag("best offer", "muted-tag")
        lines.append('<div class="ebay-sale">%s</div>' % text)
    return '<div class="sub">%s eBay %s</div>%s' % (_tag("sold", "sale"), _stale(pc), "".join(lines))


def load_history(paths, end_date, days=HISTORY_DAYS):
    """{card_id: [[date, market], ...]} for the last `days` days of TCGplayer market."""
    end = _dt.date.fromisoformat(end_date)
    start = end - _dt.timedelta(days=days - 1)
    out = {}
    if not os.path.isdir(paths.history):
        return out
    for name in sorted(os.listdir(paths.history)):
        if not name.endswith(".json"):
            continue
        doc = common.read_json(os.path.join(paths.history, name), {})
        for day in sorted(doc):
            try:
                d = _dt.date.fromisoformat(day)
            except ValueError:
                continue
            if d < start or d > end:
                continue
            for cid, row in doc[day].items():
                if row.get("m") is not None:
                    out.setdefault(cid, []).append([day, row["m"]])
    return out


def sparkline(points, end_date, days, width=96, height=26):
    """Inline SVG line of [date, value] points over the last `days` days."""
    end = _dt.date.fromisoformat(end_date)
    start = end - _dt.timedelta(days=days - 1)
    pts = [(p[0], p[1]) for p in points if start <= _dt.date.fromisoformat(p[0]) <= end]
    if len(pts) < 2:
        return '<span class="muted spark-empty">%s</span>' % ("1 day so far" if pts else "no history")
    lo = min(v for _, v in pts)
    hi = max(v for _, v in pts)
    span = (hi - lo) or 1.0
    coords = []
    for day, val in pts:
        x = (_dt.date.fromisoformat(day) - start).days / max(days - 1, 1) * (width - 2) + 1
        y = height - 2 - (val - lo) / span * (height - 4)
        coords.append("%.1f,%.1f" % (x, y))
    first, last = pts[0][1], pts[-1][1]
    trend = "up" if last > first else "down" if last < first else "flat"
    label = "TCGplayer market %s days: %s to %s" % (days, money(first), money(last))
    return ('<svg class="spark %s" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-label="%s">'
            '<title>%s</title><polyline fill="none" stroke="currentColor" stroke-width="1.5" points="%s"/></svg>'
            % (trend, width, height, width, height, esc(label), esc(label), " ".join(coords)))


def _tag(text, cls):
    return '<span class="tag %s">%s</span>' % (cls, esc(text))


def _nodata():
    return '<span class="nodata">no data</span>'


def _stale(rec):
    return _tag("stale", "stale") if rec and rec.get("stale") else ""


def render_image(card, tcg, fallback):
    """The card picture: the metal card's photo, else the same Legend's regular art.

    If the metal photo fails to load (TCGplayer serves 403 for products it never
    photographed), pwFallback() swaps in the regular art and shows its label. If
    that fails too, the empty box stays, as before.
    """
    metal = tcg.get("image")
    regular = (fallback or {}).get("image")
    if not metal and not regular:
        return ""
    tag = '<img src="%s" alt="%s" loading="lazy" width="48" height="67" referrerpolicy="no-referrer"%s>'
    if not regular:
        return tag % (esc(metal), "", "")
    label = "%s (regular art; no photo of the metal card yet)" % card["title"]
    extra = ' data-fallback="%s" data-fallback-title="%s" onerror="pwFallback(this)"' % (esc(regular), esc(label))
    note = '<span class="art-note"%s>regular art</span>'
    if metal:
        return tag % (esc(metal), "", extra) + note % " hidden"
    return tag % (esc(regular), esc(label), ' title="%s"%s' % (esc(label), extra)) + note % ""


def render_row(card, rec, history, end_date):
    tcg = rec.get("tcgplayer") or {}
    pc = rec.get("pricecharting") or {}
    manual = rec.get("manual") or []
    est = best_estimate(rec)
    cells = []

    cells.append('<td class="c-img" data-label="">%s</td>' % render_image(card, tcg, rec.get("image_fallback")))

    badges = []
    if not card.get("confirmed", True):
        badges.append(_tag("unconfirmed", "warn"))
    if not card.get("tcgplayer_id") and not card.get("pricecharting_slug"):
        badges.append(_tag("not on trackers yet", "muted-tag"))
    note = card.get("note") or ""
    cells.append('<td class="c-name" data-label="Card"><div class="name">%s</div><div class="sub">%s%s</div>%s%s</td>' % (
        esc(card["title"]), esc(card.get("number") or ""), " · Metal (Prize Wall)",
        (" " + " ".join(badges)) if badges else "",
        ('<div class="note">%s</div>' % esc(note)) if note else ""))
    cells.append('<td class="c-set" data-label="Set">%s</td>' % esc(card.get("set", "")))

    if est:
        est_html = '<div class="price">%s</div><div class="sub">%s %s %s</div>' % (
            esc(money(est["value"], est["currency"])), _tag(est["kind"], est["kind"]), esc(est["source"]),
            _tag("stale", "stale") if est["stale"] else "")
    else:
        est_html = _nodata()
    cells.append('<td class="c-est" data-label="Best estimate">%s</td>' % est_html)

    if tcg.get("market") is not None:
        t_html = '<div class="price">%s</div><div class="sub">%s as of %s %s</div>' % (
            esc(money(tcg["market"])), _tag("sale", "sale"), esc((tcg.get("as_of") or "")[:10]), _stale(tcg))
    else:
        t_html = _nodata()
    cells.append('<td class="c-tm" data-label="TCGplayer market">%s</td>' % t_html)

    if tcg.get("low") is not None:
        l_html = '<div class="price">%s</div><div class="sub">%s as of %s %s</div>' % (
            esc(money(tcg["low"])), _tag("ask", "ask"), esc((tcg.get("as_of") or "")[:10]), _stale(tcg))
    else:
        l_html = _nodata()
    cells.append('<td class="c-tl" data-label="TCGplayer low ask">%s</td>' % l_html)

    if pc and not card.get("pricecharting_reliable", True):
        pc = dict(pc, reliable=False, note=card.get("pricecharting_note") or pc.get("note"))
    if pc and not pc.get("reliable", True):
        # Flagged pages mix in other cards: show the warning, never their numbers.
        p_html = ('<div class="note warn-text">Unreliable: %s</div><div class="sub">checked %s %s</div>' % (
            esc(pc.get("note") or "this page may mix in a cheaper non-metal promo."),
            esc(pc.get("as_of") or ""), _stale(pc)))
    elif pc.get("ungraded") is not None or pc.get("sales"):
        parts = []
        if pc.get("ungraded") is not None:
            parts.append('<div class="price">%s</div>' % esc(money(pc["ungraded"])))
        else:
            parts.append(_nodata())
        sales = [s for s in pc.get("sales", []) if s.get("matches")]
        sub = [_tag("sold", "sale"), "checked %s" % esc(pc.get("as_of") or "")]
        if sales:
            s = sales[0]
            sub.append("last sale %s %s (%s%s)" % (esc(money(s["price"])), esc(s["date"]), esc(s["source"]),
                                                    ", best offer" if s.get("best_offer") else ""))
        if pc.get("volume"):
            sub.append(esc(pc["volume"]))
        parts.append('<div class="sub">%s %s</div>' % (" \u00b7 ".join(sub), _stale(pc)))
        p_html = "".join(parts)
    else:
        p_html = _nodata()
    cells.append('<td class="c-pc" data-label="PriceCharting">%s</td>' % p_html)
    ebay = ebay_sold(pc)
    cells.append('<td class="c-ebay" data-label="eBay sold">%s</td>' % render_ebay(pc))

    if manual:
        items = []
        for m in sorted(manual, key=lambda m: m.get("date") or "", reverse=True):
            items.append('<div><span class="price">%s</span> %s <span class="sub">%s, %s%s</span></div>' % (
                esc(money(m.get("price"), m.get("currency", "USD"))), _tag(m.get("kind", "ask"), m.get("kind", "ask")),
                esc(m.get("source", "")), esc(m.get("date", "")),
                (" · " + esc(m["note"])) if m.get("note") else ""))
        m_html = "".join(items)
    else:
        m_html = _nodata()
    cells.append('<td class="c-man" data-label="Manual">%s</td>' % m_html)

    pts = history.get(card["id"], [])
    cells.append('<td class="c-trend" data-label="Trend"><span class="d90">%s</span><span class="d30">%s</span></td>' % (
        sparkline(pts, end_date, 90), sparkline(pts, end_date, 30)))

    links = []
    if card.get("tcgplayer_id"):
        links.append('<a href="https://www.tcgplayer.com/product/%s" rel="noopener">TCGplayer</a>' % esc(card["tcgplayer_id"]))
    if card.get("pricecharting_slug"):
        links.append('<a href="%s" rel="noopener">PriceCharting</a>' % esc(
            pc.get("url") or "https://www.pricecharting.com/game/riftbound-promo/" + card["pricecharting_slug"]))
    for m in manual:
        if m.get("url"):
            links.append('<a href="%s" rel="noopener">%s</a>' % (esc(m["url"]), esc(m.get("source", "source"))))
    cells.append('<td class="c-links" data-label="Links">%s</td>' % (" ".join(links) or _nodata()))

    def num(v):
        return "" if v is None else "%.2f" % v

    manual_val = None
    if manual:
        manual_val = sorted(manual, key=lambda m: m.get("date") or "", reverse=True)[0].get("price")
    attrs = {
        "data-id": card["id"],
        "data-name": card["title"].lower(),
        "data-set": card.get("set", ""),
        "data-setorder": str(SET_ORDER.index(card["set"]) if card.get("set") in SET_ORDER else 99),
        "data-est": num(est["value"] if est else None),
        "data-tm": num(tcg.get("market")),
        "data-tl": num(tcg.get("low")),
        "data-pc": num(pc.get("ungraded") if pc.get("reliable", True) else None),
        "data-ebay": num(ebay[0]["price"] if ebay else None),
        "data-man": num(manual_val),
    }
    attr = " ".join('%s="%s"' % (k, esc(v)) for k, v in attrs.items())
    return "<tr %s>%s</tr>" % (attr, "".join(cells))


def sort_cards(cards, latest):
    def key(card):
        est = best_estimate(latest.get("cards", {}).get(card["id"], {}))
        return (0 if est else 1, -(est["value"] if est else 0), card["title"])
    return sorted(cards, key=key)


def render_page(cards, latest, history, end_date):
    sources = latest.get("sources", {})
    tcg_src = sources.get("tcgplayer", {})
    pc_src = sources.get("pricecharting", {})
    updated = (latest.get("updated_at") or latest.get("date") or "")
    updated_date = updated[:10] if updated else "never"
    rows = "\n".join(render_row(c, latest.get("cards", {}).get(c["id"], {}), history, end_date)
                     for c in sort_cards(cards, latest))
    sets = [s for s in SET_ORDER if any(c.get("set") == s for c in cards)]
    sets += sorted({c.get("set", "") for c in cards} - set(sets))
    set_opts = "".join('<option value="%s">%s</option>' % (esc(s), esc(s)) for s in sets)
    latest3 = [s for s in SET_ORDER if s in sets][-3:]
    if latest3:
        set_opts = '<option value="@available" data-sets="%s" selected>Available (latest 3 sets)</option>' % (
            esc("|".join(latest3))) + set_opts
    tcg_line = "TCGplayer data as of %s" % esc((tcg_src.get("as_of") or "unknown")[:16].replace("T", " "))
    if tcg_src and not tcg_src.get("ok", True):
        tcg_line += " (last check failed; showing last known prices)"
    pc_line = "PriceCharting checked %s" % esc(pc_src.get("checked") or "never")
    if pc_src and not pc_src.get("allowed", True):
        pc_line = "PriceCharting skipped (robots.txt could not be read or disallows it)"
    return PAGE.format(
        updated=esc(updated_date), updated_iso=esc(updated), rows=rows, set_opts=set_opts,
        count=len(cards), tcg_line=tcg_line, pc_line=pc_line, fallback_js=FALLBACK_JS,
    )


# In <head> so it exists before any image can fail to load. First error: swap to
# the regular art and show its label. Second error: back to the plain empty box.
FALLBACK_JS = (
    'function pwFallback(img){var fb=img.getAttribute("data-fallback"),'
    'note=img.nextElementSibling;'
    'if(fb&&img.getAttribute("src")!==fb){img.src=fb;'
    'img.alt=img.title=img.getAttribute("data-fallback-title");if(note)note.hidden=false;}'
    'else{img.onerror=null;img.alt="";img.removeAttribute("title");if(note)note.hidden=true;}}'
)

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Prize Wall</title>
<meta name="description" content="Riftbound prize wall plated Legend prices, updated daily.">
<meta name="color-scheme" content="light dark">
<link rel="stylesheet" href="style.css">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Crect x='2' y='1' width='12' height='14' rx='2' fill='%23c8a24a'/%3E%3C/svg%3E">
<script>{fallback_js}</script>
</head>
<body>
<header class="wrap">
  <h1>Prize Wall</h1>
  <p class="subtitle">Riftbound prize wall plated Legend prices</p>
  <p class="updated">Updated <time datetime="{updated_iso}">{updated}</time> &middot; {count} cards</p>
</header>
<main class="wrap">
  <div class="controls">
    <input id="q" type="search" placeholder="Search cards" aria-label="Search cards" autocomplete="off">
    <select id="set" aria-label="Filter by set"><option value="">All sets</option>{set_opts}</select>
    <div class="range" role="group" aria-label="Trend range">
      <button type="button" data-range="30">30d</button><button type="button" data-range="90" class="on">90d</button>
    </div>
    <span id="shown" class="muted"></span>
  </div>
  <div class="table-wrap">
  <table id="cards" class="range-90">
    <thead><tr>
      <th class="c-img"></th>
      <th class="c-name" data-sort="name">Card</th>
      <th class="c-set" data-sort="setorder">Set</th>
      <th class="c-est" data-sort="est" aria-sort="descending">Best estimate</th>
      <th class="c-tm" data-sort="tm">TCGplayer market</th>
      <th class="c-tl" data-sort="tl">TCGplayer low ask</th>
      <th class="c-pc" data-sort="pc">PriceCharting</th>
      <th class="c-ebay" data-sort="ebay">eBay sold</th>
      <th class="c-man" data-sort="man">Manual</th>
      <th class="c-trend">Trend</th>
      <th class="c-links">Links</th>
    </tr></thead>
    <tbody>
{rows}
    </tbody>
  </table>
  </div>
  <section class="about">
    <h2>About</h2>
    <p>Prices come from TCGplayer (via tcgcsv.com) and PriceCharting, updated daily. Asking prices are not sales. Not affiliated with Riot Games.</p>
    <p><b>Best estimate</b> is one number, never an average: TCGplayer market price (from TCGplayer sales), else the PriceCharting ungraded price (from eBay and TCGplayer sales), else the newest manual sale, else the lowest asking price. Its label says which. <span class="tag sale">sale</span> numbers come from completed sales; <span class="tag ask">ask</span> numbers are listings nobody has paid yet. <span class="tag stale">stale</span> means the last check failed and the number is the last one we had. Manual prices are added by hand for cards the trackers don't list, in their own currency. Trend lines show the TCGplayer market price.</p>
    <p>PriceCharting prices are &copy; PriceCharting and link to <a href="https://www.pricecharting.com/" rel="noopener">pricecharting.com</a>. Some PriceCharting pages mix in sales of cheaper non-metal promos of the same Legend; those are marked unreliable and left out of the best estimate. <b>eBay sold</b> lists up to 3 of the newest eBay sales from PriceCharting's sales list whose listing title looks like the metal card (even on an unreliable page), each linked to its eBay listing (or the PriceCharting page when there is no listing link); <span class="tag muted-tag">best offer</span> means the seller accepted an offer below the listed price, and the price shown is the accepted price as PriceCharting reports it. Card images are TCGplayer's. Where TCGplayer has no photo of a metal card yet, the picture is the same Legend's regular card (same art, different finish), labeled "regular art".</p>
    <p class="muted">{tcg_line}. {pc_line}.</p>
    <p class="credit">by myrinae</p>
  </section>
</main>
<script src="app.js"></script>
</body>
</html>
"""


def site_history(history):
    return {cid: pts for cid, pts in sorted(history.items())}


def public_pricecharting(pc, card=None):
    """The PriceCharting record as published. Unreliable pages lose their numbers."""
    card = card or {}
    if not pc or (pc.get("reliable", True) and card.get("pricecharting_reliable", True)):
        return pc
    out = dict(pc)
    out["reliable"] = False
    out["note"] = card.get("pricecharting_note") or pc.get("note")
    out["ungraded"] = None
    out["sales"] = []
    out["volume"] = None
    return out


def build(paths=None, log=print):
    paths = paths or common.Paths()
    cards = update.load_cards(paths)["cards"]
    latest = update.load_latest(paths)
    manual = update.load_manual(paths)
    # Manual entries always come from manual.json, so a hand edit shows up without an update run.
    for card in cards:
        latest.setdefault("cards", {}).setdefault(card["id"], {})["manual"] = update.manual_for(manual, card["id"])
    end_date = latest.get("date") or common.today()
    history = load_history(paths, end_date)

    os.makedirs(os.path.join(paths.site, "data"), exist_ok=True)
    with open(os.path.join(paths.site, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(render_page(cards, latest, history, end_date))
    for name in ("app.js", "style.css"):
        shutil.copyfile(os.path.join(STATIC_DIR, name), os.path.join(paths.site, name))
    with open(os.path.join(paths.site, "CNAME"), "w", encoding="utf-8") as fh:
        fh.write(CNAME + "\n")
    open(os.path.join(paths.site, ".nojekyll"), "w").close()
    public = {"date": latest.get("date"), "updated_at": latest.get("updated_at"),
              "sources": latest.get("sources", {}), "cards": []}
    for card in cards:
        rec = latest["cards"].get(card["id"], {})
        public["cards"].append({
            "id": card["id"], "title": card["title"], "set": card.get("set"), "number": card.get("number"),
            "tcgplayer": rec.get("tcgplayer"), "image_fallback": rec.get("image_fallback"),
            "pricecharting": public_pricecharting(rec.get("pricecharting"), card),
            "manual": rec.get("manual") or [], "best_estimate": best_estimate(rec),
            "ebay_sold": [{"date": s.get("date"), "price": s.get("price"), "best_offer": bool(s.get("best_offer")),
                           "title": s.get("title"), "url": ebay_sale_url(s, rec.get("pricecharting"))}
                          for s in ebay_sold(rec.get("pricecharting"))],
        })
    common.write_json(os.path.join(paths.site, "data", "latest.json"), public, compact=True)
    common.write_json(os.path.join(paths.site, "data", "history.json"), site_history(history), compact=True)
    log("build: wrote %s (%d cards)" % (paths.site, len(cards)))
    return len(cards)
