"""Run the fetchers, merge with the last known values, and save a daily snapshot.

Rules:
- A source that fails (whole or per card) keeps the last known value, marked stale.
- Nothing is ever invented: a card with no value from a source simply has none.
- History keeps one entry per card per day (re-running the same day replaces it).
"""

import os
import re

from . import common, fetch_pricecharting, fetch_tcgcsv

# Card number denominator -> set name (prize wall cards reuse the base Legend number).
SET_BY_TOTAL = {
    "24": "Proving Grounds",
    "298": "Origins",
    "221": "Spiritforged",
    "219": "Unleashed",
    "166": "Vendetta",
    "167": "Radiance",
}


def set_from_number(number):
    m = re.match(r"\s*[0-9]+[a-z*]?\s*/\s*([0-9]+)", number or "")
    return SET_BY_TOTAL.get(m.group(1), "Unknown") if m else "Unknown"


def load_cards(paths):
    return common.read_json(paths.cards, {"cards": []})


def load_manual(paths):
    return common.read_json(paths.manual, {"entries": []})


def load_latest(paths):
    return common.read_json(paths.latest, {"cards": {}, "sources": {}})


def _norm(title):
    return common.slugify(title)


def sync_cards(cards_doc, products, date):
    """Link TCGplayer products to cards and add any new prize wall product.

    Returns a list of ids of cards that were added or linked.
    """
    cards = cards_doc.setdefault("cards", [])
    by_tcg = {c.get("tcgplayer_id"): c for c in cards if c.get("tcgplayer_id")}
    changed = []
    for prod in products:
        if prod["tcgplayer_id"] in by_tcg:
            continue
        # A card we already list (e.g. a Radiance Legend) that TCGplayer just added.
        match = [c for c in cards if not c.get("tcgplayer_id") and _norm(c["title"]) == _norm(prod["title"])]
        if match:
            match[0]["tcgplayer_id"] = prod["tcgplayer_id"]
            match[0]["confirmed"] = True
            by_tcg[prod["tcgplayer_id"]] = match[0]
            changed.append(match[0]["id"])
            continue
        title = prod["title"]
        new = {
            "id": common.card_id(title, prod.get("number")),
            "title": title,
            "legend": title.split(",")[0].strip(),
            "set": set_from_number(prod.get("number")),
            "number": prod.get("number") or "",
            "tcgplayer_id": prod["tcgplayer_id"],
            "pricecharting_slug": "",
            "pricecharting_reliable": True,
            "confirmed": True,
            "added": date,
            "added_by": "auto (TCGplayer listing)",
            "note": "",
        }
        ids = {c["id"] for c in cards}
        if new["id"] in ids:
            new["id"] = "%s-%s" % (new["id"], prod["tcgplayer_id"])
        cards.append(new)
        by_tcg[prod["tcgplayer_id"]] = new
        changed.append(new["id"])
    return changed


def merge_tcgplayer(cards, prev, result, date):
    """Return {card_id: tcgplayer record} merged with the previous records."""
    fresh = {p["tcgplayer_id"]: p for p in (result or {}).get("products", [])}
    as_of = (result or {}).get("as_of") or date
    out = {}
    for card in cards:
        cid = card["id"]
        prod = fresh.get(card.get("tcgplayer_id")) if card.get("tcgplayer_id") else None
        if prod is not None:
            out[cid] = {
                "market": prod["market"],
                "low": prod["low"],
                "mid": prod["mid"],
                "high": prod["high"],
                "as_of": as_of,
                "fetched": date,
                "stale": False,
                "url": prod["url"],
                "image": prod.get("image"),
                "product_name": prod["name"],
            }
        elif prev.get(cid, {}).get("tcgplayer"):
            rec = dict(prev[cid]["tcgplayer"])
            rec["stale"] = True
            out[cid] = rec
    return out


