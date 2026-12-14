"""CLI: python3 -m prizewall update [--offline] [--force] | build | status"""

import argparse
import sys

from . import build, common, update


def status(paths):
    cards = update.load_cards(paths)["cards"]
    latest = update.load_latest(paths)
    manual = update.load_manual(paths)
    recs = latest.get("cards", {})
    print("cards: %d (by set: %s)" % (len(cards), ", ".join(
        "%s %d" % (s, sum(1 for c in cards if c.get("set") == s))
        for s in sorted({c.get("set", "") for c in cards}))))
    print("latest: %s (updated_at %s)" % (latest.get("date"), latest.get("updated_at")))
    for name, src in sorted(latest.get("sources", {}).items()):
        errs = src.get("errors") or {}
        print("  %s: ok=%s as_of=%s checked=%s errors=%d" % (
            name, src.get("ok"), src.get("as_of"), src.get("checked"), len(errs)))
    t = sum(1 for r in recs.values() if (r.get("tcgplayer") or {}).get("market") is not None
            or (r.get("tcgplayer") or {}).get("low") is not None)
    p = sum(1 for r in recs.values() if (r.get("pricecharting") or {}).get("ungraded") is not None)
    stale = sum(1 for r in recs.values() for k in ("tcgplayer", "pricecharting") if (r.get(k) or {}).get("stale"))
    print("with prices: TCGplayer %d, PriceCharting %d, manual %d; stale records %d" % (
        t, p, len({e.get("card") for e in manual.get("entries", [])}), stale))
    ids = {c["id"] for c in cards}
    orphans = [e.get("card") for e in manual.get("entries", []) if e.get("card") not in ids]
    if orphans:
        print("WARNING: manual entries for unknown card ids: " + ", ".join(map(str, orphans)))
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m prizewall")
    sub = ap.add_subparsers(dest="cmd", required=True)
    up = sub.add_parser("update", help="fetch prices, merge, save data/latest.json and history")
    up.add_argument("--offline", action="store_true", help="no network: re-merge manual entries and the card list only")
    up.add_argument("--force", action="store_true", help="re-fetch PriceCharting pages already fetched today")
    sub.add_parser("build", help="write the static site to site/")
    sub.add_parser("status", help="show what data we have")
    args = ap.parse_args(argv)
    paths = common.Paths()
    if args.cmd == "update":
        update.update(paths, offline=args.offline, force=args.force)
        return 0
    if args.cmd == "build":
        build.build(paths)
        return 0
    return status(paths)


if __name__ == "__main__":
    sys.exit(main())
