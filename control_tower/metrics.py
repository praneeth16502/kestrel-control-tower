"""Governed metric definitions and the one query engine every view uses.

The dashboard and the ask box both call `query()`. A metric is defined once
here, in words and in SQL, so "four people, four numbers" cannot reappear
inside the tool (NOTES.md section 1).
"""
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from . import config
from .build import fy_label_sql

# ---------------------------------------------------------------- dimensions
# For each fact: dimension -> SQL expression yielding the grouping key.
WEEK = "date({d}, '-' || ((CAST(strftime('%w',{d}) AS INTEGER)+6)%7) || ' days')"
DIMS = {
    "f_line": {"region": "f.region_id", "warehouse": "f.warehouse_id", "route": "f.route_id",
               "outlet": "f.outlet_id", "category": "f.category", "channel": "f.channel",
               "month": "f.month", "week": WEEK.format(d="f.commit_date"), "quarter": "f.fy_quarter",
               "reason": "f.short_reason", "sku": "f.product_id", "city": "f.city",
               "source": "f.source_system", "wh_region": "f.wh_region_id", "cancel_reason": "f.cancel_code"},
    "f_order": {"region": "f.region_id", "warehouse": "f.warehouse_id", "route": "f.route_id",
                "outlet": "f.outlet_id", "channel": "f.channel", "month": "f.month",
                "week": WEEK.format(d="f.commit_date"), "quarter": "f.fy_quarter"},
    "f_delivery": {"region": "f.region_id", "warehouse": "f.warehouse_id", "route": "f.route_id",
                   "outlet": "f.outlet_id", "channel": "f.channel", "month": "f.month",
                   "week": WEEK.format(d="f.commit_date"), "quarter": "f.fy_quarter",
                   "reason": "f.failure_reason", "vendor": "f.vendor"},
    "f_return": {"region": "f.region_id", "warehouse": "f.warehouse_id", "route": "f.route_id",
                 "outlet": "f.outlet_id", "category": "f.category", "channel": "f.channel",
                 "month": "f.month", "week": WEEK.format(d="f.return_date"), "quarter": "f.fy_quarter",
                 "reason": "f.reason", "sku": "f.product_id", "status": "f.status",
                 "disposition": "f.disposition"},
    "f_inventory": {"warehouse": "f.warehouse_id", "region": "f.region_id", "category": "f.category",
                    "sku": "f.product_id", "month": "substr(f.snapshot_date,1,7)"},  # stock is a level, not a flow
    "f_freight": {"warehouse": "f.warehouse_id", "region": "f.region_id", "carrier": "f.carrier_name",
                  "month": "f.month", "status": "f.status", "quarter": fy_label_sql("f.service_date")},
    "f_price": {"city": "f.city", "region": "f.region_id", "category": "f.category",
                "retailer": "f.retailer", "sku": "f.product_id", "variant": "f.variant"},
}
DATE_COL = {"f_line": "f.commit_date", "f_order": "f.commit_date", "f_delivery": "f.commit_date",
            "f_return": "f.return_date", "f_inventory": "f.snapshot_date", "f_freight": "f.service_date",
            "f_price": None}
DIM_LABEL = {"region": "Region", "warehouse": "Warehouse", "route": "Route", "outlet": "Outlet",
             "category": "Category", "channel": "Channel", "month": "Month", "week": "Week starting",
             "quarter": "FY quarter", "reason": "Reason", "sku": "SKU", "city": "City", "carrier": "Carrier",
             "retailer": "Retailer", "status": "Status", "disposition": "Disposition", "vendor": "Telematics vendor",
             "source": "Source system", "variant": "Listing variant", "wh_region": "Warehouse region",
             "cancel_reason": "Cancellation reason"}


@dataclass
class Metric:
    key: str
    label: str
    fact: str
    num: str
    den: Optional[str]
    fmt: str                       # pct | inr | inr_per_case | per100 | count | cases
    better: str                    # "high" or "low"
    definition: str
    where: str = "1=1"
    volume: str = "count(*)"
    volume_unit: str = "rows"
    synonyms: tuple = ()
    agg: str = "ratio"             # ratio | median
    composite: Optional[tuple] = None   # (num_metric_key, den_metric_key, scale)
    dims: Optional[tuple] = None   # restrict supported dimensions
    caveat: str = ""


