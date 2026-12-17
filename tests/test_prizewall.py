import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import urllib.robotparser
from unittest import mock

from prizewall import build, common, fetch_pricecharting, fetch_tcgcsv, update

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")
REPO = os.path.dirname(HERE)


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return fh.read()


def fake_get_factory(calls=None, fail=()):
    """Serve tcgcsv / PriceCharting URLs from fixtures."""
    def get(url):
        if calls is not None:
            calls.append(url)
        for bad in fail:
            if bad in url:
                raise common.FetchError(url + ": simulated failure")
        if url.endswith("/tcgplayer/categories"):
            return fixture("tcgcsv_categories.json")
        if url.endswith("/tcgplayer/89/groups"):
            return fixture("tcgcsv_groups.json")
        if url.endswith("last-updated.txt"):
            return "2026-12-13T20:06:24+0000\n"
        for kind in ("products", "prices"):
            for gid in ("24528", "24343", "24552"):
                if url.endswith("/89/%s/%s" % (gid, kind)):
                    return fixture("tcgcsv_%s_%s.json" % (kind, gid))
        for gid in ("24819", "24344", "24698", "24560", "24439"):  # set groups: products only
            if url.endswith("/89/%s/products" % gid):
                return fixture("tcgcsv_products_%s.json" % gid)
        if re.search(r"/tcgplayer/89/[0-9]+/products$", url):
            return '{"results": []}'  # other set groups (bundles, Legacy...): nothing relevant
        if url.endswith("/robots.txt"):
            return "User-agent: *\nDisallow: /stripe-connect\nDisallow: /publish-offer\nDisallow: /buy\n"
        if "jayce-defender-of-tomorrow" in url:
            return fixture("pricecharting_jayce.html")
        if "annie-dark-child" in url:
            return fixture("pricecharting_annie.html")
        raise common.FetchError(url + ": 404")
    return get


def card(title, number, set_name, tcg=None, pc="", **extra):
    c = {"id": common.card_id(title, number), "title": title, "legend": title.split(",")[0],
         "set": set_name, "number": number, "tcgplayer_id": tcg, "pricecharting_slug": pc,
         "pricecharting_reliable": True, "confirmed": True, "added": "2026-12-14",
         "added_by": "test", "note": ""}
    c.update(extra)
    return c


SAMPLE_CARDS = [
    card("Jayce, Defender of Tomorrow", "149/166", "Vendetta", 722795, "jayce-defender-of-tomorrow-prize-wall-149"),
    card("Kai'Sa, Daughter of the Void", "247/298", "Origins", 689166, "",),
    card("Ahri, Nine-Tailed Fox", "255/298", "Origins", 689170, "ahri-prizewall-255",
         pricecharting_reliable=False, pricecharting_note="mixes in regular promo"),
    card("Annie, Dark Child", "017/024", "Proving Grounds", 689178, "annie-dark-child-prize-wall-17"),
    card("Orianna, Lady of Clockwork", "145/167", "Radiance", None, ""),
    card("Ekko, Boy Who Shattered Time", "139/167", "Radiance", None, "", confirmed=False),
]


class TempRepo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.paths = common.Paths(self.tmp)
        os.makedirs(self.paths.data)
        common.write_json(self.paths.cards, {"cards": json.loads(json.dumps(SAMPLE_CARDS))})
        common.write_json(self.paths.manual, {"entries": [{
            "card": "orianna-lady-of-clockwork-145", "source": "Cardmarket", "price": 1090.0,
            "currency": "EUR", "kind": "ask", "date": "2026-12-14",
            "url": "https://www.cardmarket.com/en/Riftbound/Cards/Orianna-Lady-of-Clockwork/Versions",
            "note": "14 listed; asking price, not sold"}, {
            "card": "ekko-boy-who-shattered-time-139", "source": "eBay", "price": 900.0,
            "currency": "USD", "kind": "sold", "date": "2026-12-10", "url": "", "note": "test sale"}]})
        self.sleeps = []

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_update(self, **kw):
        kw.setdefault("get", fake_get_factory())
        kw.setdefault("sleep", self.sleeps.append)
        return update.update(self.paths, log=lambda *_: None, **kw)

    def latest(self):
        return common.read_json(self.paths.latest)


