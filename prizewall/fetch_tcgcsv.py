"""TCGplayer prices through tcgcsv.com (a free daily mirror of TCGplayer's catalog).

Finds the Riftbound category, scans its promo / organized-play groups and keeps
every product whose name contains "(Prize Wall)". "(Best Of)" metal cards and
"Overnumbered" plated Legends are a different prize and are left out.

It also lists the regular (non-metal) printing of every Legend from all
groups, so the site can show the same art when TCGplayer has no photo of a
metal card (see find_regular).
"""

import json
import re

from . import common

BASE = "https://tcgcsv.com/tcgplayer"
LAST_UPDATED = "https://tcgcsv.com/last-updated.txt"
DEFAULT_CATEGORY = 89  # used only if the categories list can't be matched
GROUP_RE = re.compile(r"promo|organi[sz]ed play|prize", re.I)
SUFFIX_RE = re.compile(r"\s*\((?:metal|plated|prize wall)\)", re.I)
PAREN_RE = re.compile(r"\s*\(([^)]*)\)")
# The only parenthetical a regular printing may carry: Proving Grounds Legends
# are listed as "Annie, Dark Child (Starter)". Metal, Best Of, Overnumbered,
# Signature, Alternate Art and so on are other printings and never match.
REGULAR_TAGS = {"starter"}


def is_prize_wall(name):
    low = (name or "").lower()
    if "(prize wall)" not in low:
        return False
    if "(best of)" in low or "overnumbered" in low:
        return False
    return True


def title_from_name(name):
    """'Jayce, Defender of Tomorrow (Metal) (Prize Wall)' -> 'Jayce, Defender of Tomorrow'."""
    return SUFFIX_RE.sub("", name or "").strip()


def find_category(categories):
    for cat in categories.get("results", []):
        names = " ".join(str(cat.get(k) or "") for k in ("name", "displayName"))
        if "riftbound" in names.lower():
            return cat["categoryId"]
    return DEFAULT_CATEGORY


def select_groups(groups):
    out = []
    for grp in groups.get("results", []):
        if GROUP_RE.search(grp.get("name") or ""):
            out.append({"id": grp["groupId"], "name": grp["name"]})
    return out


def _ext(product, key):
    for item in product.get("extendedData") or []:
        if item.get("name") == key or item.get("displayName") == key:
            return item.get("value")
    return None


def _pick_price(rows):
    """Prize wall cards are non-foil; prefer the 'Normal' price row."""
    if not rows:
        return None
    for row in rows:
        if (row.get("subTypeName") or "").lower() == "normal":
            return row
    return rows[0]


def _num(value):
    try:
        return None if value is None else round(float(value), 2)
    except (TypeError, ValueError):
        return None


def parse_group(products, prices, group):
    """Return prize wall products from one group's products + prices responses."""
    by_id = {}
    for row in prices.get("results", []):
        by_id.setdefault(row.get("productId"), []).append(row)
    out = []
    for prod in products.get("results", []):
        name = prod.get("name") or ""
        if not is_prize_wall(name):
            continue
        price = _pick_price(by_id.get(prod.get("productId"))) or {}
        out.append({
            "tcgplayer_id": prod.get("productId"),
            "name": name,
            "title": title_from_name(name),
            "number": _ext(prod, "Number"),
            "image": prod.get("imageUrl"),
            "url": "https://www.tcgplayer.com/product/%s" % prod.get("productId"),
            "group_id": group["id"],
            "group_name": group["name"],
            "market": _num(price.get("marketPrice")),
            "low": _num(price.get("lowPrice")),
            "mid": _num(price.get("midPrice")),
            "high": _num(price.get("highPrice")),
        })
    return out


def parse_regulars(products, group):
    """Regular printings (plain name, or "(Starter)") with an image, from one group."""
    promo = bool(GROUP_RE.search(group["name"] or ""))
    out = []
    for prod in products.get("results", []):
        name = prod.get("name") or ""
        tags = {t.strip().lower() for t in PAREN_RE.findall(name)}
        if not prod.get("imageUrl") or not tags <= REGULAR_TAGS:
            continue
        out.append({
            "tcgplayer_id": prod.get("productId"),
            "name": name,
            "key": common.slugify(PAREN_RE.sub("", name)),
            "number": _ext(prod, "Number"),
            "image": prod.get("imageUrl"),
            "group_name": group["name"],
            "promo": promo,
            "starter": bool(tags),
        })
    return out


def _clean_number(number):
    return re.sub(r"\s+", "", number or "")


def find_regular(title, number, set_name, regulars):
    """The regular printing of a Legend (same art as its metal prize wall card), or None.

    Matches the card title by slug (so "Kai'Sa" and "Kaisa" agree), then prefers:
    the same collector number ("139/166", not "139a/166"), a group named after the
    card's set, a set group over a promo group, a plain name over "(Starter)", and
    finally the lowest product id, so the choice is stable from day to day.
    """
    key = common.slugify(title or "")
    cands = [r for r in regulars if r["key"] == key]
    if not cands:
        return None
    number = _clean_number(number)
    set_name = (set_name or "").lower()

    def rank(r):
        same_set = bool(set_name) and (r["group_name"] or "").lower().endswith(set_name)
        return (_clean_number(r["number"]) != number, not same_set, r["promo"], r["starter"],
                r["tcgplayer_id"] or 0)
    return min(cands, key=rank)


def _get_json(get, url):
    return json.loads(get(url))


def fetch(get=common.http_get):
    """Fetch every prize wall product with prices.

    Returns {"ok": bool, "as_of": str|None, "products": [...], "regulars": [...],
    "errors": [...]}. A failed group is reported in errors; the others still count.
    "ok" depends on the promo groups only; the set groups are read (products only,
    no prices) just for the regular printings behind the fallback images.
    """
    result = {"ok": False, "as_of": None, "products": [], "regulars": [], "errors": []}
    try:
        cat = find_category(_get_json(get, BASE + "/categories"))
        all_groups = _get_json(get, "%s/%s/groups" % (BASE, cat))
        groups = select_groups(all_groups)
    except Exception as exc:  # noqa: BLE001 - any failure means "keep last known"
        result["errors"].append("catalog: %s" % exc)
        return result
    try:
        result["as_of"] = get(LAST_UPDATED).strip() or None
    except Exception as exc:  # noqa: BLE001
        result["errors"].append("last-updated: %s" % exc)
    ok_groups = 0
    for grp in groups:
        try:
            products = _get_json(get, "%s/%s/%s/products" % (BASE, cat, grp["id"]))
            prices = _get_json(get, "%s/%s/%s/prices" % (BASE, cat, grp["id"]))
        except Exception as exc:  # noqa: BLE001
            result["errors"].append("group %s: %s" % (grp["id"], exc))
            continue
        ok_groups += 1
        result["products"].extend(parse_group(products, prices, grp))
        result["regulars"].extend(parse_regulars(products, grp))
    result["ok"] = ok_groups > 0
    promo_ids = {g["id"] for g in groups}
    for raw in all_groups.get("results", []):
        if raw.get("groupId") in promo_ids:
            continue
        grp = {"id": raw.get("groupId"), "name": raw.get("name") or ""}
        try:
            products = _get_json(get, "%s/%s/%s/products" % (BASE, cat, grp["id"]))
        except Exception as exc:  # noqa: BLE001
            result["errors"].append("group %s: %s" % (grp["id"], exc))
            continue
        result["regulars"].extend(parse_regulars(products, grp))
    return result