def _m(**kw):
    return Metric(**kw)


METRICS = {m.key: m for m in [
    _m(key="case_fill", label="Case fill rate", fact="f_line", num="sum(f.del_cases)", den="sum(f.ord_cases)",
       where="f.in_fill=1", fmt="pct", better="high", volume="sum(f.ord_cases)", volume_unit="cases ordered",
       synonyms=("case fill", "fill rate", "fill", "service level", "service"),
       definition="Delivered cases / ordered cases. EACH lines converted with the case pack captured at order. "
                  "Population: delivered and part-delivered orders plus orders cancelled for no stock; "
                  "excludes OPEN orders, other cancellations, test and deleted outlets. Dated by requested delivery date."),
    _m(key="each_fill", label="Each (unit) fill rate", fact="f_line", num="sum(f.del_each)", den="sum(f.ord_each)",
       where="f.in_fill=1", fmt="pct", better="high", volume="sum(f.ord_cases)", volume_unit="cases ordered",
       synonyms=("each fill", "unit fill", "fill in eaches", "fill rate in eaches", "eaches", "units"),
       definition="Delivered consumer units / ordered consumer units, same population as case fill. "
                  "This is the measure modern trade customers penalise on."),
    _m(key="otif", label="OTIF", fact="f_order", num="sum(f.otif)", den="count(*)", fmt="pct", better="high",
       volume="sum(f.ord_cases)", volume_unit="cases ordered",
       synonyms=("otif", "on time in full", "on-time-in-full"),
       definition=f"Orders delivered on time (delay <= {config.ON_TIME_TOLERANCE_MIN} min, early counts) AND in full "
                  f"(order case fill >= {config.IN_FULL_MIN_FILL:.0%}) / orders due. Orders cancelled for no stock count as failures.",
       caveat="No order line in the data is ever delivered 100% in full, so strict OTIF is 0%; this uses a 95% in-full tolerance."),
    _m(key="otif_on_time", label="On time (OTIF basis)", fact="f_order", num="sum(f.on_time)", den="count(*)",
       fmt="pct", better="high", volume="sum(f.ord_cases)", volume_unit="cases ordered",
       definition="Orders delivered within the on-time tolerance / orders due (no-stock cancellations count as late)."),
    _m(key="otif_at_90", label="OTIF if in-full were 90%", fact="f_order",
       num="sum(f.on_time * (CASE WHEN f.fill >= 0.9 - 1e-9 THEN 1 ELSE 0 END))", den="count(*)", fmt="pct",
       better="high", volume="sum(f.ord_cases)", volume_unit="cases ordered",
       definition="Sensitivity only: OTIF with a 90% in-full tolerance instead of 95%."),
    _m(key="in_full", label="In-full rate", fact="f_order", num="sum(f.in_full)", den="count(*)", fmt="pct",
       better="high", volume="sum(f.ord_cases)", volume_unit="cases ordered", synonyms=("in full", "in-full"),
       definition=f"Orders with case fill >= {config.IN_FULL_MIN_FILL:.0%} / orders due."),
    _m(key="on_time", label="On-time delivery", fact="f_delivery", num="sum(f.on_time)", den="count(*)", fmt="pct",
       better="high", volume_unit="deliveries", synonyms=("on time", "on-time", "punctuality"),
       definition=f"Deliveries with delay_minutes <= {config.ON_TIME_TOLERANCE_MIN} / deliveries. "
                  "Arrival timestamps are not used (they contradict delay_minutes)."),
    _m(key="late_2h", label="Share of deliveries > 2h late", fact="f_delivery", num="sum(f.late_2h)", den="count(*)",
       fmt="pct", better="low", volume_unit="deliveries",
       synonyms=("two hours late", "2 hours late", "2h late", "more than two hours", "late"),
       definition=f"Deliveries with delay_minutes > {config.LATE_THRESHOLD_MIN} / deliveries."),
    _m(key="avg_delay", label="Average delay (minutes)", fact="f_delivery", num="sum(f.delay_minutes)", den="count(*)",
       fmt="minutes", better="low", volume_unit="deliveries", synonyms=("delay", "average delay", "how late"),
       definition="Mean signed delay_minutes (negative = early)."),
    _m(key="excursions", label="Temperature excursions per 100 chilled deliveries", fact="f_delivery",
       num="100.0*sum(f.excursion)", den="count(*)", where="f.chilled_load=1", fmt="per100", better="low",
       volume_unit="chilled deliveries",
       synonyms=("excursion", "temperature", "temp breach", "reefer breach", "cold chain breach"),
       definition="Deliveries flagged by telematics as breaching the reefer band, per 100 deliveries "
                  "that carried at least one chilled or frozen SKU.",
       caveat="The vendor flag does not track max_temp_celsius; the sensor-derived rate is shown on the cold chain panel."),
    _m(key="sensor_breaches", label="Sensor-derived breaches per 100 chilled deliveries", fact="f_delivery",
       num="100.0*sum(f.sensor_breach)", den="count(*)", where="f.chilled_load=1", fmt="per100", better="low",
       volume_unit="chilled deliveries", synonyms=("sensor", "max temp", "max temperature"),
       definition=f"Chilled deliveries whose max_temp_celsius exceeded {config.CHILLED_MAX_C} C, per 100."),
    _m(key="chilled_non_reefer", label="Chilled loads on non-reefer routes", fact="f_delivery",
       num="sum(1-f.reefer_route)", den="count(*)", where="f.chilled_load=1", fmt="pct", better="low",
       volume_unit="chilled deliveries", synonyms=("non reefer", "non-reefer", "without reefer"),
       definition="Share of deliveries carrying chilled/frozen SKUs that ran on a route not marked is_reefer."),
    _m(key="returns_value", label="Returns / credit note value", fact="f_return", num="sum(f.value)", den=None,
       where="f.counted=1", fmt="inr", better="low", volume="count(*)", volume_unit="credit notes",
       synonyms=("returns", "credit notes", "credit note", "returns value", "value of returns"),
       definition="Credit note value for APPROVED and PENDING notes, dated by return date. REJECTED notes excluded."),
    _m(key="cold_chain_returns", label="Cold-chain breach returns (RT06)", fact="f_return", num="sum(f.value)", den=None,
       where="f.counted=1 AND f.reason='RT06_COLD_CHAIN_BREACH'", fmt="inr", better="low", volume_unit="credit notes",
       synonyms=("cold chain returns", "rt06", "returns caused by cold chain", "cold chain failure"),
       definition="Credit notes with reason RT06 cold chain breach (approved + pending)."),
    _m(key="dispatch_value", label="Dispatch value", fact="f_line", num="sum(f.del_value)", den=None,
       where="f.in_fill=1", fmt="inr", better="high", volume="sum(f.ord_cases)", volume_unit="cases ordered",
       synonyms=("dispatch value", "sales", "revenue", "value delivered", "by value"),
       definition="Delivered quantity x line net price (line_value pro-rated by delivered/ordered)."),
    _m(key="delivered_cases", label="Delivered cases", fact="f_line", num="sum(f.del_cases)", den=None,
       where="f.in_fill=1", fmt="cases", better="high", volume="sum(f.ord_cases)", volume_unit="cases ordered",
       synonyms=("cases delivered", "volume"), definition="Delivered quantity in cases."),
    _m(key="short_cases", label="Cases short", fact="f_line", num="sum(f.short_cases)", den=None,
       where="f.in_fill=1", fmt="cases", better="low", volume="sum(f.ord_cases)", volume_unit="cases ordered",
       synonyms=("short", "shortfall", "cases short"), definition="Ordered minus delivered cases."),
    _m(key="returns_pct", label="Returns as % of dispatch value", fact="f_return", num=None, den=None,
       fmt="pct", better="low", composite=("returns_value", "dispatch_value", 1.0),
       dims=("region", "warehouse", "route", "outlet", "category", "channel", "month", "quarter", "sku"),
       synonyms=("returns %", "returns percent", "returns as a percentage", "credit notes as a percentage",
                 "returns rate", "return rate", "% of dispatch"),
       definition="Counted credit note value / dispatch value in the same period and slice."),
    _m(key="near_expiry_value", label="Near-expiry stock value", fact="f_inventory", num="sum(f.value_on_hand)",
       den=None, where=f"f.near_expiry=1", fmt="inr", better="low", volume="sum(f.on_hand_cases)",
       volume_unit="cases on hand", synonyms=("near expiry", "near-expiry", "expiring", "expiry"),
       definition=f"On-hand cases with <= {config.NEAR_EXPIRY_DAYS} days to batch expiry at the latest weekly "
                  "snapshot in the period, valued at current list price.",
       caveat="Batch expiry is longer than the SKU's whole shelf life on 28% of snapshot rows; treat short-life SKUs with care."),
    _m(key="freight_total", label="Freight cost", fact="f_freight", num="sum(f.total_inr)", den=None, fmt="inr",
       better="low", volume_unit="invoices", synonyms=("freight cost", "freight spend", "freight bill", "carrier cost", "freight", "transport cost",
                 "logistics cost", "costs us"),
       definition="Carrier invoice amount + fuel surcharge + detention, paise converted to rupees, dated by service date. "
                  "All statuses (paid, pending, disputed)."),
    _m(key="freight_disputed", label="Disputed freight share", fact="f_freight",
       num="sum(CASE WHEN f.status='DISPUTED' THEN f.total_inr ELSE 0 END)", den="sum(f.total_inr)", fmt="pct",
       better="low", volume_unit="invoices", synonyms=("disputed", "dispute"),
       definition="Value of DISPUTED invoices / all invoice value."),
    _m(key="freight_per_case", label="Freight cost per delivered case", fact="f_freight", num=None, den=None,
       fmt="inr_per_case", better="low", composite=("freight_total", "delivered_cases_wh", 1.0),
       dims=("warehouse", "region", "month", "quarter"),
       synonyms=("freight per case", "freight cost per case", "cost per case", "freight cost per delivered case",
                 "per delivered case"),
       definition="Freight cost (by invoice warehouse and service date) / delivered cases shipped from that "
                  "warehouse in the same period. Only computable by warehouse, region of warehouse, and time.",
       caveat="Invoices carry no delivery or order key, and 88% name a warehouse that does not own the billed "
              "route, so per-route and per-carrier cost per case is not attributable."),
    _m(key="delivered_cases_wh", label="Delivered cases (by serving warehouse)", fact="f_line", num="sum(f.del_cases)",
       den=None, where="f.in_fill=1", fmt="cases", better="high", volume="sum(f.del_cases)",
       volume_unit="cases delivered", definition="Delivered cases by serving warehouse."),
    _m(key="price_gap", label="Shelf price vs our MRP (median gap)", fact="f_price", num="f.gap_pct", den=None,
       agg="median", where="f.in_stock=1 AND f.product_id IS NOT NULL", fmt="pct_signed", better="high",
       volume_unit="listings", synonyms=("price gap", "price position", "competitor price", "shelf price",
                                         "vs mrp", "against mrp", "price", "prices", "below mrp", "under mrp",
                                         "discounting", "discount on shelf", "cheaper"),
       definition="Median of (retailer shelf price - Kestrel MRP) / Kestrel MRP over in-stock listings matched "
                  "to a Kestrel SKU, latest scrape. Negative = retailers sell below our MRP."),
    _m(key="above_mrp", label="Listings priced above MRP", fact="f_price", num="sum(f.above_mrp)", den="count(*)",
       where="f.product_id IS NOT NULL", fmt="pct", better="low", volume_unit="listings",
       synonyms=("above mrp", "over mrp", "more than mrp"),
       definition="Share of matched listings where the shelf price exceeds Kestrel's MRP."),
    _m(key="below_trade", label="Listings below our trade price", fact="f_price", num="sum(f.below_trade)",
       den="count(*)", where="f.product_id IS NOT NULL", fmt="pct", better="low", volume_unit="listings",
       synonyms=("below trade", "below list price", "below our price"),
       definition="Share of matched listings priced below Kestrel's list (trade) price."),
    _m(key="discontinued", label="Orders of discontinued SKUs after discontinuation", fact="f_line",
       num="count(DISTINCT f.order_id)", den=None, where="f.after_discontinued=1", fmt="count", better="low",
       volume="count(*)", volume_unit="order lines",
       synonyms=("discontinued",), definition="Orders containing a SKU ordered after its discontinued_date."),
    _m(key="returns_on_cancelled", label="Credit notes on cancelled orders", fact="f_return", num="sum(f.value)",
       den=None, where="f.counted=1 AND f.on_cancelled_order=1", fmt="inr", better="low", volume_unit="credit notes",
       synonyms=("credit notes on cancelled orders", "credit notes against cancelled", "returns on cancelled orders",
                 "credit notes on cancelled"),
       definition="Approved or pending credit notes raised on orders that were CANCELLED, i.e. nothing was delivered."),
    # ---- counts, used when a question asks "how many" (the rate metric stays the governed headline)
    _m(key="late_count", label="Deliveries > 2h late", fact="f_delivery", num="sum(f.late_2h)", den=None,
       fmt="count", better="low", volume_unit="deliveries",
       definition=f"Count of deliveries with delay_minutes > {config.LATE_THRESHOLD_MIN}."),
    _m(key="excursion_count", label="Temperature excursions (count)", fact="f_delivery", num="sum(f.excursion)",
       den=None, where="f.chilled_load=1", fmt="count", better="low", volume_unit="chilled deliveries",
       definition="Count of chilled deliveries flagged by telematics as breaching the reefer band."),
    _m(key="credit_note_count", label="Credit notes (count)", fact="f_return", num="count(*)", den=None,
       fmt="count", better="low", volume_unit="credit notes",
       definition="Number of credit notes, any status unless a status is named."),
    _m(key="returns_value_any", label="Credit note value (any status)", fact="f_return", num="sum(f.value)", den=None,
       fmt="inr", better="low", volume_unit="credit notes",
       definition="Credit note value including REJECTED notes; used only when a question names a status."),
    _m(key="cancelled_orders", label="Cancelled orders", fact="f_line", num="count(DISTINCT f.order_id)", den=None,
       where="f.order_status='CANCELLED'", fmt="count", better="low", volume="count(*)", volume_unit="order lines",
       synonyms=("cancelled", "canceled", "cancellation", "cancellations"),
       definition="Orders with status CANCELLED (test and deleted outlets excluded). Reasons: CR01 credit, "
                  "CR02 outlet closed, CR03 no stock (counted as a service failure in fill rate), CR04 duplicate."),
]}
# Freight per case divides by cases from the *serving warehouse's* region, not the outlet's.
COMPOSITE_DIM_OVERRIDE = {("delivered_cases_wh", "region"): "wh_region"}