class TestFilter(unittest.TestCase):
    def test_prize_wall_filter(self):
        self.assertTrue(fetch_tcgcsv.is_prize_wall("Jayce, Defender of Tomorrow (Metal) (Prize Wall)"))
        self.assertTrue(fetch_tcgcsv.is_prize_wall("Orianna, Lady of Clockwork (Metal) (PRIZE WALL)"))
        self.assertFalse(fetch_tcgcsv.is_prize_wall("Jayce, Defender of Tomorrow (Metal) (Best Of)"))
        self.assertFalse(fetch_tcgcsv.is_prize_wall("Jinx, Rebel"))
        self.assertFalse(fetch_tcgcsv.is_prize_wall("Ekko, Boy Who Shattered Time (Overnumbered)"))
        self.assertFalse(fetch_tcgcsv.is_prize_wall("X (Metal) (Best Of) (Prize Wall)"))

    def test_parse_fixture_group(self):
        products = json.loads(fixture("tcgcsv_products_24528.json"))
        prices = json.loads(fixture("tcgcsv_prices_24528.json"))
        got = fetch_tcgcsv.parse_group(products, prices, {"id": 24528, "name": "OP promos"})
        names = sorted(p["name"] for p in got)
        self.assertEqual(names, sorted([
            "Ahri, Nine-Tailed Fox (Metal) (Prize Wall)",
            "Jayce, Defender of Tomorrow (Metal) (Prize Wall)",
            "Kai'Sa, Daughter of the Void (Metal) (Prize Wall)",
            "Kha'Zix, Voidreaver (Metal) (Prize Wall)",
        ]))
        ahri = [p for p in got if p["tcgplayer_id"] == 689170][0]
        self.assertEqual(ahri["market"], 10000.0)
        self.assertEqual(ahri["low"], 12500.0)
        self.assertEqual(ahri["title"], "Ahri, Nine-Tailed Fox")
        self.assertTrue(ahri["image"].startswith("https://tcgplayer-cdn.tcgplayer.com/"))
        jayce = [p for p in got if p["tcgplayer_id"] == 722795][0]
        self.assertIsNone(jayce["market"])  # no price row: no data, not zero

    def test_fetch_finds_category_and_promo_groups(self):
        calls = []
        res = fetch_tcgcsv.fetch(get=fake_get_factory(calls))
        self.assertTrue(res["ok"])
        self.assertEqual(res["as_of"], "2026-12-13T20:06:24+0000")
        self.assertIn("https://tcgcsv.com/tcgplayer/89/24528/products", calls)
        # Radiance main set is not a promo group: its products are read for regular art, never its prices.
        self.assertIn("https://tcgcsv.com/tcgplayer/89/24819/products", calls)
        self.assertFalse(any("/24819/prices" in c for c in calls))
        self.assertEqual(len(res["products"]), 4)
        self.assertEqual(res["errors"], [])