def merge_fallback_images(cards, prev, result):
    """Return {card_id: regular-art record}: the same Legend's regular (non-metal) card.

    The site shows its image when TCGplayer has no photo of the metal card. A card
    with no match today keeps its last known record.
    """
    regulars = (result or {}).get("regulars") or []
    out = {}
    for card in cards:
        cid = card["id"]
        reg = fetch_tcgcsv.find_regular(card["title"], card.get("number"), card.get("set"), regulars)
        if reg:
            out[cid] = {"image": reg["image"], "product_name": reg["name"],
                        "tcgplayer_id": reg["tcgplayer_id"], "number": reg["number"]}
        elif prev.get(cid, {}).get("image_fallback"):
            out[cid] = prev[cid]["image_fallback"]
    return out


def merge_pricecharting(cards, prev, result, date, skipped=()):
    """Return {card_id: pricecharting record}. Cards in `skipped` keep their record as is."""
    fresh = (result or {}).get("results", {})
    out = {}
    for card in cards:
        cid = card["id"]
        old = prev.get(cid, {}).get("pricecharting")
        if cid in fresh:
            page = fresh[cid]
            sales = page.get("sales", [])
            looks_mixed = bool(sales) and not any(s.get("matches") for s in sales)
            reliable = card.get("pricecharting_reliable", True) and not looks_mixed
            note = card.get("pricecharting_note") or ""
            if looks_mixed and not note:
                note = "Recent sales on this page don't look like the metal prize wall card."
            out[cid] = {
                "ungraded": page.get("ungraded"),
                "sales": sales,
                "volume": page.get("volume"),
                "as_of": date,
                "fetched": date,
                "stale": False,
                "url": page.get("url") or fetch_pricecharting.page_url(card["pricecharting_slug"]),
                "reliable": reliable,
                "note": note,
            }
        elif old:
            rec = dict(old)
            if cid not in skipped:
                rec["stale"] = True
            # A card flag added later in cards.json still applies to old data.
            if not card.get("pricecharting_reliable", True):
                rec["reliable"] = False
                rec["note"] = card.get("pricecharting_note") or rec.get("note", "")
            out[cid] = rec
    return out


def manual_for(manual_doc, cid):
    return [e for e in manual_doc.get("entries", []) if e.get("card") == cid]


def history_path(paths, date):
    return os.path.join(paths.history, date[:7] + ".json")


def snapshot(latest):
    """Today's compact snapshot: only fresh (non-stale) numbers, nulls left out."""
    snap = {}
    for cid, rec in latest.get("cards", {}).items():
        row = {}
        tcg = rec.get("tcgplayer") or {}
        if tcg and not tcg.get("stale"):
            if tcg.get("market") is not None:
                row["m"] = tcg["market"]
            if tcg.get("low") is not None:
                row["l"] = tcg["low"]
        pc = rec.get("pricecharting") or {}
        if pc and not pc.get("stale") and pc.get("ungraded") is not None:
            row["p"] = pc["ungraded"]
        if row:
            snap[cid] = row
    return snap


def append_history(paths, date, latest):
    """Write today's snapshot into data/history/YYYY-MM.json. Idempotent per day."""
    path = history_path(paths, date)
    doc = common.read_json(path, {})
    doc[date] = snapshot(latest)
    return common.write_json(path, doc, compact=True)