MIN_VOLUME = {  # rankings ignore tiny populations
    "cases ordered": config.MIN_CASES_FOR_RANKING,
    "deliveries": {"outlet": 10, "route": 30, "warehouse": 100, "region": 100},
    "chilled deliveries": {"outlet": 10, "route": 30, "warehouse": 100, "region": 100},
}


@dataclass
class Query:
    metric: str
    by: Optional[str] = None
    filters: dict = field(default_factory=dict)
    period: object = None            # periods.Period or None (all data)
    order: Optional[str] = None      # "worst" | "best" | "value_desc" | "key"
    limit: Optional[int] = None
    having: Optional[tuple] = None   # (">", 0.1)
    rankable_only: bool = True


class Engine:
    def __init__(self, con):
        self.con = con
        self._labels = {}
        self._load_labels()

    def _load_labels(self):
        c = self.con
        self._labels["region"] = {r[0]: r[1] for r in c.execute("SELECT region_id, region_name FROM dim_region")}
        self._labels["wh_region"] = self._labels["region"]
        self._labels["warehouse"] = {r[0]: f"{r[1]} {r[2]}" for r in
                                     c.execute("SELECT warehouse_id, warehouse_code, warehouse_name FROM dim_warehouse")}
        self._labels["route"] = {r[0]: r[1] for r in c.execute("SELECT route_id, route_code FROM dim_route")}
        self._labels["outlet"] = {r[0]: f"{r[1]} {r[2]} ({r[3]})" for r in
                                  c.execute("SELECT outlet_id, outlet_code, outlet_name, city FROM dim_outlet")}
        self._labels["sku"] = {r[0]: f"{r[1]} {r[2]}" for r in
                               c.execute("SELECT product_id, sku_code, product_name FROM dim_product")}
        self.region_ids = {v.lower(): k for k, v in self._labels["region"].items()}

    def label(self, dim, key):
        if key is None:
            return "(none)"
        if dim == "month" and isinstance(key, str) and len(key) == 7:
            return date(int(key[:4]), int(key[5:]), 1).strftime("%b %Y")
        if dim == "week" and isinstance(key, str) and len(key) == 10:
            return "w/c " + date.fromisoformat(key).strftime("%d %b %Y")
        return self._labels.get(dim, {}).get(key, str(key))

    # -- filters are applied by dimension name, so the same filter works across facts
    def _where(self, m, fact, q, params):
        clauses = [m.where]
        dc = DATE_COL[fact]
        if q.period is not None and dc:
            if fact == "f_inventory":  # stock is a level: use the latest snapshot inside the period
                clauses.append(f"f.snapshot_date = (SELECT max(snapshot_date) FROM f_inventory "
                               f"WHERE snapshot_date BETWEEN ? AND ?)")
            else:
                clauses.append(f"{dc} BETWEEN ? AND ?")
            params += [q.period.start.isoformat(), q.period.end.isoformat()]
        elif fact == "f_inventory":
            clauses.append("f.snapshot_date = (SELECT max(snapshot_date) FROM f_inventory)")
        for dim, val in q.filters.items():
            expr = DIMS[fact].get(dim)
            if expr is None:
                raise UnsupportedQuery(f"{m.label} can't be filtered by {DIM_LABEL.get(dim, dim)}")
            vals = val if isinstance(val, (list, tuple)) else [val]
            clauses.append(f"{expr} IN ({','.join('?' * len(vals))})")
            params += list(vals)
        if q.by == "outlet" and q.rankable_only and q.order in ("worst", "best") and fact in ("f_line", "f_order", "f_delivery", "f_return"):
            clauses.append("f.outlet_id IN (SELECT outlet_id FROM dim_outlet WHERE rankable=1)")
        return " AND ".join(clauses)

    def _simple(self, m, q):
        fact = m.fact
        if q.by and q.by not in DIMS[fact]:
            raise UnsupportedQuery(f"{m.label} can't be broken down by {DIM_LABEL.get(q.by, q.by)}")
        params = []
        where = self._where(m, fact, q, params)
        key = DIMS[fact][q.by] if q.by else "'all'"
        if m.agg == "median":
            sql = (f"WITH x AS (SELECT {key} AS k, {m.num} AS v, row_number() OVER (PARTITION BY {key} ORDER BY {m.num}) rn, "
                   f"count(*) OVER (PARTITION BY {key}) n FROM {fact} f WHERE {where}) "
                   f"SELECT k, avg(v) AS num, NULL AS den, max(n) AS vol FROM x WHERE rn IN ((n+1)/2, (n+2)/2) GROUP BY k")
        else:
            sql = (f"SELECT {key} AS k, {m.num} AS num, {m.den or 'NULL'} AS den, {m.volume} AS vol "
                   f"FROM {fact} f WHERE {where} GROUP BY k")
        rows = []
        for r in self.con.execute(sql, params):
            num, den = r["num"], r["den"]
            if m.den and not den:
                continue
            val = (num / den) if m.den else num
            rows.append({"key": r["k"], "num": num, "den": den, "value": val, "volume": r["vol"]})
        return rows, sql, params

    def _composite(self, m, q):
        nk, dk, scale = m.composite
        if q.by and m.dims and q.by not in m.dims:
            raise UnsupportedQuery(f"{m.label} can't be broken down by {DIM_LABEL.get(q.by, q.by)}. "
                                   + (m.caveat or ""))
        out = {}
        sqls = []
        for part, mk in (("num", nk), ("den", dk)):
            sub = METRICS[mk]
            by = COMPOSITE_DIM_OVERRIDE.get((mk, q.by), q.by)
            filters = {COMPOSITE_DIM_OVERRIDE.get((mk, d), d): v for d, v in q.filters.items()}
            sq = Query(sub.key, by=by, filters=filters, period=q.period, order=q.order,
                       rankable_only=q.rankable_only)
            rows, sql, _ = self._simple(sub, sq)
            sqls.append(sql)
            for r in rows:
                out.setdefault(r["key"], {})[part] = r["num"]
                if part == "den":
                    out[r["key"]]["vol"] = r["volume"]
        rows = []
        for k, v in out.items():
            if not v.get("den"):
                continue
            n = v.get("num") or 0.0
            rows.append({"key": k, "num": n, "den": v["den"], "value": scale * n / v["den"], "volume": v.get("vol")})
        return rows, " ;\n".join(sqls), []

    def query(self, q):
        m = METRICS[q.metric]
        rows, sql, params = (self._composite if m.composite else self._simple)(m, q)
        total_rows, _, _ = (self._composite if m.composite else self._simple)(
            m, Query(q.metric, None, q.filters, q.period))
        total = total_rows[0] if total_rows else None
        # rankings ignore tiny populations
        unit = METRICS[m.composite[1]].volume_unit if m.composite else m.volume_unit
        floor = MIN_VOLUME.get(unit, {}).get(q.by, 0) if q.order in ("worst", "best") else 0
        if q.period is not None and floor and q.period.days() > 40:
            floor = floor * q.period.days() / 30.0
        dropped = [r for r in rows if (r["volume"] or 0) < floor]
        rows = [r for r in rows if (r["volume"] or 0) >= floor]
        if q.having:
            op, thr = q.having
            rows = [r for r in rows if (r["value"] > thr if op == ">" else r["value"] < thr)]
        if q.order in ("worst", "best"):
            asc = (m.better == "high") == (q.order == "worst")
            rows.sort(key=lambda r: (r["value"] is None, r["value"] if asc else -r["value"]))
        elif q.order == "value_desc":
            rows.sort(key=lambda r: -(r["value"] or 0))
        else:
            rows.sort(key=lambda r: (str(r["key"])))
        if q.limit:
            rows = rows[:q.limit]
        for r in rows:
            r["label"] = self.label(q.by, r["key"]) if q.by else "All"
            r["display"] = fmt(r["value"], m.fmt)
        return {"metric": m.key, "label": m.label, "fmt": m.fmt, "better": m.better, "definition": m.definition,
                "caveat": m.caveat, "by": q.by, "by_label": DIM_LABEL.get(q.by), "rows": rows,
                "total": total and {"value": total["value"], "display": fmt(total["value"], m.fmt),
                                    "num": total["num"], "den": total["den"], "volume": total["volume"]},
                "period": q.period.as_dict() if q.period else None, "filters": q.filters,
                "min_volume": floor, "dropped_small": len(dropped), "volume_unit": unit, "sql": sql}

    def value(self, metric, period=None, **filters):
        r = self.query(Query(metric, None, filters, period))
        return r["total"]["value"] if r["total"] else None


class UnsupportedQuery(Exception):
    pass


def fmt(v, kind):
    if v is None:
        return "n/a"
    if kind == "pct":
        d = 1 if abs(v) >= 0.01 or v == 0 else (2 if abs(v) >= 0.001 else 3)
        return f"{v * 100:.{d}f}%"
    if kind == "pct_signed":
        return f"{v * 100:+.1f}%"
    if kind == "per100":
        return f"{v:.2f}"
    if kind == "minutes":
        return f"{v:.0f} min"
    if kind == "inr":
        return inr(v)
    if kind == "inr_per_case":
        return f"₹{v:,.1f}"
    if kind in ("count", "cases"):
        return f"{v:,.0f}"
    return str(v)


def inr(v):
    """Indian units: lakh and crore."""
    a = abs(v)
    if a >= 1e7:
        s = f"₹{a / 1e7:,.2f} Cr"
    elif a >= 1e5:
        s = f"₹{a / 1e5:,.2f} L"
    else:
        s = f"₹{a:,.0f}"
    return ("-" if v < 0 else "") + s