class TestRegularArt(unittest.TestCase):
    """The regular (non-metal) printing whose art stands in for a missing metal photo."""

    @classmethod
    def setUpClass(cls):
        cls.regs = fetch_tcgcsv.fetch(get=fake_get_factory())["regulars"]

    def pick(self, title, number, set_name):
        reg = fetch_tcgcsv.find_regular(title, number, set_name, self.regs)
        return reg and reg["tcgplayer_id"]

    def test_plain_printing_beats_overnumbered_and_signature(self):
        self.assertEqual(self.pick("Jayce, Defender of Tomorrow", "149/166", "Vendetta"), 706020)
        self.assertEqual(self.pick("Ahri, Nine-Tailed Fox", "255/298", "Origins"), 653053)

    def test_names_with_apostrophes(self):
        self.assertEqual(self.pick("Kai'Sa, Daughter of the Void", "247/298", "Origins"), 653045)
        self.assertEqual(self.pick("Kha'Zix, Voidreaver", "201/219", "Unleashed"), 684104)
        self.assertEqual(self.pick("K'Sante, Pride of Nazumah", "147/167", "Radiance"), 722311)
        self.assertEqual(self.pick("K’sante, Pride of Nazumah", "147/167", "Radiance"), 722311)

    def test_cards_without_a_tcgplayer_product(self):
        self.assertEqual(self.pick("Orianna, Lady of Clockwork", "145/167", "Radiance"), 721340)
        self.assertEqual(self.pick("Ekko, Boy Who Shattered Time", "139/167", "Radiance"), 722293)
        self.assertIsNone(self.pick("Riven, The Exile", "149/167", "Radiance"))  # not in the fixtures

    def test_set_number_beats_promo_variant(self):
        # The promo group also lists "Akali, Rogue Assassin" as 139a/166; the Vendetta 139/166 wins.
        self.assertEqual(self.pick("Akali, Rogue Assassin", "139/166", "Vendetta"), 706094)
        self.assertEqual(self.pick("Akali, Rogue Assassin", "", ""), 706094)  # set group over promo group

    def test_starter_printing_counts_as_regular(self):
        self.assertEqual(self.pick("Annie, Dark Child", "017/024", "Proving Grounds"), 653152)

    def test_metal_and_other_printings_never_match(self):
        names = [r["name"] for r in self.regs]
        for bad in ("(Metal)", "(Prize Wall)", "(Best Of)", "(Overnumbered)", "(Signature)"):
            self.assertFalse([n for n in names if bad in n], bad)
        self.assertIsNone(fetch_tcgcsv.find_regular("Akali, Rogue Assassin", "139/166", "Vendetta", [
            {"tcgplayer_id": 1, "name": "Akali, Rogue Assassin (Metal)", "key": "akali-rogue-assassin-metal",
             "number": "139/166", "image": "x", "group_name": "Vendetta", "promo": False, "starter": False}]))

    def test_same_set_group_beats_promo_group_with_same_number(self):
        regs = [
            {"tcgplayer_id": 680247, "name": "Annie, Dark Child", "key": "annie-dark-child", "number": "017/024",
             "image": "promo.jpg", "group_name": "Riftbound Organized Play Promotional Cards",
             "promo": True, "starter": False},
            {"tcgplayer_id": 653152, "name": "Annie, Dark Child (Starter)", "key": "annie-dark-child",
             "number": "017/024", "image": "starter.jpg", "group_name": "Origins: Proving Grounds",
             "promo": False, "starter": True},
        ]
        got = fetch_tcgcsv.find_regular("Annie, Dark Child", "017/024", "Proving Grounds", regs)
        self.assertEqual(got["image"], "starter.jpg")


class TestPriceCharting(unittest.TestCase):
    def test_parse_page(self):
        got = fetch_pricecharting.parse_page(fixture("pricecharting_jayce.html"))
        self.assertEqual(got["ungraded"], 2617.68)
        self.assertEqual(got["volume"], "1 sale per year")
        self.assertEqual(got["sales"][0]["date"], "2026-08-22")
        self.assertEqual(got["sales"][0]["source"], "eBay")
        self.assertTrue(got["sales"][0]["matches"])
        annie = fetch_pricecharting.parse_page(fixture("pricecharting_annie.html"))
        self.assertEqual(annie["sales"][0]["source"], "TCGplayer")

    def test_best_offer_sale_uses_accepted_price(self):
        got = fetch_pricecharting.parse_page(fixture("pricecharting_jinx.html"))
        self.assertEqual(got["ungraded"], 5000.0)
        self.assertEqual(len(got["sales"]), 1)
        self.assertEqual(got["sales"][0]["price"], 5000.0)  # not the $6,000 list price
        self.assertTrue(got["sales"][0]["best_offer"])
        self.assertTrue(got["sales"][0]["matches"])  # "Prizewall ... Metal"

    def test_robots_disallow_and_rate_limit(self):
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(["User-agent: *", "Disallow: /game/"])
        res = fetch_pricecharting.fetch([SAMPLE_CARDS[0]], get=fake_get_factory(), robots=rp, sleep=lambda s: None)
        self.assertEqual(res["results"], {})
        self.assertIn("robots.txt disallows", res["errors"][SAMPLE_CARDS[0]["id"]])

        sleeps = []
        res = fetch_pricecharting.fetch([SAMPLE_CARDS[0], SAMPLE_CARDS[3]], get=fake_get_factory(),
                                        sleep=sleeps.append, clock=lambda: 0.0)
        self.assertEqual(len(res["results"]), 2)
        self.assertEqual(sleeps, [2.0])  # waited between the two page requests

    def test_unreadable_robots_skips_source(self):
        res = fetch_pricecharting.fetch([SAMPLE_CARDS[0]], get=fake_get_factory(fail=("robots.txt",)))
        self.assertFalse(res["allowed"])
        self.assertEqual(res["results"], {})