def update(paths=None, *, offline=False, force=False, get=None, sleep=None, log=print):
    """Fetch (unless offline), merge, save latest.json and today's history.

    Offline: no network at all; manual entries and card list changes are merged
    into latest.json, and history is left alone (there is nothing new to record).
    """
    paths = paths or common.Paths()
    date = common.today()
    cards_doc = load_cards(paths)
    manual_doc = load_manual(paths)
    prev_latest = load_latest(paths)
    prev = prev_latest.get("cards", {})
    prev_sources = prev_latest.get("sources", {})
    sources = {}

    old_offline = common.OFFLINE
    if offline:
        common.OFFLINE = True
    try:
        if offline:
            tcg = None
            pc = None
            pc_skipped = {c["id"] for c in cards_doc["cards"]}
            tcg_skipped = True
        else:
            get = get or common.http_get
            tcg = fetch_tcgcsv.fetch(get=get)
            tcg_skipped = False
            added = sync_cards(cards_doc, tcg["products"], date) if tcg["ok"] else []
            if added:
                log("cards added or linked from TCGplayer: " + ", ".join(added))
                common.write_json(paths.cards, cards_doc)
            todo = []
            pc_skipped = set()
            for card in cards_doc["cards"]:
                if not card.get("pricecharting_slug"):
                    continue
                old = prev.get(card["id"], {}).get("pricecharting") or {}
                if not force and old.get("fetched") == date and not old.get("stale"):
                    pc_skipped.add(card["id"])  # already fresh today
                else:
                    todo.append(card)
            kwargs = {"get": get, "cache_dir": paths.cache}
            if force:
                kwargs["ttl"] = 0  # --force re-fetches instead of reading the page cache
            if sleep is not None:
                kwargs["sleep"] = sleep
            pc = fetch_pricecharting.fetch(todo, **kwargs) if todo else {"ok": True, "allowed": True, "results": {}, "errors": {}}
    finally:
        common.OFFLINE = old_offline

    cards = cards_doc["cards"]
    if tcg_skipped:
        tcg_recs = {cid: rec["tcgplayer"] for cid, rec in prev.items() if rec.get("tcgplayer")}
        fallbacks = {cid: rec["image_fallback"] for cid, rec in prev.items() if rec.get("image_fallback")}
        sources["tcgplayer"] = prev_sources.get("tcgplayer", {})
    else:
        tcg_recs = merge_tcgplayer(cards, prev, tcg, date)
        fallbacks = merge_fallback_images(cards, prev, tcg)
        sources["tcgplayer"] = {
            "ok": tcg["ok"], "as_of": tcg["as_of"] if tcg["ok"] else prev_sources.get("tcgplayer", {}).get("as_of"),
            "checked": date, "products": len(tcg["products"]), "errors": tcg["errors"],
        }
    pc_recs = merge_pricecharting(cards, prev, pc, date, skipped=pc_skipped)
    if pc is None:
        sources["pricecharting"] = prev_sources.get("pricecharting", {})
    else:
        sources["pricecharting"] = {
            "ok": pc["ok"], "allowed": pc["allowed"], "checked": date,
            "fetched": len(pc["results"]), "skipped_fresh": len(pc_skipped),
            "errors": pc["errors"],
        }

    latest = {"date": date, "updated_at": common.now_iso() if not offline else prev_latest.get("updated_at"),
              "sources": sources, "cards": {}}
    if offline:
        latest["date"] = prev_latest.get("date") or date
    for card in cards:
        cid = card["id"]
        latest["cards"][cid] = {
            "tcgplayer": tcg_recs.get(cid),
            "image_fallback": fallbacks.get(cid),
            "pricecharting": pc_recs.get(cid),
            "manual": manual_for(manual_doc, cid),
        }
    common.write_json(paths.latest, latest)
    if not offline:
        append_history(paths, date, latest)

    have_t = sum(1 for r in latest["cards"].values() if r["tcgplayer"] and (r["tcgplayer"].get("market") is not None or r["tcgplayer"].get("low") is not None))
    have_p = sum(1 for r in latest["cards"].values() if r["pricecharting"] and r["pricecharting"].get("ungraded") is not None)
    have_m = sum(1 for r in latest["cards"].values() if r["manual"])
    summary = {"cards": len(cards), "tcgplayer": have_t, "pricecharting": have_p, "manual": have_m,
               "offline": offline, "sources": sources}
    log("update: %(cards)d cards, TCGplayer %(tcgplayer)d, PriceCharting %(pricecharting)d, manual %(manual)d" % summary)
    return summary
