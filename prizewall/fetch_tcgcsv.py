"""TCGplayer prices through tcgcsv.com (a free daily mirror of TCGplayer's catalog).

Finds the Riftbound category, scans its promo / organized-play groups and keeps
every product whose name contains "(Prize Wall)". "(Best Of)" metal cards and
"Overnumbered" plated Legends are a different prize and are left out.
"""

import json
import re

from . import common

BASE = "https://tcgcsv.com/tcgplayer"
LAST_UPDATED = "https://tcgcsv.com/last-updated.txt"
DEFAULT_CATEGORY = 89  # used only if the categories list can't be matched
GROUP_RE = re.compile(r"promo|organi[sz]ed play|prize", re.I)
SUFFIX_RE = re.compile(r"\s*\((?:metal|plated|prize wall)\)", re.I)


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


def _get_json(get, url):
    return json.loads(get(url))


def fetch(get=common.http_get):
    """Fetch every prize wall product with prices.

    Returns {"ok": bool, "as_of": str|None, "products": [...], "errors": [...]}.
    A failed group is reported in errors; the others still count.
    """
    result = {"ok": False, "as_of": None, "products": [], "errors": []}
    try:
        cat = find_category(_get_json(get, BASE + "/categories"))
        groups = select_groups(_get_json(get, "%s/%s/groups" % (BASE, cat)))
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
    result["ok"] = ok_groups > 0
    return result
