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
        return {
            "header": self.header(),
            "board": self.board_strip(),
            "attention": self.attention(),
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
            tiles.append({"metric": key, "label": m.label, "value": M.fmt(cur, m.fmt), "raw": cur,
                          "vs_ly": _delta(cur, a, m), "vs_prev": _delta(cur, b, m), "better": m.better,
                          "definition": m.definition, "caveat": m.caveat})
        nex = _safe(lambda: self.q("near_expiry_value", None, q1))
        tiles.append({"metric": "near_expiry_value", "label": "Near-expiry stock (end of quarter)",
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
            out["tables"].append({"title": f"Worst {M.DIM_LABEL[dim].lower()}s by case fill",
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

    def attention(self):
        """Ranked call-outs: the first thing Divya reads."""
        items = []
        lm, lq = self.lm, self.lq
        wh = self.q("case_fill", "warehouse", lm, "worst", 1)
        if wh["rows"]:
            x, tot = wh["rows"][0], wh["total"]
            prev = self.v("case_fill", lm.previous(), {"warehouse": x["key"]})
            items.append({"severity": "high", "area": "Service",
                          "headline": f"{x['label']} has the lowest case fill in {lm.label}: {x['display']}",
                          "detail": f"{self.scope_word.capitalize()}: {tot['display']}; this warehouse was "
                                    f"{M.fmt(prev, 'pct')} the month before.",
                          "ask": f"Why did fill rate drop at {x['label'].split()[0]} last month?"})
        sr = self.q("short_cases", "reason", lm, "worst", 2)
        if sr["rows"]:
            tot_short = sum(r["value"] for r in self.q("short_cases", "reason", lm)["rows"]) or 1
            items.append({"severity": "high", "area": "Service",
                          "headline": f"Every order line is short-shipped; {sr['rows'][0]['label']} is the largest cause",
                          "detail": f"{sr['rows'][0]['label']} {sr['rows'][0]['value'] / tot_short:.0%} and {sr['rows'][1]['label']} "
                                    f"{sr['rows'][1]['value'] / tot_short:.0%} of {tot_short:,.0f} cases short in {lm.label}. "
                                    "Strict OTIF is 0%; OTIF shown uses a 95% in-full tolerance.",
                          "ask": "short cases by reason last month"})
        nr = self.q("chilled_non_reefer", None, lm)
        if nr["total"]:
            reefer, routes = self.con.execute("SELECT sum(is_reefer), count(*) FROM dim_route").fetchone()
            items.append({"severity": "high", "area": "Cold chain",
                          "headline": f"{nr['total']['display']} of chilled loads went on non-reefer routes in {lm.label}",
                          "detail": f"Only {reefer} of {routes} routes are reefer. Excursion flags under-report this risk: "
                                    "the vendor flag does not track the temperature sensor.",
                          "ask": "chilled loads on non-reefer routes by warehouse last month"})
        has_freight = self.con.execute("SELECT count(*) FROM f_freight").fetchone()[0] > 0
        if has_freight:
            fp = self.q("freight_per_case", "warehouse", lq, "worst", 1)
            if fp["rows"]:
                x = fp["rows"][0]
                disp = self.v("freight_disputed", lq)
                tc = self.con.execute("""SELECT sum(temperature_controlled AND NOT carrier_reefer_capable)*1.0 /
                                         sum(temperature_controlled) FROM f_freight WHERE service_date BETWEEN ? AND ?""",
                                      (lq.start.isoformat(), lq.end.isoformat())).fetchone()[0] or 0
                items.append({"severity": "medium", "area": "Money",
                              "headline": f"{x['label']} costs {x['display']} freight per case in {lq.label} "
                                          f"vs {fp['total']['display']} {self.scope_word}",
                              "detail": f"Disputed invoices are {M.fmt(disp, 'pct')} of freight value; {tc:.0%} of "
                                        "temperature-controlled billing comes from carriers that are not reefer-capable.",
                              "ask": "Freight cost per delivered case by warehouse last quarter"})
        rf, rp = ("AND region_id = ?", [self.f["region"]]) if self.f else ("", [])
        cn = self.con.execute(f"SELECT count(*), sum(value) FROM f_return WHERE on_cancelled_order=1 AND counted=1 {rf}", rp).fetchone()
        if cn[0]:
            items.append({"severity": "medium", "area": "Money",
                          "headline": f"{M.inr(cn[1])} of credit notes raised against cancelled orders",
                          "detail": f"{cn[0]:,} approved or pending notes where nothing was delivered. Check before paying out.",
                          "ask": "returns by status"})
        pr = self.con.execute(f"SELECT count(*), sum(above_mrp), sum(below_trade) FROM f_price WHERE product_id IS NOT NULL {rf}", rp).fetchone()
        if pr[0]:
            items.append({"severity": "medium", "area": "Price",
                          "headline": f"{pr[1]:,} shelf listings above our MRP; {pr[2]:,} below our own trade price",
                          "detail": "Above MRP is a compliance issue for the retailer; below trade price suggests diversion or "
                                    "a funded promotion we can't see.",
                          "ask": "listings above mrp by retailer"})
        dc = self.q("discontinued", None, lm)
        if dc["total"] and dc["total"]["value"]:
            items.append({"severity": "low", "area": "Master data",
                          "headline": f"{dc['total']['display']} orders in {lm.label} included discontinued SKUs",
                          "detail": "Order capture is not blocking discontinued SKUs (all three source systems).",
                          "ask": "Which outlets ordered a discontinued SKU after its discontinuation date?"})
        return items


def _delta(cur, base, m):
    if cur is None or base is None:
        return None
    d = cur - base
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