class TestHttp(unittest.TestCase):
    def test_retries_with_backoff(self):
        import urllib.error
        sleeps = []
        err = urllib.error.HTTPError("u", 503, "busy", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err) as m:
            with self.assertRaises(common.FetchError):
                common.http_get("https://example.invalid/x", sleep=sleeps.append)
        self.assertEqual(m.call_count, 3)
        self.assertEqual(sleeps, [2.0, 4.0])
        ua = m.call_args[0][0].get_header("User-agent")
        self.assertEqual(ua, "prizewall-bot (+https://github.com/myrinae0/prizewall)")


class TestUpdate(TempRepo):
    def test_update_merges_sources(self):
        summary = self.run_update()
        lat = self.latest()["cards"]
        self.assertEqual(lat["ahri-nine-tailed-fox-255"]["tcgplayer"]["market"], 10000.0)
        self.assertEqual(lat["jayce-defender-of-tomorrow-149"]["pricecharting"]["ungraded"], 2617.68)
        self.assertIsNone(lat["ahri-nine-tailed-fox-255"]["pricecharting"])  # page failed, nothing known
        self.assertEqual(summary["cards"], 7)  # Kha'Zix was auto-added

    def test_new_prize_wall_product_is_auto_added(self):
        self.run_update()
        cards = common.read_json(self.paths.cards)["cards"]
        kz = [c for c in cards if c.get("tcgplayer_id") == 696692]
        self.assertEqual(len(kz), 1)
        self.assertEqual(kz[0]["title"], "Kha'Zix, Voidreaver")
        self.assertEqual(kz[0]["set"], "Unleashed")
        self.assertIn("auto", kz[0]["added_by"])

    def test_existing_card_is_linked_not_duplicated(self):
        cards = [card("Kha'Zix, Voidreaver", "201/219", "Unleashed", None, "")]
        common.write_json(self.paths.cards, {"cards": cards})
        self.run_update()
        got = common.read_json(self.paths.cards)["cards"]
        self.assertEqual(len([c for c in got if c["title"].startswith("Kha'Zix")]), 1)
        self.assertEqual(got[0]["tcgplayer_id"], 696692)

    def test_failure_keeps_last_known_and_marks_stale(self):
        self.run_update()
        first = self.latest()["cards"]["ahri-nine-tailed-fox-255"]["tcgplayer"]
        self.run_update(get=fake_get_factory(fail=("tcgcsv.com",)), force=True)
        rec = self.latest()["cards"]["ahri-nine-tailed-fox-255"]["tcgplayer"]
        self.assertEqual(rec["market"], first["market"])
        self.assertTrue(rec["stale"])
        self.assertEqual(rec["as_of"], first["as_of"])
        self.assertFalse(self.latest()["sources"]["tcgplayer"]["ok"])

    def test_pricecharting_page_failure_keeps_value_stale(self):
        self.run_update()
        self.run_update(get=fake_get_factory(fail=("jayce-defender",)), force=True)
        rec = self.latest()["cards"]["jayce-defender-of-tomorrow-149"]["pricecharting"]
        self.assertEqual(rec["ungraded"], 2617.68)
        self.assertTrue(rec["stale"])
        annie = self.latest()["cards"]["annie-dark-child-17"]["pricecharting"]
        self.assertFalse(annie["stale"])

    def test_fallback_images_saved(self):
        self.run_update()
        lat = self.latest()["cards"]
        cdn = "https://tcgplayer-cdn.tcgplayer.com/product/%s_200w.jpg"
        self.assertEqual(lat["orianna-lady-of-clockwork-145"]["image_fallback"]["image"], cdn % 721340)
        self.assertIsNone(lat["orianna-lady-of-clockwork-145"]["tcgplayer"])  # no product: still no TCGplayer data
        self.assertEqual(lat["ekko-boy-who-shattered-time-139"]["image_fallback"]["image"], cdn % 722293)
        jayce = lat["jayce-defender-of-tomorrow-149"]
        self.assertEqual(jayce["tcgplayer"]["image"], cdn % 722795)  # metal photo stays first
        self.assertEqual(jayce["image_fallback"]["image"], cdn % 706020)
        self.assertEqual(jayce["image_fallback"]["product_name"], "Jayce, Defender of Tomorrow")
        self.assertEqual(lat["kaisa-daughter-of-the-void-247"]["image_fallback"]["tcgplayer_id"], 653045)

    def test_fallback_images_kept_when_tcgcsv_fails_or_offline(self):
        self.run_update()
        first = self.latest()["cards"]["orianna-lady-of-clockwork-145"]["image_fallback"]
        self.run_update(get=fake_get_factory(fail=("tcgcsv.com",)), force=True)
        self.assertEqual(self.latest()["cards"]["orianna-lady-of-clockwork-145"]["image_fallback"], first)
        update.update(self.paths, offline=True, log=lambda *_: None)
        self.assertEqual(self.latest()["cards"]["orianna-lady-of-clockwork-145"]["image_fallback"], first)

    def test_merge_functions_directly(self):
        prev = {"a": {"tcgplayer": {"market": 5.0, "stale": False, "as_of": "2026-12-01"}}}
        out = update.merge_tcgplayer([{"id": "a", "tcgplayer_id": 1}, {"id": "b", "tcgplayer_id": 2}],
                                     prev, {"products": []}, "2026-12-14")
        self.assertTrue(out["a"]["stale"])
        self.assertEqual(out["a"]["market"], 5.0)
        self.assertNotIn("b", out)  # never invented

    def test_history_append_is_idempotent(self):
        self.run_update()
        path = update.history_path(self.paths, common.today())
        with open(path) as fh:
            first = fh.read()
        self.run_update(force=True)
        with open(path) as fh:
            second = fh.read()
        self.assertEqual(first, second)
        doc = json.loads(second)
        self.assertEqual(list(doc), [common.today()])
        self.assertEqual(doc[common.today()]["ahri-nine-tailed-fox-255"]["m"], 10000.0)

    def test_history_skips_stale_values(self):
        latest = {"cards": {"a": {"tcgplayer": {"market": 5.0, "stale": True}},
                            "b": {"tcgplayer": {"market": 6.0, "low": 7.0, "stale": False}}}}
        self.assertEqual(update.snapshot(latest), {"b": {"m": 6.0, "l": 7.0}})

    def test_pricecharting_skipped_when_fresh_today(self):
        self.run_update()
        calls = []
        self.run_update(get=fake_get_factory(calls))
        self.assertFalse(any("jayce-defender" in c or "annie-dark-child" in c for c in calls))
        self.assertTrue(any("ahri-prizewall" in c for c in calls))  # failed earlier, so tried again

    def test_offline_makes_no_network_calls(self):
        self.run_update()
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("network used")) as m:
            update.update(self.paths, offline=True, log=lambda *_: None)
            build.build(self.paths, log=lambda *_: None)
        self.assertEqual(m.call_count, 0)
        self.assertFalse(common.OFFLINE)  # flag restored afterwards
        self.assertEqual(self.latest()["cards"]["ahri-nine-tailed-fox-255"]["tcgplayer"]["market"], 10000.0)

    def test_offline_flag_blocks_http(self):
        old = common.OFFLINE
        common.OFFLINE = True
        try:
            with mock.patch("urllib.request.urlopen") as m:
                with self.assertRaises(common.NetworkDisabled):
                    common.http_get("https://tcgcsv.com/x")
            m.assert_not_called()
        finally:
            common.OFFLINE = old


