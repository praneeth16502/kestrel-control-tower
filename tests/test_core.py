"""Unit tests that need no client data.  Run: python3 -m unittest discover -s tests"""
import functools
import os
import sqlite3
import sys
import tempfile
import threading
import unittest
from datetime import date
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from control_tower import build, freight, periods as P, scrape  # noqa: E402
import fake_partner_api  # noqa: E402

AS_OF = date(2026, 6, 30)


class PeriodTests(unittest.TestCase):
    def test_relative_periods_anchor_to_data_not_clock(self):
        self.assertEqual((P.last_month(AS_OF).start, P.last_month(AS_OF).end), (date(2026, 6, 1), date(2026, 6, 30)))
        lw = P.last_week(AS_OF)
        self.assertEqual((lw.start, lw.end), (date(2026, 6, 22), date(2026, 6, 28)))
        lq = P.last_complete_quarter(AS_OF)
        self.assertEqual((lq.start, lq.end), (date(2026, 4, 1), date(2026, 6, 30)))
        self.assertTrue(lq.label.startswith("FY27 Q1"))

    def test_fy_quarter_parsing(self):
        p, _ = P.parse("what was otif in q1", AS_OF)
        self.assertEqual((p.start, p.end), (date(2026, 4, 1), date(2026, 6, 30)))
        p, _ = P.parse("q4 fy26", AS_OF)
        self.assertEqual((p.start, p.end), (date(2026, 1, 1), date(2026, 3, 31)))
        p, _ = P.parse("returns in march", AS_OF)
        self.assertEqual(p.start, date(2026, 3, 1))
        p, _ = P.parse("returns in july", AS_OF)
        self.assertEqual(p.start, date(2025, 7, 1))  # most recent July that has data

    def test_previous_period_labels(self):
        self.assertEqual(P.last_month(AS_OF).previous().label, "May 2026")
        self.assertTrue(P.last_complete_quarter(AS_OF).previous().label.startswith("FY26 Q4"))


CARD = '''<div class="card product-item" data-listing-id="{id}">
<a href="/product/{id}.html"><strong>{title}</strong></a>
<div class="muted">FreshCart &middot; 400 g &middot; Dairy</div>
{price}
<div class="muted">MRP &#8377;293 &middot; {stock} &middot; rated 4.0 (12)</div>
<div class="muted">Last seen: 2026-06-20</div></div>'''
PRICES = {"mumbai": '<span class="price">&#8377;250.00</span>',
          "bengaluru": '<span class="pricing-block" data-price-paise="25000" data-currency="INR">Price on card</span>',
          "delhi": '<div class="amt"><em>Rs.</em> 250.00 <small>incl. taxes</small></div>',
          "chennai": '<b class="sellingPrice">INR 250.00</b>'}


def page(city, n, of, ids, pager):
    cards = "".join(CARD.format(id=i, title="Pack of 1 Kestrel Milk 400g (New)", price=PRICES[city],
                                stock="In stock") for i in ids)
    return (f'<div class="wrap"><p class="muted">Home / {city} / page {n} of {of}</p><div class=\'grid\'>{cards}'
            f"</div><p class='pager'>{pager}</p></div>")


class ScrapeTests(unittest.TestCase):
    def test_all_four_price_markups(self):
        for city in PRICES:
            n, of, cards, rej = scrape.parse_listing_page(page(city, 1, 1, [1], ""))
            self.assertEqual((n, of, len(cards), rej), (1, 1, 1, []), city)
            self.assertAlmostEqual(cards[0]["shelf_price"], 250.0, msg=city)

    def test_out_of_stock_and_match(self):
        html = page("mumbai", 1, 1, [7], "").replace("In stock", "Currently unavailable")
        _, _, cards, _ = scrape.parse_listing_page(html)
        self.assertEqual(cards[0]["in_stock"], 0)
        prods = {("kestrel", "milk", 400.0): [{"product_id": 1, "mrp_inr": 293.0}],
                 ("kestrel select", "milk", 400.0): [{"product_id": 2, "mrp_inr": 300.0}]}
        p, how = scrape.match(cards[0], prods)
        self.assertEqual(p["product_id"], 1)
        self.assertIn("MRP confirms", how)
        p, how = scrape.match({"title": "Kestrel Sel. Milk 400ML", "listed_mrp": 300.0}, prods)
        self.assertEqual(p["product_id"], 2)  # sub-brand alias, unit label ignored

    def test_crawl_survives_broken_pager_and_respects_robots(self):
        """Pager links use ?p=N (static server returns page 1); real pages are index_pN.html."""
        d = Path(tempfile.mkdtemp())
        (d / "city" / "chennai").mkdir(parents=True)
        (d / "internal").mkdir()
        (d / "internal" / "secret.html").write_text("confidential")
        (d / "robots.txt").write_text("User-agent: *\nDisallow: /internal/\nCrawl-delay: 0\n")
        (d / "sitemap.txt").write_text("/city/chennai/index.html\n/internal/secret.html\n")
        pager = " ".join(f'<a href="/city/chennai/index.html?p={i}">{i}</a>' for i in (1, 2, 3))
        (d / "city/chennai/index.html").write_text(page("chennai", 1, 3, [1, 2], pager))
        (d / "city/chennai/index_p2.html").write_text(page("chennai", 2, 3, [3, 4], pager))
        (d / "city/chennai/index_p3.html").write_text(page("chennai", 3, 3, [5, 1], pager))  # repeats listing 1
        handler = functools.partial(_QuietHandler, directory=str(d))
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            res = scrape.crawl(f"http://127.0.0.1:{srv.server_address[1]}", log=lambda *a: None)
        finally:
            srv.shutdown(); srv.server_close()
        self.assertEqual(sorted(res["listings"]), [1, 2, 3, 4, 5])
        self.assertEqual(res["problems"], [])
        self.assertTrue(any("serves page 1" in n for n in res["notes"]))
        self.assertLess(res["requests"], 12)


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


class FreightTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "m.db"
        con = build.connect(self.tmp)
        con.executescript(build.SCHEMA_EXT)
        con.executescript("""
            CREATE TABLE dim_warehouse (warehouse_id, warehouse_code, warehouse_name, city, region_id, region_name);
            CREATE TABLE dim_route (route_id, route_code, warehouse_id);""")
        con.executemany("INSERT INTO dim_warehouse VALUES (?,?,?,?,?,?)",
                        [(i, f"WH{i:02d}", f"DC {i}", "x", 1, "West") for i in range(1, 9)])
        con.executemany("INSERT INTO dim_route VALUES (?,?,?)", [(i, f"RT{i:04d}", 1) for i in range(1, 141)])
        con.commit()
        self.con = con
        self.addCleanup(con.close)

    def test_full_walk_with_chaos_publishes_everything_in_rupees(self):
        srv = fake_partner_api.serve(total=1000, chaos=0.3, forced=(429, 503, 429))  # chaos always exercised
        try:
            c = freight.Client(f"http://127.0.0.1:{srv.server_address[1]}", sleep=lambda s: None, log=lambda *a: None)
            n = freight.run(self.con, client=c, log=lambda *a: None)
        finally:
            srv.shutdown(); srv.server_close()
        self.assertEqual(n, 1000)
        self.assertGreaterEqual(c.stats["429"], 2)
        self.assertGreaterEqual(c.stats["503"], 1)
        row = self.con.execute("SELECT base_inr, total_inr FROM f_freight WHERE invoice_id='FI-0000000'").fetchone()
        raw = fake_partner_api.builtin_generator(1000)[1](0)["amount"]
        self.assertAlmostEqual(row[0], raw / 100.0)  # paise -> rupees
        self.assertAlmostEqual(row[1], raw / 100.0 * 1.05)  # + 5% fuel surcharge

    def test_bad_key_fails_fast_and_publishes_nothing(self):
        srv = fake_partner_api.serve(total=50, chaos=0)
        try:
            c = freight.Client(f"http://127.0.0.1:{srv.server_address[1]}", api_key="wrong", log=lambda *a: None)
            self.assertIsNone(freight.run(self.con, client=c, log=lambda *a: None))
        finally:
            srv.shutdown(); srv.server_close()
        self.assertEqual(self.con.execute("SELECT count(*) FROM f_freight").fetchone()[0], 0)
        self.assertIn("401", self.con.execute("SELECT message FROM sync_status").fetchone()[0])

    def test_cursor_that_does_not_advance_aborts(self):
        class Stuck:
            stats = {"requests": 0, "429": 0, "503": 0, "errors": 0}
            base = "stub"

            def get(self, path, **kw):
                if path == "/v1/carriers":
                    return {"data": []}
                return {"data": [], "next_cursor": "cur_5", "total_estimate": 10}
        self.assertIsNone(freight.run(self.con, client=Stuck(), log=lambda *a: None))
        self.assertIn("did not advance", self.con.execute("SELECT message FROM sync_status").fetchone()[0])


class LauncherTests(unittest.TestCase):
    """Regressions found running the pack's real partner_api/server.py."""

    def setUp(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("ct", ROOT / "ct.py")
        self.ct = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.ct)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_interrupted_sync_is_resumed_on_next_start(self):
        db = Path(self.tmp.name) / "m.db"
        con = sqlite3.connect(db)
        con.execute("CREATE TABLE sync_status (source TEXT, state TEXT, last_success_at TEXT)")
        import time as _t
        now = _t.strftime("%Y-%m-%d %H:%M:%S UTC", _t.gmtime())
        con.execute("INSERT INTO sync_status VALUES ('partner_api', 'running', ?)", (now,))
        con.execute("INSERT INTO sync_status VALUES ('bazaarpulse', 'ok', ?)", (now,))
        con.commit()
        con.close()
        orig = build.connect
        build.connect = lambda *a, **k: sqlite3.connect(db)
        self.addCleanup(setattr, build, "connect", orig)
        self.assertTrue(self.ct.needs_sync("partner_api"), "a sync left 'running' by Ctrl-C must resume")
        self.assertFalse(self.ct.needs_sync("bazaarpulse"), "a fresh successful sync must not rerun")

    def test_chatty_child_does_not_block_on_its_own_logs(self):
        from control_tower import config
        orig = config.VAR
        config.VAR = Path(self.tmp.name)
        self.addCleanup(setattr, config, "VAR", orig)
        # 400 KB to stderr: an unread pipe (64 KB) would block this child forever
        p = self.ct._spawn([sys.executable, "-c", "import sys; sys.stderr.write('x' * 400_000)"], "chatty")
        self.ct.CHILDREN.remove(p)
        self.assertEqual(p.wait(timeout=10), 0)
        self.assertGreaterEqual(p.log_path.stat().st_size, 400_000)


if __name__ == "__main__":
    unittest.main()
