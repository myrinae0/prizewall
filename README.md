# Prize Wall

Daily market prices for every Riftbound (League of Legends TCG) **Prize Wall Plated Legend**: the holographic metal Legend cards players redeem with prize wall tickets at Regionals and similar events. TCGplayer lists them as `<Legend> (Metal) (Prize Wall)` in the group "Riftbound Organized Play Promotional Cards".

Live site: <https://prizewall.chimaek.io>

Out of scope: the separate `(Metal) (Best Of)` cards (a performance prize) and the Overnumbered plated Legends.

By myrinae. Not affiliated with Riot Games.

## Sources

Every source is shown in its own column. The site never averages them. The "best estimate" column picks one number and says where it came from: TCGplayer market, else PriceCharting ungraded (if that page is reliable), else the newest manual sale, else the lowest asking price. Every number shows an "as of" date and whether it is a **sale** or an **ask** (a listing nobody has paid yet). A card with nothing known shows "no data".

1. **TCGplayer via [tcgcsv.com](https://tcgcsv.com)** (free daily mirror of TCGplayer's catalog and prices, no key). The script finds the Riftbound category and every promo / organized-play group, and keeps each product whose name contains "(Prize Wall)" (not "(Best Of)", not "Overnumbered"). We record the market price (TCGplayer's sales-based price), the low listing, mid and high. A new prize wall product (for example a Radiance one) is added to `data/cards.json` automatically the day TCGplayer lists it.
   - Limit: many cards have no TCGplayer market price because they rarely sell there.
2. **[PriceCharting](https://www.pricecharting.com)** (category `riftbound-promo`): the ungraded price and recent sold sales (eBay and TCGplayer) from each card's product page.
   - robots.txt (checked 2026-12-14) disallows only `/stripe-connect`, `/publish-offer` and `/buy`, so product pages under `/game/` are allowed. The script re-reads robots.txt on every run and skips any page it disallows, or the whole source if robots.txt can't be read.
   - Their terms let websites reference their prices with a clear citation and a visible link to PriceCharting. The site credits PriceCharting and links every number to its product page.
   - Polite: at most one request every 2 seconds, a generic User-Agent (`prizewall-bot (+https://github.com/myrinae0/prizewall)`), pages cached for 20 hours, retries with backoff, and pages already fetched today are not fetched again.
   - Limit: some PriceCharting pages mix in sales of a cheaper non-metal promo of the same Legend (Ahri, Miss Fortune, Lux and probably Kai'Sa). Those cards are flagged unreliable in `data/cards.json`; the site shows only an "Unreliable" note and the link (no PriceCharting number or sale for that card, on the page or in `site/data/latest.json`) and leaves it out of the best estimate. A page whose recent sales don't mention metal, plated or prize wall is flagged the same way automatically.
3. **Manual entries** in `data/manual.json`, for cards no tracker lists yet (such as the Radiance plated Legends) or for numbers from sites that block automated reads.
   - eBay and Cardmarket block automated reads (bot checks), so their prices are manual only.

If a source fails, the last known value stays on the page, marked **stale**, with its original date.

## Add a manual price

Add an object to `entries` in `data/manual.json`:

```json
{
  "card": "orianna-lady-of-clockwork-145",
  "source": "Cardmarket",
  "price": 1090.00,
  "currency": "EUR",
  "kind": "ask",
  "date": "2026-12-14",
  "url": "https://www.cardmarket.com/en/Riftbound/Cards/Orianna-Lady-of-Clockwork/Versions",
  "note": "14 listed; asking price, not sold"
}
```

- `card` is the card's `id` from `data/cards.json`.
- `kind` is `ask` (a listing) or `sold` (a completed sale).
- `currency` is the price's own currency. No conversion is done.

Push to `main`; the workflow rebuilds the site. Locally: `python3 -m prizewall update --offline && python3 -m prizewall build`.

## Add a card

Add an object to `cards` in `data/cards.json`:

```json
{
  "id": "riven-the-exile-149",
  "title": "Riven, The Exile",
  "legend": "Riven",
  "set": "Radiance",
  "number": "149/167",
  "tcgplayer_id": null,
  "pricecharting_slug": "",
  "pricecharting_reliable": true,
  "confirmed": false,
  "added": "2026-12-14",
  "added_by": "manual",
  "note": ""
}
```

- `tcgplayer_id` is the number in `https://www.tcgplayer.com/product/<id>`. Leave it `null` until TCGplayer lists the card; the daily job links it by name when it appears.
- `pricecharting_slug` is the last part of `https://www.pricecharting.com/game/riftbound-promo/<slug>`.
- Set `pricecharting_reliable` to `false` (and add `pricecharting_note`) if that page mixes in other cards.
- `confirmed: false` shows an "unconfirmed" badge (a Legend whose prize wall version isn't confirmed yet).

## How it runs

`.github/workflows/update.yml` runs daily at 13:30 UTC, on manual dispatch, and on every push to `main`:

1. Run the tests.
2. `python3 -m prizewall update`: fetch both sources, merge with the last known values, write `data/latest.json` and today's snapshot in `data/history/YYYY-MM.json` (one entry per card per day; a re-run the same day replaces it).
3. Commit changed `data/` back to `main` as github-actions[bot] with `[skip ci]` (the workflow also ignores pushes by the bot, so it can't loop).
4. `python3 -m prizewall build`: write `site/` (`index.html`, `app.js`, `style.css`, `data/latest.json`, `data/history.json`, `CNAME`, `.nojekyll`).
5. Deploy `site/` to GitHub Pages with the official Pages actions.

No secrets are needed.

## Commands

```
python3 -m prizewall update [--offline] [--force]   # fetch and merge (offline: no network)
python3 -m prizewall build                          # write site/
python3 -m prizewall status                         # what data we have
python3 -m unittest discover -s tests               # tests
```

Python 3 standard library only. The site is plain HTML, CSS and JavaScript (no framework, no CDN). Card images are hotlinked from TCGplayer's CDN. TCGplayer has no photo of some metal cards (its image URL returns 403) and no product at all for others (the Radiance Legends), so the update job also reads the products (not prices) of every Riftbound set group on tcgcsv.com and stores the regular printing of each Legend (same name and collector number; not Overnumbered, Signature or alternate art) as `image_fallback` in `data/latest.json`. The page tries the metal photo first and swaps in that regular art if it fails to load, with the label "regular art" and the title `<name> (regular art; no photo of the metal card yet)`.