class TestBuild(TempRepo):
    def build_site(self, run_update=True):
        if run_update:
            self.run_update()
        build.build(self.paths, log=lambda *_: None)
        with open(os.path.join(self.paths.site, "index.html"), encoding="utf-8") as fh:
            return fh.read()

    def test_every_card_and_cname(self):
        page = self.build_site()
        import html as h
        for c in common.read_json(self.paths.cards)["cards"]:
            self.assertIn(h.escape(c["title"]), page, c["title"])
            self.assertIn('data-id="%s"' % c["id"], page)
        with open(os.path.join(self.paths.site, "CNAME")) as fh:
            self.assertEqual(fh.read().strip(), "prizewall.chimaek.io")
        self.assertTrue(os.path.exists(os.path.join(self.paths.site, ".nojekyll")))
        for name in ("app.js", "style.css", "data/latest.json", "data/history.json"):
            self.assertTrue(os.path.exists(os.path.join(self.paths.site, name)), name)
        self.assertIn("Prize Wall", page)
        self.assertIn("Riftbound prize wall plated Legend prices", page)
        self.assertIn("by myrinae", page)
        self.assertIn("Not affiliated with Riot Games.", page)

    def test_manual_entries_show_kind(self):
        page = self.build_site()
        self.assertIn("€1,090.00", page)
        self.assertIn('<span class="tag ask">ask</span>', page)
        self.assertIn('<span class="tag sold">sold</span>', page)
        self.assertIn("Cardmarket", page)
        pub = common.read_json(os.path.join(self.paths.site, "data", "latest.json"))
        ori = [c for c in pub["cards"] if c["id"] == "orianna-lady-of-clockwork-145"][0]
        self.assertEqual(ori["manual"][0]["kind"], "ask")
        self.assertEqual(ori["best_estimate"]["kind"], "ask")
        ekko = [c for c in pub["cards"] if c["id"] == "ekko-boy-who-shattered-time-139"][0]
        self.assertEqual(ekko["best_estimate"]["kind"], "sale")

    def test_no_data_when_nothing_known(self):
        cards = [card("Riven, The Exile", "149/167", "Radiance", None, "")]
        common.write_json(self.paths.cards, {"cards": cards})
        common.write_json(self.paths.manual, {"entries": []})
        page = self.build_site(run_update=False)
        row = page[page.index('data-id="riven-the-exile-149"'):]
        row = row[:row.index("</tr>")]
        self.assertEqual(row.count("no data"), 6)
        self.assertNotIn("$", row)

    def test_unreliable_pricecharting_not_used_for_estimate(self):
        rec = {"tcgplayer": None, "pricecharting": {"ungraded": 13.47, "reliable": False}, "manual": []}
        self.assertIsNone(build.best_estimate(rec))
        rec["tcgplayer"] = {"low": 1999.99}
        self.assertEqual(build.best_estimate(rec)["kind"], "ask")

    def test_unreliable_pricecharting_numbers_hidden(self):
        cards = [card("Miss Fortune, Bounty Hunter", "267/298", "Origins", 689176,
                      "miss-fortune-bounty-hunter-prizewall-267", pricecharting_reliable=False,
                      pricecharting_note="mixes in the regular promo")]
        common.write_json(self.paths.cards, {"cards": cards})
        common.write_json(self.paths.manual, {"entries": []})
        cid = cards[0]["id"]
        common.write_json(self.paths.latest, {"date": "2026-12-14", "updated_at": "2026-12-14T00:00:00Z",
                                              "sources": {}, "cards": {cid: {
            "tcgplayer": {"market": 1999.0, "low": 1999.99, "as_of": "2026-12-13", "stale": False},
            "pricecharting": {"ungraded": 13.47, "reliable": False, "note": "mixes in the regular promo",
                              "as_of": "2026-12-14", "stale": False, "volume": "1 sale per month",
                              "url": "https://www.pricecharting.com/game/riftbound-promo/x",
                              "sales": [{"date": "2026-12-01", "price": 13.65, "source": "eBay",
                                         "title": "Miss Fortune Metal Prize Wall", "matches": True}]}}}})
        page = self.build_site(run_update=False)
        row = page[page.index('data-id="%s"' % cid):]
        row = row[:row.index("</tr>")]
        self.assertIn("Unreliable", row)
        self.assertNotIn("13.47", row)
        self.assertNotIn("13.65", row)
        self.assertIn("PriceCharting</a>", row)
        pub = common.read_json(os.path.join(self.paths.site, "data", "latest.json"))
        mf = [c for c in pub["cards"] if c["id"] == cid][0]
        self.assertIsNone(mf["pricecharting"]["ungraded"])
        self.assertEqual(mf["pricecharting"]["sales"], [])
        with open(os.path.join(self.paths.site, "data", "latest.json")) as fh:
            raw = fh.read()
        self.assertNotIn("13.47", raw)
        self.assertNotIn("13.65", raw)

    def row(self, page, cid):
        row = page[page.index('data-id="%s"' % cid):]
        return row[:row.index("</tr>")]

    def test_available_filter_lists_latest_three_sets(self):
        page = self.build_site()
        sets = [s for s in build.SET_ORDER if 'data-set="%s"' % s in page]
        self.assertGreaterEqual(len(sets), 3)
        self.assertIn('<option value="@available" data-sets="%s" selected>Available (latest 3 sets)</option>'
                      % "|".join(sets[-3:]), page)
        js = open(os.path.join(os.path.dirname(build.__file__), "static", "app.js")).read()
        self.assertIn('getAttribute("data-sets")', js)

    def test_fallback_image_rendered(self):
        page = self.build_site()
        self.assertIn("function pwFallback(img)", page[:page.index("</head>")])
        cdn = "https://tcgplayer-cdn.tcgplayer.com/product/%s_200w.jpg"
        # No metal product at all: the regular art directly, labeled.
        ori = self.row(page, "orianna-lady-of-clockwork-145")
        label = "Orianna, Lady of Clockwork (regular art; no photo of the metal card yet)"
        self.assertIn('<img src="%s" alt="%s"' % (cdn % 721340, label), ori)
        self.assertIn('title="%s"' % label, ori)
        self.assertIn('<span class="art-note">regular art</span>', ori)
        # Metal photo first, regular art only if it fails to load.
        jay = self.row(page, "jayce-defender-of-tomorrow-149")
        self.assertIn('<img src="%s" alt=""' % (cdn % 722795), jay)
        self.assertIn('data-fallback="%s"' % (cdn % 706020), jay)
        self.assertIn('data-fallback-title="Jayce, Defender of Tomorrow (regular art; no photo of the metal card yet)"', jay)
        self.assertIn('onerror="pwFallback(this)"', jay)
        self.assertIn('<span class="art-note" hidden>regular art</span>', jay)
        # Apostrophes are escaped inside the attributes.
        kai = self.row(page, "kaisa-daughter-of-the-void-247")
        self.assertIn('data-fallback-title="Kai&#x27;Sa, Daughter of the Void (regular art;', kai)
        pub = common.read_json(os.path.join(self.paths.site, "data", "latest.json"))
        ori_pub = [c for c in pub["cards"] if c["id"] == "orianna-lady-of-clockwork-145"][0]
        self.assertEqual(ori_pub["image_fallback"]["image"], cdn % 721340)

    def test_no_image_without_metal_or_regular_art(self):
        cards = [card("Riven, The Exile", "149/167", "Radiance", None, "")]
        common.write_json(self.paths.cards, {"cards": cards})
        page = self.build_site(run_update=False)
        self.assertIn('<td class="c-img" data-label=""></td>', self.row(page, "riven-the-exile-149"))
        rec = {"image": "https://tcgplayer-cdn.tcgplayer.com/product/1_200w.jpg"}
        html_ = build.render_image(cards[0], rec, None)
        self.assertNotIn("onerror", html_)  # metal photo with no regular art: unchanged markup
        self.assertNotIn("regular art", html_)

    def test_default_sort_highest_first(self):
        page = self.build_site()
        self.assertLess(page.index('data-id="ahri-nine-tailed-fox-255"'), page.index('data-id="jayce-defender-of-tomorrow-149"'))


