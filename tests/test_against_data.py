"""Checks the engine against an independent recomputation from the raw operational DB.

Skipped when kestrel_ops.db is not present. Builds a fresh mart in a temp folder,
so it never touches var/. Run: python3 -m unittest discover -s tests
"""
import sqlite3
import sys
import tempfile
import unittest
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from control_tower import ask, build, config, dashboard, metrics as M, periods as P  # noqa: E402

SRC = config.SOURCE_DB


@unittest.skipUnless(SRC.exists(), f"needs {SRC}")
class AgainstData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mart = Path(tempfile.mkdtemp()) / "mart.db"
        build.build(SRC, cls.mart, log=lambda *a: None)
        con = build.connect(cls.mart)
        cls.unsynced = ask.Asker(con).ask("Freight cost per delivered case by warehouse last quarter")
        con.close()
        cls.synced = config.MART_DB.exists()
        if cls.synced:  # reuse prices/freight already pulled by `ct.py up`, as a rebuild would
            build._carry_over(config.MART_DB, cls.mart)
        cls.con = build.connect(cls.mart)
        cls.src = sqlite3.connect(f"file:{SRC}?mode=ro", uri=True)
        cls.engine = M.Engine(cls.con)
        cls.as_of = date(2026, 6, 30)

    def _raw_fill(self, start, end, key):
        """Plain-Python case fill straight from source tables, written separately from build.py."""
        outlets = {r[0]: r for r in self.src.execute("SELECT outlet_id, outlet_code, outlet_name, is_deleted, region_id FROM outlets")}
        ok = {oid for oid, (_, code, name, deleted, _) in outlets.items()
              if deleted == 0 and not code.startswith("TST") and "TEST" not in name.upper() and "DUMMY" not in name.upper()}
        num, den = defaultdict(float), defaultdict(float)
        q = """SELECT o.outlet_id, o.order_status, o.cancelled_reason_code, l.qty_uom, l.ordered_qty, l.delivered_qty,
                      l.case_pack_at_order, o.warehouse_id
               FROM order_lines l JOIN orders o USING(order_id) WHERE o.requested_delivery_date BETWEEN ? AND ?"""
        for oid, st, cc, uom, oq, dq, cp, wh in self.src.execute(q, (start, end)):
            if oid not in ok:
                continue
            if not (st in ("DELIVERED", "PARTIAL") or (st == "CANCELLED" and cc == "CR03_NO_STOCK")):
                continue
            k = {"region": outlets[oid][4], "warehouse": wh, "all": "all"}[key]
            div = 1.0 if uom == "CASE" else float(cp)
            num[k] += dq / div
            den[k] += oq / div
        return {k: num[k] / den[k] for k in den}

    def test_case_fill_matches_independent_calc(self):
        lm = P.last_month(self.as_of)
        raw = self._raw_fill(lm.start.isoformat(), lm.end.isoformat(), "warehouse")
        got = {r["key"]: r["value"] for r in self.engine.query(M.Query("case_fill", "warehouse", period=lm))["rows"]}
        self.assertEqual(set(raw), set(got))
        for k in raw:
            self.assertAlmostEqual(raw[k], got[k], places=9)

    def test_reconciliation_adds_up(self):
        steps = [r[0] for r in self.con.execute("SELECT lines FROM reconciliation ORDER BY step")]
        self.assertEqual(steps[0] - sum(steps[1:-1]), steps[-1])
        self.assertEqual(steps[0], self.src.execute("SELECT count(*) FROM order_lines").fetchone()[0])

    def test_ask_matches_dashboard_numbers(self):
        a = ask.Asker(self.con)
        r = a.ask("What was OTIF by region for the last complete quarter?")
        lq = P.last_complete_quarter(self.as_of)
        direct = {self.engine.label("region", x["key"]): x["display"]
                  for x in self.engine.query(M.Query("otif", "region", period=lq))["rows"]}
        self.assertEqual({row[0]: row[1] for row in r["rows"]}, direct)

    def test_sample_questions_all_answer(self):
        a = ask.Asker(self.con)
        qs = ["Which five outlets had the lowest case fill rate last month, excluding closed and test outlets?",
              "What was OTIF by region for the last complete quarter?",
              "Which categories drive the largest value of returns, and what is the leading reason code?",
              "Temperature excursions per hundred chilled deliveries, by month.",
              "Which routes are more than two hours late on more than one delivery in ten?",
              "Freight cost per delivered case, by warehouse, for the last quarter.",
              "Which outlets ordered a discontinued SKU after its discontinuation date?",
              "why did fill rate drop in the West last week"]
        for q in qs:
            r = a.ask(q)
            self.assertIn(r["status"], ("ok",) if self.synced else ("ok", "unavailable"), q)
        r = a.ask("Which five outlets had the lowest case fill rate last month?")
        self.assertEqual(len(r["rows"]), 5)
        self.assertEqual(r["interpretation"]["period"], "Jun 2026")
        self.assertEqual(a.ask("what is the weather in Mumbai")["status"], "unsupported")

    def test_off_script_questions_map_to_the_right_metric(self):
        """Regression set from the step-1 stress test: each of these was once silently misread."""
        a = ask.Asker(self.con)
        cases = [
            ("What percentage of dispatch value is returned in Dairy?", "Returns as % of dispatch value", {"category": "Dairy"}),
            ("How many credit notes are pending approval", "Credit notes (count)", {"status": "PENDING"}),
            ("stockout shortfall by category last month", "Cases short", {"reason": "SH01_STOCKOUT"}),
            ("How many orders were cancelled for stockouts?", "Cancelled orders", {"cancel_reason": "CR03_NO_STOCK"}),
            ("How many deliveries were more than 2 hours late last month?", "Deliveries > 2h late", None),
            ("Which region has the worst service?", "Case fill rate", None),
        ]
        if self.con.execute("SELECT count(*) FROM f_price").fetchone()[0]:
            cases.append(("Which retailer sells below MRP the most?", "Shelf price vs our MRP (median gap)", None))
        for q, label, flt in cases:
            r = a.ask(q)
            self.assertEqual(r["status"], "ok", q)
            self.assertEqual(r["interpretation"]["metric"], label, q)
            if flt:
                self.assertEqual(r["interpretation"]["filters"], flt, q)
        self.assertEqual(a.ask("fill rate trend for HORECA")["interpretation"]["breakdown"], "Month")
        r = a.ask("Compare fill rate this quarter vs last quarter")
        self.assertEqual(len(r["rows"]), 2)
        r = a.ask("Show me each fill vs case fill by channel")
        self.assertIn("Each (unit) fill rate", r["columns"])
        # before any sync, a freight question must say so rather than show n/a
        self.assertEqual(self.unsynced["status"], "unavailable")
        self.assertIn("haven't been synced", self.unsynced["answer"])
        if not self.con.execute("SELECT count(*) FROM f_freight").fetchone()[0]:
            self.skipTest("freight not synced locally; run `python3 ct.py up` once for the full check")
        r = a.ask("Freight cost by month")
        self.assertNotIn("Dec 2024", [row[0] for row in r["rows"]])
        self.assertIn("total over the period", r["answer"])
        self.assertEqual(a.ask("Where are we losing money?")["status"], "ok")
        self.assertIn("worst of 8 warehouses", a.ask("why is WH07 freight so expensive")["answer"])
        # a retailer price question must stay on retailers, not be turned into outlets
        self.assertEqual(a.ask("Which retailer sells below MRP the most?")["interpretation"]["breakdown"], "Retailer")

    def test_sharpened_answers(self):
        """Step 2: the three answers a reviewer reads closest lead with the verdict and the action."""
        a = ask.Asker(self.con)
        r = a.ask("why did fill rate drop in the West last week")
        self.assertRegex(r["answer"].split(":")[0], r"an unusual (drop|rise)|a normal \w+-to-\w+ (drop|rise)")
        self.assertIn("causes Kestrel controls", r["answer"])
        bridge = r["tables"][0]
        total = sum(float(row[-1].split()[0]) for row in bridge["rows"])
        lw, west = P.last_week(self.as_of), {"region": self.engine.region_ids["west"]}
        delta = (self.engine.value("case_fill", lw, **west) - self.engine.value("case_fill", lw.previous(), **west)) * 100
        self.assertAlmostEqual(total, delta, delta=0.03)  # exact bridge: reason effects sum to the change
        r = a.ask("What was OTIF by region for the last complete quarter?")
        self.assertIn("near zero everywhere", r["answer"])
        self.assertIn("In full (>=95%)", r["columns"])
        if self.con.execute("SELECT count(*) FROM f_price").fetchone()[0]:
            r = a.ask("For our top twenty SKUs by value, how does our MRP compare with the lowest observed "
                      "competitor price in Mumbai?")
            self.assertEqual(len(r["rows"]), 20)
            self.assertIn("Status", r["columns"])

    def test_alerts_only_for_rare_moves_and_no_site_blame_for_flat_fill(self):
        """Step 3: the front page must not call out a 'worst' site that is within noise."""
        items = dashboard.Dashboard(self.con).attention()
        heads = " | ".join(i["headline"] for i in items)
        self.assertNotIn("has the lowest case fill", heads)       # the old noisy alert is gone
        self.assertIn("Every order ships short", heads)
        for i in items:
            if i["headline"].startswith("Unusual drop"):
                self.assertRegex(i["detail"], r"(happened once|has not happened) in the previous \d+ weeks")
                self.assertEqual(ask.Asker(self.con).ask(i["ask"])["status"], "ok", i["ask"])

    def test_why_names_a_place_only_when_it_explains_enough(self):
        a = ask.Asker(self.con)
        r = a.ask("why did on-time delivery drop in the East region last week")
        self.assertNotIn("(none)", r["answer"])
        m = __import__("re").search(r"fell ([\d.]+) pts", r["answer"])
        total = float(m.group(1))
        for eff in __import__("re").findall(r"([\d.]+) pts of the total move", r["answer"]):
            self.assertGreaterEqual(float(eff), 0.25 * total)

    def test_test_and_deleted_outlets_never_appear(self):
        bad = {r[0] for r in self.con.execute("SELECT outlet_id FROM dim_outlet WHERE is_test=1 OR is_deleted=1")}
        for t in ("f_line", "f_order", "f_delivery", "f_return"):
            got = {r[0] for r in self.con.execute(f"SELECT DISTINCT outlet_id FROM {t}")}
            self.assertFalse(bad & got, t)


if __name__ == "__main__":
    unittest.main()
