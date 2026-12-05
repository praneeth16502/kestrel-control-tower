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
from control_tower import ask, build, config, metrics as M, periods as P  # noqa: E402

SRC = config.SOURCE_DB


@unittest.skipUnless(SRC.exists(), f"needs {SRC}")
class AgainstData(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mart = Path(tempfile.mkdtemp()) / "mart.db"
        build.build(SRC, cls.mart, log=lambda *a: None)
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
            self.assertEqual(r["status"], "ok", q)
        r = a.ask("Which five outlets had the lowest case fill rate last month?")
        self.assertEqual(len(r["rows"]), 5)
        self.assertEqual(r["interpretation"]["period"], "Jun 2026")
        self.assertEqual(a.ask("what is the weather in Mumbai")["status"], "unsupported")

    def test_test_and_deleted_outlets_never_appear(self):
        bad = {r[0] for r in self.con.execute("SELECT outlet_id FROM dim_outlet WHERE is_test=1 OR is_deleted=1")}
        for t in ("f_line", "f_order", "f_delivery", "f_return"):
            got = {r[0] for r in self.con.execute(f"SELECT DISTINCT outlet_id FROM {t}")}
            self.assertFalse(bad & got, t)


if __name__ == "__main__":
    unittest.main()
