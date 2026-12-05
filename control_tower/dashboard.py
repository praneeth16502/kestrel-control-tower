"""The front page: where we are losing service and money, without being asked.

Every number here comes from metrics.Engine, so it matches what the ask box
returns for the same question.
"""
from datetime import date

from . import config
from . import metrics as M
from . import periods as P


def _safe(fn, default=None):
    try:
        return fn()
    except M.UnsupportedQuery:
        return default


class Dashboard:
    def __init__(self, con, region=None):
        self.con = con
        self.e = M.Engine(con)
        self.as_of = date.fromisoformat(con.execute("SELECT value FROM meta WHERE key='as_of'").fetchone()[0])
        self.region_name = None
        self.f = {}
        if region:
            rid = self.e.region_ids.get(region.lower())
            if rid:
                self.f = {"region": rid}
                self.region_name = self.e.label("region", rid)
        self.scope_word = f"{self.region_name} average" if self.region_name else "company-wide"
        self.lm = P.last_month(self.as_of)
        self.lq = P.last_complete_quarter(self.as_of)

    def q(self, metric, by=None, period=None, order=None, limit=None, filters=None, **kw):
        flt = dict(self.f)
        flt.update(filters or {})
        if "region" in flt and by == "region":
            flt.pop("region")
        return self.e.query(M.Query(metric, by, flt, period, order, limit, **kw))

    def v(self, metric, period=None, filters=None):
        r = _safe(lambda: self.q(metric, None, period, filters=filters))
        return r["total"]["value"] if r and r["total"] else None

    # ------------------------------------------------------------------ build
    def build(self):
        attention = self.attention()
        return {
            "header": self.header(),
            "briefing": self.briefing(attention),
            "board": self.board_strip(),
            "attention": attention,
            "service": self.service(),
            "cold_chain": self.cold_chain(),
            "money": self.money(),
            "price": self.price(),
        }

    def header(self):
        meta = dict(self.con.execute("SELECT key, value FROM meta").fetchall())
        syncs = [dict(r) for r in self.con.execute("SELECT * FROM sync_status")]
        regions = [r[0] for r in self.con.execute("SELECT region_name FROM dim_region ORDER BY region_id")]
        managers = {r[0]: r[1] for r in self.con.execute("SELECT region_name, regional_manager FROM dim_region")}
        return {"as_of": meta["as_of"], "report_date": P.report_date(self.as_of).isoformat(),
                "built_at": meta["built_at"], "region": self.region_name, "regions": regions,
                "manager": managers.get(self.region_name), "syncs": syncs,
                "last_month": self.lm.label, "last_quarter": self.lq.label,
                "settings": {"on_time_min": config.ON_TIME_TOLERANCE_MIN, "in_full": config.IN_FULL_MIN_FILL,
                             "near_expiry_days": config.NEAR_EXPIRY_DAYS}}

    def board_strip(self):
        """Q1 on the front page (D-02): latest FY Q1 vs the same quarter last year and the quarter before."""
        q1 = self.lq if self.lq.label.split()[1] == "Q1" else None
        if q1 is None:  # data ends mid-year: show the most recent complete Q1
            fy = P.fy_of(self.as_of) - (0 if self.as_of >= P.fy_quarter_bounds(P.fy_of(self.as_of), 1)[1] else 1)
            s, e = P.fy_quarter_bounds(fy, 1)
            q1 = P.Period(s, e, P.quarter_label(fy, 1))
        ly, prev = q1.same_last_year(), q1.previous()
        ly.label = P.quarter_label(P.fy_of(ly.start), 1)
        tiles = []
        has_freight = self.con.execute("SELECT count(*) FROM f_freight").fetchone()[0] > 0
        for key in ("case_fill", "each_fill", "otif", "on_time", "excursions", "returns_pct", "freight_per_case"):
            m = M.METRICS[key]
            if key == "freight_per_case" and not has_freight:
                tiles.append({"metric": key, "label": m.label, "value": "awaiting sync", "better": m.better,
                              "definition": "Freight invoices have not been pulled from the partner API yet."})
                continue
            cur, a, b = self.v(key, q1), self.v(key, ly), self.v(key, prev)
            sub = {"otif": f"strict OTIF 0%: no order is ever 100% complete",
                   "returns_pct": "credit notes are small next to dispatch value"}.get(key)
            tiles.append({"metric": key, "label": m.label, "value": M.fmt(cur, m.fmt), "raw": cur, "sub": sub,
                          "spark": _safe(lambda: self._month_spark(key, "last 12 months", last=12)),
                          "vs_ly": _delta(cur, a, m), "vs_prev": _delta(cur, b, m), "better": m.better,
                          "definition": m.definition, "caveat": m.caveat})
        nex = _safe(lambda: self.q("near_expiry_value", None, q1))
        beyond = self.con.execute("SELECT avg(expiry_beyond_life) FROM f_inventory").fetchone()[0] or 0
        tiles.append({"metric": "near_expiry_value", "label": "Near-expiry stock (end of quarter)",
                      "sub": f"treat with care: {beyond:.0%} of batches show expiry beyond shelf life",
                      "value": nex["total"]["display"] if nex and nex["total"] else "n/a",
                      "definition": M.METRICS["near_expiry_value"].definition, "better": "low"})
        return {"period": q1.label, "vs_ly": ly.label, "vs_prev": prev.label, "tiles": tiles}

    def service(self):
        out = {"period": self.lm.label, "tables": []}
        for dim, n in (("region", 5), ("warehouse", 5), ("route", 5), ("outlet", 5)):
            if dim == "region" and self.f:
                continue
            r = self.q("case_fill", dim, self.lm, "worst", n)
            each = {x["key"]: x for x in self.q("each_fill", dim, self.lm)["rows"]}
            otif = {} if dim == "outlet" else {x["key"]: x for x in _safe(lambda: self.q("otif", dim, self.lm), {"rows": []})["rows"]}
            rows = [[x["label"], x["display"], each.get(x["key"], {}).get("display", "-"),
                     otif.get(x["key"], {}).get("display", "-"), f"{x['volume']:,.0f}"] for x in r["rows"]]
            serving = f" serving {self.region_name} outlets" if self.region_name and dim in ("warehouse", "route") else ""
            out["tables"].append({"title": f"Worst {M.DIM_LABEL[dim].lower()}s{serving} by case fill",
                                  "columns": [M.DIM_LABEL[dim], "Case fill", "Each fill", "OTIF", "Cases ordered"],
                                  "rows": rows, "ask": f"Which {dim}s had the lowest case fill rate last month?",
                                  "note": (f"Ignores {r['dropped_small']} with under {r['min_volume']:,.0f} cases ordered"
                                           if r["dropped_small"] else "")})
        cf = self.q("case_fill", "month")["rows"]
        ef = {x["key"]: x["value"] for x in self.q("each_fill", "month")["rows"]}
        out["trend"] = {"labels": [x["label"] for x in cf], "series": [
            {"name": "Case fill", "values": [x["value"] for x in cf]},
            {"name": "Each fill", "values": [ef.get(x["key"]) for x in cf]}], "fmt": "pct"}
        late = self.q("late_2h", "route", self.lm, "worst", 5)
        out["late_routes"] = {"title": "Routes most often > 2h late", "columns": ["Route", "> 2h late", "Deliveries"],
                              "rows": [[x["label"], x["display"], f"{x['volume']:,.0f}"] for x in late["rows"]],
                              "note": self._late_note(late)}
        return out

    def _late_note(self, late):
        allr = self.q("late_2h", "route", self.lm)["rows"]
        over = sum(1 for x in allr if x["value"] > 0.1)
        return (f"{late['total']['display']} of deliveries were > 2h late in {self.lm.label}; "
                f"{over} of {len(allr)} routes are late on more than one delivery in ten.")

    def cold_chain(self):
        exc = self.q("excursions", "month")["rows"]
        sen = {x["key"]: x["value"] for x in self.q("sensor_breaches", "month")["rows"]}
        nonref = self.q("chilled_non_reefer", "warehouse", self.lm, "worst")
        nex = self.q("near_expiry_value", "warehouse", None, "worst")
        rt06 = self.q("cold_chain_returns", "category", self.lq, "worst", 5)
        return {
            "trend": {"labels": [x["label"] for x in exc], "fmt": "per100", "series": [
                {"name": "Vendor flag", "values": [x["value"] for x in exc]},
                {"name": "Sensor > 8C", "values": [sen.get(x["key"]) for x in exc]}]},
            "kpis": [
                {"label": f"Excursions / 100 chilled deliveries, {self.lm.label}", "value": M.fmt(self.v("excursions", self.lm), "per100")},
                {"label": f"Chilled loads on non-reefer routes, {self.lm.label}", "value": nonref["total"]["display"]},
                {"label": "Near-expiry stock (latest snapshot)", "value": nex["total"]["display"]},
                {"label": f"Cold-chain returns (RT06), {self.lq.label}", "value": rt06["total"]["display"] if rt06["total"] else "n/a"},
            ],
            "tables": [
                {"title": f"Chilled loads on non-reefer routes, {self.lm.label}", "columns": ["Warehouse", "Share", "Chilled deliveries"],
                 "rows": [[x["label"], x["display"], f"{x['volume']:,.0f}"] for x in nonref["rows"]],
                 "ask": "chilled loads on non-reefer routes by warehouse last month"},
                {"title": f"Near-expiry stock (<= {config.NEAR_EXPIRY_DAYS} days), latest snapshot", "columns": ["Warehouse", "Value", "Cases on hand"],
                 "rows": [[x["label"], x["display"], f"{x['volume']:,.0f}"] for x in nex["rows"]],
                 "ask": "near expiry stock by category"},
            ],
            "note": M.METRICS["excursions"].caveat,
        }

    def money(self):
        out = {"kpis": [], "tables": []}
        fpc = _safe(lambda: self.q("freight_per_case", "warehouse", self.lq, "worst"))
        has_freight = self.con.execute("SELECT count(*) FROM f_freight").fetchone()[0] > 0
        if has_freight and fpc:
            out["tables"].append({"title": f"Freight cost per delivered case, {self.lq.label}",
                                  "columns": ["Warehouse", "Per case", "Cases delivered"],
                                  "rows": [[x["label"], x["display"], f"{x['volume']:,.0f}"] for x in fpc["rows"]],
                                  "note": M.METRICS["freight_per_case"].caveat,
                                  "ask": "Freight cost per delivered case by warehouse last quarter"})
            flt = "WHERE region_id = ?" if self.f else ""
            prm = [self.f["region"]] if self.f else []
            carriers = self.con.execute(f"""
                SELECT carrier_name, sum(total_inr), sum(CASE WHEN status='DISPUTED' THEN total_inr ELSE 0 END)/sum(total_inr),
                  sum(detention_inr), sum(temperature_controlled AND NOT carrier_reefer_capable),
                  sum(1 - carrier_serves_region), count(*)
                FROM f_freight {flt} {'AND' if flt else 'WHERE'} service_date BETWEEN ? AND ?
                GROUP BY 1 ORDER BY 2 DESC""", prm + [self.lq.start.isoformat(), self.lq.end.isoformat()]).fetchall()
            out["tables"].append({"title": f"Carriers, {self.lq.label}: where freight leaks",
                                  "columns": ["Carrier", "Billed", "Disputed", "Detention", "Reefer billed, not reefer-capable",
                                              "Billed outside service region", "Invoices"],
                                  "rows": [[c[0], M.inr(c[1]), f"{c[2] * 100:.1f}%", M.inr(c[3]), f"{c[4]:,}", f"{c[5]:,}",
                                            f"{c[6]:,}"] for c in carriers],
                                  "note": "Per-case cost by carrier is not shown: invoices carry no order or delivery key."})
        else:
            out["freight_unavailable"] = True
        ret = self.q("returns_value", "category", self.lq, "worst")
        rpct = {x["key"]: x for x in self.q("returns_pct", "category", self.lq)["rows"]}
        rows = []
        for x in ret["rows"]:
            lead = self.q("returns_value", "reason", self.lq, "worst", 1, filters={"category": x["key"]})["rows"]
            rows.append([x["label"], x["display"], rpct.get(x["key"], {}).get("display", "-"),
                         f"{lead[0]['label']}" if lead else "-"])
        out["tables"].append({"title": f"Returns and credit notes by category, {self.lq.label}",
                              "columns": ["Category", "Credit notes", "% of dispatch", "Leading reason"], "rows": rows,
                              "ask": "Which categories drive the largest value of returns, and what is the leading reason code?"})
        rf, rp = ("AND region_id = ?", [self.f["region"]]) if self.f else ("", [])
        leaks = self.con.execute(f"""SELECT
             sum(CASE WHEN on_cancelled_order=1 AND counted=1 THEN value END), sum(on_cancelled_order),
             sum(CASE WHEN exceeds_delivered=1 AND counted=1 THEN value END), sum(exceeds_delivered)
             FROM f_return WHERE 1=1 {rf}""", rp).fetchone()
        out["kpis"] = [
            {"label": f"Returns as % of dispatch, {self.lq.label}", "value": M.fmt(self.v("returns_pct", self.lq), "pct")},
            {"label": f"Freight per delivered case, {self.lq.label}",
             "value": M.fmt(self.v("freight_per_case", self.lq), "inr_per_case") if has_freight else "syncing"},
            {"label": "Credit notes on cancelled orders (all data)", "value": M.inr(leaks[0] or 0), "sub": f"{leaks[1] or 0:,} notes"},
            {"label": "Credit notes for more than was delivered", "value": M.inr(leaks[2] or 0), "sub": f"{leaks[3] or 0:,} notes"},
        ]
        return out

    def price(self):
        n = self.con.execute("SELECT count(*), max(scraped_at) FROM f_price").fetchone()
        if not n[0]:
            return {"unavailable": True}
        rf, rp = ("AND region_id = ?", [self.f["region"]]) if self.f else ("", [])
        cities = [r[0] for r in self.con.execute(f"SELECT DISTINCT city FROM f_price WHERE 1=1 {rf} ORDER BY 1", rp)]
        if not cities:
            covered = ", ".join(r[0] for r in self.con.execute("SELECT DISTINCT city FROM f_price ORDER BY 1"))
            return {"unavailable": True, "reason": f"BazaarPulse only tracks {covered}; none of them are in the "
                                                   f"{self.region_name} region, so there is no shelf price to compare."}
        cats = [r[0] for r in self.con.execute("SELECT DISTINCT category FROM f_price ORDER BY 1")]
        grid = []
        for cat in cats:
            row = [cat]
            for city in cities:
                r = self.e.query(M.Query("price_gap", None, {"city": city, "category": cat}))
                row.append({"v": r["total"]["value"] if r["total"] else None,
                            "d": r["total"]["display"] if r["total"] else "-", "n": r["total"]["volume"] if r["total"] else 0})
            grid.append(row)
        deep = self.con.execute(f"""SELECT f.city, f.retailer, p.sku_code || ' ' || p.product_name, f.shelf_price, f.our_mrp,
             f.our_list_price, f.gap_pct FROM f_price f JOIN dim_product p USING(product_id)
             WHERE f.in_stock=1 AND f.below_trade=1 {rf} ORDER BY f.gap_pct LIMIT 10""", rp).fetchall()
        tot = self.con.execute(f"""SELECT count(*), sum(above_mrp), sum(below_trade), sum(in_stock) FROM f_price
             WHERE product_id IS NOT NULL {rf}""", rp).fetchone()
        return {"scraped_at": n[1], "cities": cities, "grid": grid,
                "kpis": [{"label": "Median shelf price vs our MRP", "value": M.fmt(self.e.value("price_gap", **({"region": self.f["region"]} if self.f else {})), "pct_signed")},
                         {"label": "Listings above MRP", "value": f"{tot[1]:,} of {tot[0]:,}", "sub": "illegal at retail in India"},
                         {"label": "Listings below our trade price", "value": f"{tot[2]:,}", "sub": "retailer sells below what it pays us"}],
                "deep": {"title": "On shelf below our own trade price (deepest first)",
                         "columns": ["City", "Retailer", "SKU", "Shelf", "Our MRP", "Our trade", "vs MRP"],
                         "rows": [[d[0], d[1], d[2], f"₹{d[3]:,.2f}", f"₹{d[4]:,.0f}", f"₹{d[5]:,.2f}",
                                   f"{d[6] * 100:+.1f}%"] for d in deep]}}

    def _month_spark(self, metric, caption, last=None, band=False, fmt=None):
        """Monthly series for a small chart. Months before the order data starts are left out (partial)."""
        start = self.con.execute("SELECT min(order_date) FROM f_line").fetchone()[0][:7]
        rows = [r for r in self.q(metric, "month")["rows"] if str(r["key"]) >= start and r["value"] is not None]
        if last:
            rows = rows[-last:]
        m = M.METRICS[metric]
        f = fmt or {"pct": "pct", "pct_signed": "pct", "per100": "per100", "inr_per_case": "inr_case"}.get(m.fmt, "count")
        return {"type": "line", "fmt": f, "caption": caption, "band": band,
                "labels": [r["label"] for r in rows], "values": [r["value"] for r in rows]}

    def _gap_histogram(self, rf, rp):
        """How shelf prices spread around our MRP: 5-point bins, below MRP vs above."""
        gaps = [r[0] for r in self.con.execute(
            f"SELECT gap_pct FROM f_price WHERE in_stock=1 AND product_id IS NOT NULL {rf}", rp)]
        edges = list(range(-30, 15, 5))
        counts = [sum(1 for g in gaps if lo <= g * 100 < lo + 5) for lo in edges]
        return {"type": "hist", "fmt": "count", "caption": "listings by gap to MRP; line is MRP",
                "labels": [f"{lo:+d}% to {lo + 5:+d}%" for lo in edges], "values": counts,
                "split": edges.index(0)}

    def briefing(self, items):
        """One plain sentence that says what matters, built from the ranked call-outs."""
        words = {0: "No", 1: "One", 2: "Two", 3: "Three"}
        n = sum(1 for i in items if i.get("kind") == "unusual")
        parts = [f"{words.get(n, n)} unusual drop{'' if n == 1 else 's'} last week" if n else "No unusual drops last week"]
        sysi = next((i for i in items if i.get("kind") == "systemic"), None)
        if sysi and sysi.get("fill") is not None:
            parts.append(f"fill is stuck at {sysi['fill'] * 100:.1f}%")
        cold = next((i for i in items if i.get("kind") == "cold"), None)
        if cold:
            parts.append(f"{cold['share'] * 100:.0f}% of chilled loads went without a reefer")
        text = ", ".join(parts[:-1]) + (", and " if len(parts) > 2 else " and ") + parts[-1] if len(parts) > 1 else parts[0]
        return {"text": text[0].upper() + text[1:] + ".",
                "scope": (f"{self.region_name} region, {self.lm.label}" if self.region_name else f"All regions, {self.lm.label}")}

    def unusual_moves(self, max_items=2):
        """Flag last week's moves that history says are rare (same test as the 'why' answers).

        A move is unusual when a change at least this bad happened in no more than 1 of the
        previous 26 weeks. Only bad-direction moves on meaningful volume are flagged.
        """
        lw = P.last_week(self.as_of)
        start = self.con.execute("SELECT min(order_date) FROM f_line").fetchone()[0]
        week = M.WEEK.format(d="commit_date")
        rf, rp = ("AND region_id = ?", [self.f["region"]]) if self.f else ("", [])
        specs = [
            ("case_fill", "region", f"SELECT region_id, {week}, sum(del_cases), sum(ord_cases) FROM f_line "
             f"WHERE in_fill=1 {rf} GROUP BY 1, 2", "fill rate", "high", 1500),
            ("case_fill", "warehouse", f"SELECT warehouse_id, {week}, sum(del_cases), sum(ord_cases) FROM f_line "
             f"WHERE in_fill=1 {rf} GROUP BY 1, 2", "fill rate", "high", 1500),
            ("on_time", "region", f"SELECT region_id, {week}, sum(on_time), count(*) FROM f_delivery "
             f"WHERE 1=1 {rf} GROUP BY 1, 2", "on-time delivery", "high", 150),
        ]
        found = []
        for metric, dim, sql, word, better, min_vol in specs:
            if dim == "region" and self.f:
                continue
            series = {}
            for key, wk, num, den in self.con.execute(sql, rp):
                if wk >= start and wk <= lw.start.isoformat() and den:
                    series.setdefault(key, []).append((wk, num / den, den))
            for key, pts in series.items():
                pts.sort()
                if len(pts) < 10 or pts[-1][0] != lw.start.isoformat() or pts[-1][2] < min_vol:
                    continue
                vals = [v for _, v, _ in pts]
                delta = vals[-1] - vals[-2]
                hist = [b - a for a, b in zip(vals[-28:-2], vals[-27:-1])]
                if not hist or (delta >= 0) == (better == "high"):
                    continue
                k = sum(1 for d in hist if d <= delta)
                if k <= 1:
                    spark = {"type": "line", "fmt": "pct", "highlight": "last", "caption": "weekly, last 27 weeks",
                             "labels": [w for w, _, _ in pts[-27:]], "values": vals[-27:]}
                    found.append((k, delta, metric, dim, key, vals[-2], vals[-1], len(hist), word, spark))
        found.sort(key=lambda f: (f[0], f[1]))
        items = []
        for k, delta, metric, dim, key, before, after, n, word, spark in found[:max_items]:
            name = self.e.label(dim, key)
            code = name.split()[0]
            where = f"in the {name} region" if dim == "region" else f"at {code}"
            ask_where = where + (f" in the {self.region_name} region" if self.region_name and dim != "region" else "")
            items.append({"severity": "high", "area": "Service",
                          "headline": f"Unusual drop in {word} {where} last week",
                          "impact": f"\u2212{abs(delta) * 100:.1f} pts", "impact_note": "week on week", "kind": "unusual",
                          "spark": spark,
                          "detail": f"{before:.1%} to {after:.1%} ({lw.label}). A weekly drop this big "
                                    + ("happened once" if k == 1 else "has not happened")
                                    + f" in the previous {n} weeks, so it is not noise.",
                          "ask": f"why did {word} drop {ask_where} last week"})
        return items

    def attention(self):
        """Ranked call-outs: the first thing Divya reads."""
        items = []
        lm, lq = self.lm, self.lq
        items += self.unusual_moves()
        # The shortfall is company-wide, not a site problem: say so with the numbers that prove it.
        months = [x["value"] for x in self.q("case_fill", "month")["rows"]]
        whs = [x["value"] for x in self.q("case_fill", "warehouse", lm)["rows"]]
        reasons = self.q("short_cases", "reason", lm)["rows"]
        tot_short = sum(r["value"] for r in reasons) or 1
        shares = sorted(r["value"] / tot_short for r in reasons)
        if months and whs:
            items.append({"severity": "high", "area": "Service",
                          "headline": f"Fill is stuck at {min(months):.1%}-{max(months):.1%} and every order line ships short",
                          "impact": f"{tot_short:,.0f}", "impact_note": f"cases short in {lm.label}", "kind": "systemic",
                          "spark": {**self._month_spark("case_fill", "monthly; dashed line is 100%"), "ymin": 0.7, "ymax": 1.0,
                                    "ref": 1.0, "ref_label": "100%"},
                          "fill": self.v("case_fill", lm),
                          "detail": f"Case fill has stayed between {min(months) * 100:.1f}% and {max(months) * 100:.1f}% "
                                    f"every month for {len(months)} months, and all warehouses are within "
                                    f"{(max(whs) - min(whs)) * 100:.1f} pts of each other in {lm.label}. The "
                                    f"{tot_short:,.0f} cases short split evenly across {len(reasons)} reasons "
                                    f"({shares[0]:.0%}-{shares[-1]:.0%} each). This is how orders are promised and "
                                    f"allocated, not one bad site. Strict OTIF is 0%.",
                          "ask": "why did fill rate drop last month"})
        nr = self.q("chilled_non_reefer", None, lm)
        if nr["total"]:
            reefer, routes = self.con.execute("SELECT sum(is_reefer), count(*) FROM dim_route").fetchone()
            items.append({"severity": "high", "area": "Cold chain",
                          "headline": f"{nr['total']['display']} of chilled loads went on non-reefer routes in {lm.label}",
                          "impact": f"{nr['total']['value'] * 100:.0f}%", "impact_note": "chilled loads, no reefer",
                          "kind": "cold", "share": nr["total"]["value"],
                          "spark": self._month_spark("chilled_non_reefer", "monthly"),
                          "detail": f"Only {reefer} of {routes} routes are reefer. The two temperature sources disagree: "
                                    f"the vendor flag records {M.fmt(self.v('excursions', lm), 'per100')} excursions per "
                                    f"100 chilled deliveries, the sensor (> {config.CHILLED_MAX_C:g} C) "
                                    f"{M.fmt(self.v('sensor_breaches', lm), 'per100')}. Which one is right is a question "
                                    "for the telematics vendor.",
                          "ask": "chilled loads on non-reefer routes by warehouse last month"})
        has_freight = self.con.execute("SELECT count(*) FROM f_freight").fetchone()[0] > 0
        if has_freight:
            fp = self.q("freight_per_case", "warehouse", lq, "worst", 1)
            # only an alert if the worst warehouse is materially above average, not 5% above
            if fp["rows"] and fp["total"] and fp["rows"][0]["value"] >= 1.15 * fp["total"]["value"]:
                x = fp["rows"][0]
                disp = self.v("freight_disputed", lq)
                tc = self.con.execute("""SELECT sum(temperature_controlled AND NOT carrier_reefer_capable)*1.0 /
                                         sum(temperature_controlled) FROM f_freight WHERE service_date BETWEEN ? AND ?""",
                                      (lq.start.isoformat(), lq.end.isoformat())).fetchone()[0] or 0
                items.append({"severity": "medium", "area": "Money",
                              "headline": f"{x['label']} costs {x['display']} freight per case in {lq.label} "
                                          f"vs {fp['total']['display']} {self.scope_word}",
                              "impact": f"\u20b9{x['value']:,.0f}", "impact_note": f"per case vs \u20b9{fp['total']['value']:,.0f}",
                              "kind": "freight",
                              "spark": {"type": "bars", "fmt": "inr_case", "caption": "by warehouse; dashed line is average",
                                        "labels": [r["label"].split()[0] for r in self.q("freight_per_case", "warehouse", lq, "worst")["rows"]],
                                        "values": [r["value"] for r in self.q("freight_per_case", "warehouse", lq, "worst")["rows"]],
                                        "highlight": "first", "ref": fp["total"]["value"]},

                              "detail": f"Disputed invoices are {M.fmt(disp, 'pct')} of freight value; {tc:.0%} of "
                                        "temperature-controlled billing comes from carriers that are not reefer-capable.",
                              "ask": "Freight cost per delivered case by warehouse last quarter"})
        rf, rp = ("AND region_id = ?", [self.f["region"]]) if self.f else ("", [])
        cn = self.con.execute(f"SELECT count(*), sum(value) FROM f_return WHERE on_cancelled_order=1 AND counted=1 {rf}", rp).fetchone()
        if cn[0]:
            items.append({"severity": "medium", "area": "Money",
                          "headline": f"{M.inr(cn[1])} of credit notes raised against cancelled orders",
                          "impact": M.inr(cn[1]), "impact_note": "credited, nothing delivered", "kind": "credit",
                          "detail": f"{cn[0]:,} approved or pending notes where nothing was delivered. Check before paying out.",
                          "ask": "credit notes on cancelled orders by category"})
        pr = self.con.execute(f"SELECT count(*), sum(above_mrp), sum(below_trade) FROM f_price WHERE product_id IS NOT NULL {rf}", rp).fetchone()
        if pr[0]:
            items.append({"severity": "medium", "area": "Price",
                          "headline": f"{pr[1]:,} shelf listings above our MRP; {pr[2]:,} below our own trade price",
                          "impact": f"{pr[1]:,}", "impact_note": "shelf prices above MRP", "kind": "price",
                          "spark": self._gap_histogram(rf, rp),
                          "detail": "Above MRP is a compliance issue for the retailer; below trade price suggests diversion or "
                                    "a funded promotion we can't see.",
                          "ask": "listings above mrp by retailer"})
        dc = self.q("discontinued", None, lm)
        if dc["total"] and dc["total"]["value"]:
            items.append({"severity": "low", "area": "Master data",
                          "headline": f"{dc['total']['display']} orders in {lm.label} included discontinued SKUs",
                          "impact": dc["total"]["display"], "impact_note": f"orders, {lm.label}", "kind": "master",
                          "spark": self._month_spark("discontinued", "monthly", fmt="count"),
                          "detail": "Order capture is not blocking discontinued SKUs (all three source systems).",
                          "ask": "Which outlets ordered a discontinued SKU after its discontinuation date?"})
        return items


def _delta(cur, base, m):
    if cur is None or base is None:
        return None
    d = cur - base
    if m.fmt in ("pct", "pct_signed") and abs(d) < 0.00005:
        return {"text": "no change", "good": None}
    good = (d > 0) == (m.better == "high") if d else None
    if m.fmt in ("pct", "pct_signed"):
        txt = f"{d * 100:+.{1 if abs(d) >= 0.001 else 2}f} pts"
    elif m.fmt == "per100":
        txt = f"{d:+.2f}"
    elif m.fmt == "inr_per_case":
        txt = f"{'+' if d >= 0 else '-'}₹{abs(d):,.1f}"
    else:
        txt = f"{d:+,.1f}"
    return {"text": txt, "good": good}