# Private strings that must never appear, stored reversed so this file doesn't contain them.
FORBIDDEN = [w[::-1] for w in ("agall", "@sirhc", "zyx.agall")]


class TestPrivacy(TempRepo):
    def scan(self, root, skip_dirs=(".git", ".cache", "__pycache__")):
        hits = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for name in filenames:
                if name in skip_dirs:
                    continue  # in a git worktree ".git" is a file holding the main repo's local path
                path = os.path.join(dirpath, name)
                try:
                    with open(path, encoding="utf-8", errors="ignore") as fh:
                        text = fh.read().lower()
                except OSError:
                    continue
                for bad in FORBIDDEN:
                    if bad in text:
                        hits.append("%s: %s" % (os.path.relpath(path, root), bad))
        return hits

    def test_built_site_has_no_private_strings(self):
        self.run_update()
        build.build(self.paths, log=lambda *_: None)
        self.assertEqual(self.scan(self.paths.site), [])

    def test_repo_has_no_private_strings(self):
        self.assertEqual(self.scan(REPO), [])

    def test_commit_identities_are_myrinae(self):
        try:
            out = subprocess.run(["git", "-C", REPO, "log", "--format=%an %ae %cn %ce"],
                                 capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            self.skipTest("git not available")
        if out.returncode != 0:
            self.skipTest("no commits yet")
        for bad in FORBIDDEN:
            self.assertNotIn(bad, out.stdout.lower())


if __name__ == "__main__":
    unittest.main()
