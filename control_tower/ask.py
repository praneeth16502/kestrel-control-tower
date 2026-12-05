"""Plain-English questions -> governed queries (NOTES.md D-13, D-14).

Deterministic by design. The parser maps a question onto {metric, breakdown,
period, filters, ranking, threshold}, runs it through the same Engine as the
dashboard, and always shows how it read the question. If it can't map a
question it says so, instead of guessing.
"""
import re
import statistics
from datetime import date

from . import metrics as M
from . import periods as P

NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "fifty": 50}
DIM_WORDS = [
    ("warehouse", r"warehouses?|dcs?|distribution cent(?:re|er)s?|depots?"),
    ("region", r"regions?"),
    ("route", r"routes?"),
    ("outlet", r"outlets?|stores?|customers?|accounts?|retailers? we serve"),
    ("category", r"categor(?:y|ies)"),
    ("channel", r"channels?"),
    ("carrier", r"carriers?|transporters?|logistics partners?"),
    ("city", r"cit(?:y|ies)"),
    ("sku", r"skus?|products?|items?"),
    ("retailer", r"retailers?"),
    ("reason", r"reasons?(?: codes?)?"),
    ("month", r"months?|monthly"),
    ("week", r"weeks?|weekly"),
    ("quarter", r"quarters?|quarterly"),
    ("vendor", r"telematics vendors?|vendors?"),
]
CHANNELS = {"general trade": "GT", r"\bgt\b": "GT", "modern trade": "MT", r"\bmt\b": "MT",
            "horeca": "HORECA", "e-?commerce": "ECOM_DARKSTORE", "dark ?stores?": "ECOM_DARKSTORE",
            r"\becom\b": "ECOM_DARKSTORE"}
CATEGORIES = ["Bakery", "Beverages", "Dairy", "Frozen", "Ready to Eat", "Sauces", "Snacks", "Staples"]
CITIES = {"mumbai": "Mumbai", "bengaluru": "Bengaluru", "bangalore": "Bengaluru", "chennai": "Chennai",
          "delhi": "Delhi", "pune": "Pune", "hyderabad": "Hyderabad", "kolkata": "Kolkata", "nagpur": "Nagpur",
          "gurugram": "Gurugram", "jaipur": "Jaipur", "kochi": "Kochi", "indore": "Indore", "surat": "Surat",
          "patna": "Patna", "raipur": "Raipur", "ludhiana": "Ludhiana", "guwahati": "Guwahati"}
SHORT_REASONS = {r"stock ?outs?|no stock|out of stock": "SH01_STOCKOUT", r"damage": "SH02_DAMAGE",
                 r"vehicle|capacity": "SH03_VEHICLE_CAP", r"expiry": "SH04_EXPIRY_RISK", r"refus": "SH05_CUSTOMER_REFUSED"}
RETURN_REASONS = {r"near[- ]?expiry|expir": "RT01_NEAR_EXPIRY", r"damage": "RT02_DAMAGE_TRANSIT",
                  r"wrong (?:sku|item|product)": "RT03_WRONG_SKU", r"quality": "RT04_QUALITY",
                  r"over-?supply|excess stock": "RT05_OVERSUPPLY", r"cold chain|temperature": "RT06_COLD_CHAIN_BREACH"}
CANCEL_REASONS = {r"credit": "CR01_CREDIT", r"closed|closure": "CR02_OUTLET_CLOSED",
                  r"stock ?outs?|no stock|out of stock": "CR03_NO_STOCK", r"duplicate": "CR04_DUPLICATE"}
HOW_MANY = {"late_2h": "late_count", "excursions": "excursion_count", "sensor_breaches": "excursion_count",
            "returns_value": "credit_note_count", "returns_pct": "credit_note_count",
            "cold_chain_returns": "credit_note_count"}
CHANGE_RE = re.compile(r"\b(drop\w*|fall|fell|falling|declin\w*|down|dip\w*|lower\w*|decreas\w*|ris(?:e|en|ing)|rose|"
                       r"increas\w*|up|jump\w*|spik\w*|higher|grow\w*|worse\w*|better|improv\w*|chang\w*|deteriorat\w*|went)\b")
OVERVIEW_RE = re.compile(r"losing (?:money|service)|leak\w*|where (?:are|is) (?:we|the business) (?:losing|bleeding)|"
                         r"what should i (?:look at|worry about|know)|overview|summary|how are we doing|"
                         r"what'?s (?:wrong|going on)|anything (?:wrong|i should know)|biggest (?:problems?|issues?|risks?)")
PRICE_METRICS = ("price_gap", "above_mrp", "below_trade")
CUSTOMER_REASON = "SH05_CUSTOMER_REFUSED"
REASON_NAMES = {"SH01_STOCKOUT": "stockouts", "SH02_DAMAGE": "damage", "SH03_VEHICLE_CAP": "vehicle capacity",
                "SH04_EXPIRY_RISK": "expiry-risk holds", "SH05_CUSTOMER_REFUSED": "customer refusals"}


def period_phrase(period, as_of):
    """A phrase the parser reads back as the same period (for suggested follow-ups)."""
    if period.label == P.last_week(as_of).label:
        return "last week"
    if period.label == P.last_month(as_of).label:
        return "last month"
    return period.start.strftime("%B %Y") if period.days() <= 31 else "last quarter"

WHY_RE = re.compile(r"\b(why|what (?:drove|caused|explains|is driving|happened)|explain|reason for|root cause)\b")
EXAMPLES = [
    "Which five outlets had the lowest case fill rate last month?",
    "What was OTIF by region for the last complete quarter?",
    "Why did fill rate drop in the West last week?",
    "Temperature excursions per hundred chilled deliveries by month",
    "Freight cost per delivered case by warehouse last quarter",
    "For our top twenty SKUs by value, how does our MRP compare with the lowest competitor price in Mumbai?",
]


class Asker:
    def __init__(self, con):
        self.con = con
        self.engine = M.Engine(con)
        self.as_of = date.fromisoformat(con.execute("SELECT value FROM meta WHERE key='as_of'").fetchone()[0])
        self.syn = sorted(((s, k) for k, m in M.METRICS.items() for s in (m.synonyms or ())),
                          key=lambda x: -len(x[0]))
        self.warehouses = [dict(r) for r in con.execute("SELECT * FROM dim_warehouse")]
        self.carriers = [r[0] for r in con.execute("SELECT DISTINCT carrier_name FROM f_freight")]
        self.retailers = [r[0] for r in con.execute("SELECT DISTINCT retailer FROM f_price")]
        self.data_start = con.execute("SELECT min(order_date) FROM f_line").fetchone()[0][:7]

    # ------------------------------------------------------------------ parsing
    def parse(self, text, region=None):
        t = " " + re.sub(r"\s+", " ", text.lower().replace("?", " ").replace(",", " , ")) + " "
        notes = []
        intent = "why" if WHY_RE.search(t) else None

        if re.search(r"lowest (?:observed )?competitor price|lowest (?:observed )?(?:shelf )?price|cheapest", t) \
                and re.search(r"\bmrp\b|our price", t):
            intent = "price_sku"

        metric = None
        for s, k in self.syn:
            if re.search(r"(?<![a-z])" + re.escape(s) + r"(?:s|es)?(?![a-z])", t):
                metric = k
                break
        if metric == "dispatch_value" and re.search(r"\breturn|credit note", t):
            metric = "returns_value"
        if metric in ("returns_value", "dispatch_value") and re.search(r"\breturn|credit note", t) \
                and re.search(r"percent|%|as a share|proportion|of dispatch", t):
            metric = "returns_pct"
        if metric == "freight_total" and re.search(r"expensive|costly|per case|per delivered|unit cost", t):
            metric = "freight_per_case"
        if metric in HOW_MANY and re.search(r"\bhow many\b|\bnumber of\b|\bcount of\b", t):
            if metric == "cold_chain_returns":
                t += " cold chain "
            metric = HOW_MANY[metric]
        also = None
        if metric in ("case_fill", "each_fill") and re.search(r"each fill|eaches|unit fill|\bunits\b", t) \
                and re.search(r"case fill|\bcases\b", t):
            metric, also = "case_fill", "each_fill"
        if intent is None and OVERVIEW_RE.search(t):
            intent = "overview"
        if intent == "why" and not CHANGE_RE.search(t):
            intent = "why_level"  # "why is X so high": explain the level against peers, not a change over time

        filters = {}
        for name, rid in self.engine.region_ids.items():
            if re.search(rf"\b{name}\b", t) and not re.search(rf"\b{name}(?:ern)? (?:dc|warehouse)\b", t):
                filters["region"] = rid
        if region and "region" not in filters:
            rid = self.engine.region_ids.get(region.lower())
            if rid:
                filters["region"] = rid
                notes.append(f"scoped to your region ({region})")
        for w in self.warehouses:
            nm = re.escape(w["warehouse_name"].lower().replace(" dc", ""))
            code = w["warehouse_code"].lower()
            # A DC name that is also a city (Hyderabad) only counts with "DC"/"warehouse" after it.
            bare_ok = nm not in CITIES
            if re.search(rf"\b{code}\b|\b{nm} (?:dc|warehouse)\b", t) or (bare_ok and re.search(rf"\b{nm}\b", t)):
                filters["warehouse"] = w["warehouse_id"]
        for pat, ch in CHANNELS.items():
            if re.search(pat, t):
                filters["channel"] = ch
        for c in CATEGORIES:
            if re.search(rf"\b{c.lower()}\b", t) and not (c == "Frozen" and metric in ("excursions", "sensor_breaches")):
                filters["category"] = c
        for k, v in CITIES.items():
            if re.search(rf"\b{k}\b(?! (?:dc|warehouse))", t) and not re.search(rf"\b{k} dc\b", t):
                filters["city"] = v
        for c in self.carriers:
            if c.lower() in t or c.lower().split()[0] in t.split():
                filters["carrier"] = c
        for rname in self.retailers:
            if rname.lower() in t:
                filters["retailer"] = rname
        m = re.search(r"\b(rt\d{4}|route \d+)\b", t)
        if m:
            code = m.group(1).upper().replace("ROUTE ", "")
            code = code if code.startswith("RT") else f"RT{int(code):04d}"
            rid = self.con.execute("SELECT route_id FROM dim_route WHERE route_code=?", (code,)).fetchone()
            if rid:
                filters["route"] = rid[0]

        mfact = M.METRICS[metric].fact if metric else None
        if mfact == "f_return":
            st = re.search(r"\b(pending|approved|rejected)\b", t)
            if st:
                filters["status"] = st.group(1).upper()
                if metric == "returns_value":
                    metric = "returns_value_any"
            if metric != "cold_chain_returns" and not re.search(r"\bby reason|reason codes?\b", t):
                for pat, code in RETURN_REASONS.items():
                    if re.search(pat, t):
                        filters["reason"] = code
                        break
        if metric == "short_cases" and not re.search(r"\bby reason", t):
            for pat, code in SHORT_REASONS.items():
                if re.search(pat, t):
                    filters["reason"] = code
                    break
        if metric == "cancelled_orders" and not re.search(r"\bby reason", t):
            for pat, code in CANCEL_REASONS.items():
                if re.search(pat, t):
                    filters["cancel_reason"] = code
                    break

        # breakdown dimension
        by = None
        dim_alt = "|".join(f"(?P<{d}>{p})" for d, p in DIM_WORDS)
        for pat in (rf"\b(?:which|what|worst|best|lowest|highest|top|bottom|for each|for every|each)\s+(?:\w+\s+){{0,2}}?(?:{dim_alt})\b",
                    rf"\b(?:by|per|across|split by|broken down by|for each)\s+(?:{dim_alt})\b",
                    rf"\b(?:{dim_alt})[- ]wise\b"):
            mm = re.search(pat, t)
            if mm:
                by = next(d for d, _ in DIM_WORDS if mm.group(d))
                break
        if by == "city" and "city" in filters and metric not in ("price_gap", "above_mrp", "below_trade"):
            filters.pop("city", None)
        if by in filters:
            notes.append(f"filter on {by} dropped because you asked to break down by {by}")
            filters.pop(by)
        if by == "retailer" and metric not in PRICE_METRICS:
            by = "outlet"
        if by == "reason" and metric == "cancelled_orders":
            by = "cancel_reason"
        if by is None and re.search(r"\btrend|over time|month[- ]over[- ]month|\bmom\b|monthly|month by month|each month", t):
            by = "month"

        # ranking direction and size
        order, limit = None, None
        n = re.search(r"\b(?:top|bottom|lowest|highest|worst|best|which|first|largest|biggest)\s+(\d+|"
                      + "|".join(NUMBER_WORDS) + r")\b", t)
        if n:
            limit = int(n.group(1)) if n.group(1).isdigit() else NUMBER_WORDS[n.group(1)]
        direction = None
        if re.search(r"\b(worst|poorest|weakest|underperform\w*|problem)\b", t):
            order = "worst"
        elif re.search(r"\b(best|strongest)\b", t):
            order = "best"
        elif re.search(r"\b(lowest|least|smallest|minimum|bottom)\b", t):
            direction = "asc"
        elif re.search(r"\b(highest|largest|most|biggest|maximum|greatest|top|drive|driving)\b", t):
            direction = "desc"
        if metric == "price_gap" and re.search(r"\bbelow|\bunder|cheap|discount", t):
            order, direction = "worst", None  # "sells below MRP the most" = most negative gap

        having = None
        hm = re.search(r"\b(more than|over|above|exceeding|greater than|less than|under|below|fewer than)\s+"
                       r"(?:(\d+(?:\.\d+)?)\s*%|(one|\d+)\s+(?:\w+\s+)?in\s+(ten|\d+|twenty|five))", t)
        if hm:
            op = ">" if hm.group(1) in ("more than", "over", "above", "exceeding", "greater than") else "<"
            if hm.group(2):
                thr = float(hm.group(2)) / 100
            else:
                a = NUMBER_WORDS.get(hm.group(3), None) or int(hm.group(3))
                b = NUMBER_WORDS.get(hm.group(4), None) or int(hm.group(4))
                thr = a / b
            having = (op, thr)

        period, ptxt = P.parse(t, self.as_of)
        compare = None
        if metric and metric not in PRICE_METRICS and not also and intent in (None,) and by not in ("month", "week", "quarter") \
                and re.search(r"\bcompare|compared|\bvs\.?\b|versus|year[- ]over[- ]year|\byoy\b|quarter[- ]over[- ]quarter|\bqoq\b|"
                              r"against last|than last", t):
            intent = "compare"
            compare = "ly" if re.search(r"last year|year[- ]over[- ]year|\byoy\b|same (?:quarter|month|period) last", t) else "prev"
            m2 = re.search(r"this (quarter|month|week)", t)
            if m2 and re.search(r"(?:last|previous) " + m2.group(1), t):
                unit = m2.group(1)
                period = {"quarter": P.last_complete_quarter, "month": P.last_month, "week": P.last_week}[unit](self.as_of)
                notes.append(f"'this {unit}' has no data yet (data ends {self.as_of:%d %b %Y}), so I compared the latest "
                             f"complete {unit} with the one before it")
            if period is None:
                period = P.last_complete_quarter(self.as_of)
                notes.append("no period given; compared the last complete quarter")
        secondary = "reason" if re.search(r"\b(leading|top|main|biggest|primary) reason", t) else None
        return dict(text=text, intent=intent, metric=metric, by=by, filters=filters, period=period,
                    period_text=ptxt, order=order, direction=direction, limit=limit, having=having,
                    secondary=secondary, notes=notes, also=also, compare=compare)

    # ---------------------------------------------------------------- answering
    def ask(self, text, region=None):
        p = self.parse(text, region)
        try:
            if p["intent"] == "price_sku":
                return self._price_sku(p)
            if p["intent"] == "overview":
                return self._overview(p, region)
            if not p["metric"]:
                return self._unsupported(p, "I couldn't find a metric I have a governed definition for.")
            src = self._source_missing(p["metric"])
            if src:
                return dict(status="unavailable", question=p["text"], answer=src, interpretation=self._interp(
                    p, M.METRICS[p["metric"]], p["period"]), notes=p["notes"], columns=None, rows=None)
            if p["intent"] == "why":
                return self._why(p)
            if p["intent"] == "why_level":
                return self._why_level(p)
            if p["intent"] == "compare":
                return self._compare(p)
            return self._standard(p)
        except M.UnsupportedQuery as e:
            return self._unsupported(p, str(e))

    def _source_missing(self, key):
        m = M.METRICS[key]
        facts = {m.fact} | ({M.METRICS[k].fact for k in m.composite[:2]} if m.composite else set())
        for fact, name, how in (("f_freight", "Freight invoices", "the partner API"),
                                ("f_price", "Competitor prices", "BazaarPulse")):
            if fact in facts and not self.con.execute(f"SELECT 1 FROM {fact} LIMIT 1").fetchone():
                st = self.con.execute("SELECT state, message FROM sync_status WHERE source=?",
                                      ("partner_api" if fact == "f_freight" else "bazaarpulse",)).fetchone()
                detail = f" Last attempt: {st[1]}" if st and st[1] else ""
                return (f"{name} haven't been synced from {how} yet, so I can't answer this one. "
                        f"Everything else works; the panel fills in once the sync completes.{detail}")
        return None

    def _period_text(self, m, period):
        if m.fact == "f_price":
            d = self.con.execute("SELECT max(scraped_at) FROM f_price").fetchone()[0]
            return f"latest BazaarPulse scrape ({d or 'never run'}); price data has no history window"
        if m.fact == "f_inventory" and period is None:
            d = self.con.execute("SELECT max(snapshot_date) FROM f_inventory").fetchone()[0]
            return f"latest weekly stock snapshot ({d})"
        return period.label if period else f"all data (to {self.as_of:%d %b %Y})"

    def _interp(self, p, m, period, extra=None):
        bits = {"metric": m.label, "breakdown": M.DIM_LABEL.get(p["by"]) if p["by"] else "none",
                "period": self._period_text(m, period),
                "filters": {k: self._filter_label(k, v) for k, v in p["filters"].items()} or "none"}
        if p["having"]:
            bits["threshold"] = f"{p['having'][0]} {p['having'][1]:.0%}"
        if extra:
            bits.update(extra)
        return bits

    def _filter_label(self, dim, v):
        return self.engine.label(dim, v) if dim in ("region", "warehouse", "route", "outlet", "sku") else v

    def _standard(self, p):
        m = M.METRICS[p["metric"]]
        notes = list(p["notes"])
        period = p["period"]
        if period is None and p["period_text"] is None and p["by"] not in ("month", "week", "quarter") \
                and m.fact not in ("f_price", "f_inventory"):
            notes.append("no period given, so this covers all data (Jan 2025 to Jun 2026); "
                         "add e.g. 'last month' or 'Q1' to narrow it")
        order = p["order"]
        if not order and p["direction"]:
            asc = p["direction"] == "asc"
            if p["by"] == "sku" and p["metric"] in ("dispatch_value", "delivered_cases"):
                order = "value_desc"
            else:
                order = "worst" if (asc == (m.better == "high")) else "best"
        if not order and p["by"] and p["by"] not in ("month", "week", "quarter"):
            order = "worst"
        if order in ("worst", "best") and p["by"] and not p["limit"] and not p["having"] \
                and p["by"] in ("outlet", "route", "sku"):
            p["limit"] = 10
        include_closed = bool(re.search(r"\binclud\w* closed\b", p["text"].lower()))
        if p["by"] == "outlet" and order in ("worst", "best"):
            notes.append("test and soft-deleted outlets excluded" + ("" if include_closed else "; closed outlets excluded "
                                                                       "(say 'including closed' to keep them)"))
        q = M.Query(m.key, p["by"], p["filters"], period, order, p["limit"], p["having"],
                    rankable_only=not include_closed)
        r = self.engine.query(q)
        if r["dropped_small"]:
            notes.append(f"{r['dropped_small']} {M.DIM_LABEL[p['by']].lower()}(s) with under "
                         f"{r['min_volume']:,.0f} {r['volume_unit']} ignored so tiny volumes can't top the list")
        if p["by"] == "month":
            early = [x for x in r["rows"] if str(x["key"]) < self.data_start]
            if early:
                r["rows"] = [x for x in r["rows"] if str(x["key"]) >= self.data_start]
                notes.append(f"{', '.join(x['label'] for x in early)} left out: it falls before the order data starts "
                             f"and only holds a few days of records")
        cols = [r["by_label"] or "", m.label, f"Volume ({r['volume_unit']})"]
        rows = [[x["label"], x["display"], f"{x['volume'] or 0:,.0f}"] for x in r["rows"]]
        if p["by"] in ("month", "week", "quarter"):
            cols.insert(2, "Change vs previous")
            prev = None
            for x, row in zip(r["rows"], rows):
                row.insert(2, _pts(x["value"] - prev, m.fmt) if prev is not None and x["value"] is not None else "")
                prev = x["value"]
        if p.get("also"):
            m2 = M.METRICS[p["also"]]
            other = {x["key"]: x for x in self.engine.query(M.Query(m2.key, p["by"], p["filters"], period))["rows"]}
            cols.insert(2, m2.label)
            cols.insert(3, "Gap (pts)")
            for x, row in zip(r["rows"], rows):
                o = other.get(x["key"])
                row.insert(2, o["display"] if o else "-")
                row.insert(3, _pts(x["value"] - o["value"], "pct") if o else "-")
        if p["secondary"] == "reason" and p["by"]:
            cols.append("Leading reason")
            for x, row in zip(r["rows"], rows):
                sub = self.engine.query(M.Query(m.key, "reason", {**p["filters"], p["by"]: x["key"]}, period,
                                                "value_desc" if m.better == "low" else "worst", 1))
                row.append(f"{sub['rows'][0]['label']} ({sub['rows'][0]['display']})" if sub["rows"] else "-")
        answer = self._narrate(p, m, r, period)
        if m.key == "otif":
            answer, cols, rows = self._otif_story(p, r, period, cols, rows, answer)
        return dict(status="ok", question=p["text"], interpretation=self._interp(p, m, period),
                    answer=answer, columns=cols, rows=rows, notes=notes, definition=m.definition,
                    caveat=m.caveat, sql=r["sql"], chart=self._chart(r))

    def _otif_story(self, p, r, period, cols, rows, answer):
        """OTIF is ~0 everywhere; say why, and show what each component contributes."""
        parts = {}
        for k in ("otif_on_time", "in_full", "otif_at_90"):
            q = self.engine.query(M.Query(k, p["by"], p["filters"], period))
            parts[k] = ({x["key"]: x for x in q["rows"]}, q["total"])
        if p["by"]:
            cols = cols[:2] + ["On time", "In full (>=95%)", "OTIF at 90% in-full"] + cols[2:]
            for x, row in zip(r["rows"], rows):
                row[2:2] = [parts[k][0].get(x["key"], {}).get("display", "-") for k in ("otif_on_time", "in_full", "otif_at_90")]
            spread = (max(x["value"] for x in r["rows"]) - min(x["value"] for x in r["rows"])) if r["rows"] else 0
        tot = lambda k: parts[k][1]["display"] if parts[k][1] else "n/a"
        story = (f"OTIF is {r['total']['display']}{' overall' if p['by'] else ''} in {period.label if period else 'the data'}, "
                 f"and it is near zero everywhere for one reason: {tot('otif_on_time')} of orders arrive on time, but only "
                 f"{tot('in_full')} are at least 95% complete, and no order in the data is ever 100% complete. "
                 f"At a 90% in-full tolerance OTIF would be {tot('otif_at_90')}. ")
        if p["by"]:
            story += (f"The gap between the best and worst {M.DIM_LABEL[p['by']].lower()} is only "
                      f"{_pts(spread, 'pct', signed=False)}, so OTIF can't separate them; case fill and the "
                      f"short-reason mix can. Ranking: {answer.split(': ', 1)[-1]}")
        return story, cols, rows

    def _chart(self, r):
        if r["by"] in ("month", "week", "quarter") and len(r["rows"]) > 2:
            return {"type": "line", "points": [[x["label"], x["value"]] for x in r["rows"]], "fmt": r["fmt"]}
        return None

    def _narrate(self, p, m, r, period):
        pl = period.label if period else ("across all data" if m.fact not in ("f_price", "f_inventory")
                                          else self._period_text(m, None).split(";")[0])
        tot = r["total"]["display"] if r["total"] else "n/a"
        rows = r["rows"]
        where = ", ".join(f"{self._filter_label(k, v)}" for k, v in p["filters"].items())
        scope = f" for {where}" if where else ""
        if not p["by"]:
            if p.get("also"):
                o = self.engine.query(M.Query(p["also"], None, p["filters"], period))["total"]
                return (f"{m.label}{scope}, {pl}: {tot}; {M.METRICS[p['also']].label.lower()}: {o['display']} "
                        f"({_pts(r['total']['value'] - o['value'], 'pct')} gap). Cases weight lines by cases; "
                        f"eaches weight them by consumer units, so big case-pack SKUs count more.")
            return f"{m.label}{scope}, {pl}: {tot}."
        if not rows:
            return f"No {M.DIM_LABEL[p['by']].lower()}s match{scope}, {pl}. Overall {m.label.lower()} is {tot}."
        if p["by"] in ("month", "week", "quarter"):
            vals = [x for x in rows if x["value"] is not None]
            lo, hi = min(vals, key=lambda x: x["value"]), max(vals, key=lambda x: x["value"])
            last = vals[-1]
            whole = "total over the period" if (m.den is None and not m.composite) else "whole-period figure"
            return (f"{m.label}{scope} ranged from {lo['display']} ({lo['label']}) to {hi['display']} ({hi['label']}). "
                    f"Latest {last['label']}: {last['display']}; {whole} {tot}.")
        if m.key == "discontinued" and p["by"] == "outlet":
            n_out = len(self.engine.query(M.Query(m.key, "outlet", p["filters"], period))["rows"])
            n_all = self.con.execute("SELECT count(*) FROM dim_outlet WHERE in_scope=1").fetchone()[0]
            head = "; ".join(f"{x['label']} ({x['display']})" for x in rows[:5])
            return (f"{n_out} of {n_all} outlets ordered a SKU after its discontinuation date ({tot} orders{scope}, {pl}). "
                    f"That is almost every outlet, so the order-capture systems are not blocking discontinued SKUs; "
                    f"this is a master-data control gap, not a few rogue outlets. Most frequent: {head}.")
        if p["having"]:
            total_n = len(self.engine.query(M.Query(m.key, p["by"], p["filters"], period))["rows"])
            op, thr = p["having"]
            s = (f"{len(rows)} of {total_n} {M.DIM_LABEL[p['by']].lower()}s have {m.label.lower()} "
                 f"{'above' if op == '>' else 'below'} {thr:.0%}{scope}, {pl}.")
            if total_n and len(rows) == total_n:
                s += " That is every one of them, so this is systemic rather than a few bad performers."
            return s + f" Overall: {tot}."
        order = self._order_used(p, m)
        word = {"worst": "Worst", "best": "Best", "value_desc": "Largest"}.get(order, "Top")
        top = rows[0]
        if m.den is None and not m.composite and m.agg != "median":  # a total: compare the part with the whole
            share = (top["value"] / r["total"]["value"]) if r["total"] and r["total"]["value"] else None
            return (f"Largest {M.DIM_LABEL[p['by']].lower()}{scope}, {pl}: {top['label']} at {top['display']}"
                    + (f", {share:.0%} of {tot} in total." if share is not None else "."))
        return (f"{word} {M.DIM_LABEL[p['by']].lower()}{scope}, {pl}: {top['label']} at {top['display']}, "
                f"against {tot} overall.")

    def _order_used(self, p, m):
        if p["order"]:
            return p["order"]
        if p["direction"]:
            return "worst" if ((p["direction"] == "asc") == (m.better == "high")) else "best"
        return "worst"

    # ------------------------------------------------------------- comparisons
    def _base_period(self, cur, kind):
        if kind == "ly":
            b = cur.same_last_year()
            if cur.label.startswith("FY"):
                b.label = P.quarter_label(P.fy_of(b.start), P.quarter_of(b.start))
            elif cur.start.day == 1 and (cur.end - cur.start).days < 31:
                b.label = b.start.strftime("%b %Y")
            return b
        return cur.previous()

    def _compare(self, p):
        m = M.METRICS[p["metric"]]
        cur = p["period"]
        base = self._base_period(cur, p["compare"])
        f = p["filters"]
        notes = list(p["notes"])
        if p["by"]:
            a = self.engine.query(M.Query(m.key, p["by"], f, cur))
            b = {x["key"]: x for x in self.engine.query(M.Query(m.key, p["by"], f, base))["rows"]}
            rows = []
            for x in a["rows"]:
                y = b.get(x["key"])
                d = (x["value"] - y["value"]) if y and x["value"] is not None and y["value"] is not None else None
                rows.append((d, x, y))
            sign = 1 if m.better == "high" else -1
            rows.sort(key=lambda e: (e[0] is None, sign * (e[0] or 0)))
            out = [[x["label"], y["display"] if y else "-", x["display"], _pts(d, m.fmt) if d is not None else "-"]
                   for d, x, y in rows]
            worst = rows[0] if rows and rows[0][0] is not None else None
            ans = (f"{m.label} by {M.DIM_LABEL[p['by']].lower()}, {cur.label} vs {base.label}. "
                   + (f"Biggest deterioration: {worst[1]['label']} ({_pts(worst[0], m.fmt)})." if worst else ""))
            return dict(status="ok", question=p["text"], interpretation=self._interp(p, m, cur, {"compared with": base.label}),
                        answer=ans, columns=[M.DIM_LABEL[p["by"]], base.label, cur.label, "Change"], rows=out,
                        notes=notes, definition=m.definition, caveat=m.caveat, sql=a["sql"])
        vc, vb = self.engine.value(m.key, cur, **f), self.engine.value(m.key, base, **f)
        if vc is None or vb is None:
            return self._unsupported(p, "One of the two periods has no data to compare.")
        d = vc - vb
        good = (d > 0) == (m.better == "high")
        where = ", ".join(str(self._filter_label(k, v)) for k, v in f.items())
        ans = (f"{m.label}{' for ' + where if where else ''}: {M.fmt(vc, m.fmt)} in {cur.label} vs {M.fmt(vb, m.fmt)} in "
               f"{base.label}, {_pts(d, m.fmt)} ({'better' if good else 'worse'}).")
        noise = self._noise(m, f, cur) if p["compare"] == "prev" else None
        if noise:
            sd, n, gran = noise
            ans += (" That is within normal variation between consecutive " + gran + "s." if abs(d) < 1.5 * sd
                    else " That is a larger move than usual between consecutive " + gran + "s.")
        return dict(status="ok", question=p["text"], interpretation=self._interp(p, m, cur, {"compared with": base.label}),
                    answer=ans, columns=["Period", m.label], rows=[[base.label, M.fmt(vb, m.fmt)], [cur.label, M.fmt(vc, m.fmt)]],
                    notes=notes, definition=m.definition, caveat=m.caveat, sql=None)

    # ---------------------------------------------------------------- overview
    def _overview(self, p, region):
        """'Where are we losing money?': a short lead, then one point per issue, most severe first."""
        from .dashboard import Dashboard
        items = Dashboard(self.con, region).attention()
        t = p["text"].lower()
        if re.search(r"money|leak|cost|bleed", t):
            items = [i for i in items if i["area"] in ("Money", "Price", "Master data")]
        elif re.search(r"service", t):
            items = [i for i in items if i["area"] in ("Service", "Cold chain")]
        words = {1: "One thing", 2: "Two things", 3: "Three things", 4: "Four things", 5: "Five things"}
        ans = (f"{words.get(min(len(items), 5), str(len(items)) + ' things')} to look at, most severe first. " +
               " ".join(f"{i['headline']}: {i['impact']} {i['impact_note']}." for i in items[:5]))
        return dict(status="ok", question=p["text"], interpretation={"read as": "overview of the biggest issues",
                    "scope": region or "all regions"}, answer=ans, columns=["Area", "Issue", "Detail"],
                    rows=[[i["area"], i["headline"], i["detail"]] for i in items], notes=p["notes"],
                    suggestions=[i["ask"] for i in items[:4]], definition=None, caveat="", sql=None)

    # ---------------------------------------------------- why is X so high/low
    def _why_level(self, p):
        m = M.METRICS[p["metric"]]
        f = dict(p["filters"])
        dims = [d for d in ("warehouse", "route", "outlet", "carrier", "category", "channel", "region", "city") if d in f]
        if not dims:
            p["intent"] = "why"
            return self._why(p)
        dim = dims[0]
        rest = {k: v for k, v in f.items() if k != dim}
        period = p["period"] or P.last_complete_quarter(self.as_of)
        ent = self.engine.value(m.key, period, **f)
        overall = self.engine.value(m.key, period, **rest)
        peers = self.engine.query(M.Query(m.key, dim, rest, period, "worst"))
        keys = [x["key"] for x in peers["rows"]]
        rank = keys.index(f[dim]) + 1 if f[dim] in keys else None
        name = self._filter_label(dim, f[dim])
        lines = [f"{m.label} at {name} was {M.fmt(ent, m.fmt)} in {period.label}, against {M.fmt(overall, m.fmt)} overall"
                 + ((f"; it is the worst of {len(keys)} {M.DIM_LABEL[dim].lower()}s." if rank == 1 else
                     f"; it ranks {rank} worst of {len(keys)} {M.DIM_LABEL[dim].lower()}s.") if rank else ".")]
        tables = []
        if m.composite:  # split the ratio: is it the cost side or the volume side?
            nk, dk, _ = m.composite
            dk_dim = M.COMPOSITE_DIM_OVERRIDE.get((dk, dim), dim)
            num_e = self.engine.value(nk, period, **{**rest, dim: f[dim]})
            num_t = self.engine.value(nk, period, **rest)
            den_e = self.engine.value(dk, period, **{**rest, dk_dim: f[dim]})
            den_t = self.engine.value(dk, period, **rest)
            if num_t and den_t:
                lines.append(f"{name} accounts for {num_e / num_t:.1%} of {M.METRICS[nk].label.lower()} but only "
                             f"{den_e / den_t:.1%} of {M.METRICS[dk].label.lower()}; the gap between those two shares "
                             f"is the whole explanation.")
        trend = self.engine.query(M.Query(m.key, "month", f, None, "key"))
        base = {x["key"]: x for x in self.engine.query(M.Query(m.key, "month", rest, None, "key"))["rows"]}
        rows = [x for x in trend["rows"] if str(x["key"]) >= self.data_start][-6:]
        worse = [x for x in rows if base.get(x["key"]) and x["value"] is not None
                 and ((x["value"] < base[x["key"]]["value"]) == (m.better == "high"))]
        if rows:
            lines.append(f"It was worse than overall in {len(worse)} of the last {len(rows)} months, so this is "
                         + ("persistent, not a one-off." if len(worse) >= len(rows) - 1 else "intermittent rather than structural."))
            tables.append({"title": f"{name} vs overall, last {len(rows)} months",
                           "columns": ["Month", name, "Overall", "Gap"],
                           "rows": [[x["label"], x["display"], base[x["key"]]["display"] if base.get(x["key"]) else "-",
                                     _pts(x["value"] - base[x["key"]]["value"], m.fmt) if base.get(x["key"]) else "-"]
                                    for x in rows]})
        if m.fact == "f_freight":
            mix = self.con.execute(
                """SELECT carrier_name, sum(total_inr), sum(CASE WHEN status='DISPUTED' THEN total_inr ELSE 0 END)
                   FROM f_freight WHERE warehouse_id=? AND service_date BETWEEN ? AND ? GROUP BY 1 ORDER BY 2 DESC""",
                (f.get("warehouse"), period.start.isoformat(), period.end.isoformat())).fetchall() if dim == "warehouse" else []
            if mix:
                tables.append({"title": f"Carriers billing {name}, {period.label}", "columns": ["Carrier", "Billed", "Disputed"],
                               "rows": [[c[0], M.inr(c[1]), f"{c[2] / c[1]:.0%}"] for c in mix]})
        return dict(status="ok", question=p["text"], intent="why",
                    interpretation=self._interp(p, m, period, {"compared with": "overall, and over time"}),
                    answer=" ".join(lines), tables=tables, notes=p["notes"], definition=m.definition,
                    caveat=m.caveat, columns=None, rows=None)

    # -------------------------------------------------------------- why answers
    def _why(self, p):
        """Answer a 'why did X change' question in the order a manager reads it:
        verdict (is this real?), cause (controllable or not), place (where), next question."""
        m = M.METRICS[p["metric"]]
        period = p["period"] or P.last_week(self.as_of)
        prev = period.previous()
        f = p["filters"]
        cur, old = self.engine.value(m.key, period, **f), self.engine.value(m.key, prev, **f)
        if cur is None or old is None:
            return self._unsupported(p, "Not enough data in one of the two periods to compare.")
        delta = cur - old
        good = (delta > 0) == (m.better == "high")
        where = ", ".join(str(self._filter_label(k, v)) for k, v in f.items())
        scope = f"for {where}" if where else "company-wide"
        verb = "rose" if delta > 0 else "fell"
        lines = []

        # 1. verdict: how often does a move at least this big happen?
        noise = self._noise(m, f, period)
        moved = f"{m.label} {scope} {verb} {_pts(abs(delta), m.fmt, signed=False)}"
        span = f"It went from {M.fmt(old, m.fmt)} ({prev.label}) to {M.fmt(cur, m.fmt)} ({period.label})."
        if noise:
            diffs, gran = noise
            k = sum(1 for d in diffs if (d <= delta if delta < 0 else d >= delta))
            n = len(diffs)
            normal = k / n >= 0.10
            kind = "drop" if delta < 0 else "rise"
            freq = (f"none this big in the last {n} {gran}s" if k == 0 else
                    f"one this big happened {'once' if k == 1 else f'{k} times'} in the last {n} {gran}s")
            if normal:
                lines.append(f"{moved}, a normal {gran}-to-{gran} {kind}: {freq}.")
                lines.append(span[:-1] + "; treat the breakdown as description, not a root cause.")
            else:
                lines.append(f"{moved}, an unusual {kind}: {freq}.")
                lines.append(span[:-1] + ", so it is worth acting on.")
        else:
            lines.append(f"{moved}. {span}")
        q_low = p["text"].lower()
        asked_down = re.search(r"\b(drop|fall|fell|decline|down|dip|lower|decrease)", q_low)
        asked_up = re.search(r"\b(rise|rose|increase|up|jump|spike|higher|grow)", q_low)
        asked_worse = re.search(r"\b(worse|deteriorat)", q_low)
        if (asked_down and delta > 0) or (asked_up and delta < 0) or (asked_worse and good):
            lines.append(f"Note: it actually {verb}, so the premise of the question doesn't hold.")

        # 2. cause: exact short-reason bridge for fill, split controllable vs customer
        tables, suggestions = [], []
        if m.key in ("case_fill", "each_fill"):
            bridge, split = self._reason_bridge(m, f, period, prev)
            tables.append(bridge)
            ctrl, cust, top_reason = split
            if delta < 0 and ctrl + cust < 0:
                lines.append(f"{_pts(-ctrl, 'pct', signed=False)} of the drop came from causes Kestrel controls"
                             + (f" (largest: {top_reason})" if top_reason else "")
                             + f", and {_pts(-cust, 'pct', signed=False)} from customer refusals.")

        # 3. place: segments ranked by their effect on the total, ignoring tiny volumes
        seg = []
        for dim in ("warehouse", "category", "route", "channel", "carrier", "reason"):
            if dim in f or dim not in M.DIMS[m.fact] or (dim == "reason" and m.key in ("case_fill", "each_fill")):
                continue
            if dim == "reason" and m.fact == "f_delivery":
                continue  # failure codes exist only for >2h-late deliveries: circular for a lateness question
            if m.composite and m.dims and dim not in m.dims:
                continue
            t = self._contrib(m, f, period, prev, dim, delta)
            if t:
                tables.append(t)
                if t.get("top"):
                    seg.append(t["top"])
        named = sorted((s_ for s_ in seg if abs(s_["effect"]) >= 0.25 * abs(delta)), key=lambda s_: -abs(s_["effect"]))
        if named:
            lines.append("Where it happened: " + "; ".join(s_["text"] for s_ in named[:2]) + ".")
        elif seg:
            lines.append("No single warehouse, category or route explains more than a quarter of the move; it is "
                         "spread thinly, which points to something common to all of them (planning, a system, "
                         "or small volumes) rather than one place.")
        seg = named
        if seg:
            first = seg[0]
            if m.key in ("case_fill", "each_fill") and first["dim"] == "warehouse":
                suggestions.append(f"stockout shortfall by category at {first['code']} {period_phrase(period, self.as_of)}")
            suggestions.append(f"{m.label.lower()} by week for {first['code']}")
        if m.key in ("case_fill", "each_fill"):
            suggestions.append(f"why is {m.label.lower()} so low at "
                               f"{seg[0]['code'] if seg else 'WH01'}")
        return dict(status="ok", question=p["text"], intent="why",
                    interpretation=self._interp(p, m, period, {"compared with": prev.label}),
                    answer=" ".join(lines), tables=tables, notes=p["notes"], definition=m.definition,
                    caveat=m.caveat, columns=None, rows=None, suggestions=suggestions[:3])

    def _noise(self, m, f, period):
        """History of period-on-period changes, for an empirical 'how often does this happen'."""
        gran = "week" if period.days() <= 7 else ("month" if period.days() <= 31 else "quarter")
        if gran not in M.DIMS[m.fact] or (m.composite and m.dims and gran not in m.dims):
            return None
        r = self.engine.query(M.Query(m.key, gran, f, None, "key"))
        vals = [x["value"] for x in r["rows"] if x["value"] is not None and str(x["key"]) < period.start.isoformat()
                and str(x["key"]) >= self.data_start]
        vals = vals[-27:]
        if len(vals) < 7:
            return None
        return [b - a for a, b in zip(vals, vals[1:])], gran

    def _contrib(self, m, f, cur, prev, dim, delta):
        a = self.engine.query(M.Query(m.key, dim, f, cur))
        b = {x["key"]: x for x in self.engine.query(M.Query(m.key, dim, f, prev))["rows"]}
        tot_den = sum((x["den"] or 0) for x in a["rows"]) if m.den or m.composite else None
        unit = M.METRICS[m.composite[1]].volume_unit if m.composite else m.volume_unit
        floor = M.MIN_VOLUME.get(unit, {}).get(dim, 0) * cur.days() / 30.0
        rows, skipped = [], 0
        for x in a["rows"]:
            y = b.get(x["key"])
            if not y or x["value"] is None or y["value"] is None:
                continue
            if (x["volume"] or 0) < floor or (y["volume"] or 0) < floor:
                skipped += 1  # a route with 12 cases can swing 80 pts and mean nothing
                continue
            eff = (x["den"] / tot_den) * (x["value"] - y["value"]) if tot_den else x["value"] - y["value"]
            rows.append((eff, x, y))
        if not rows:
            return None
        rows.sort(key=lambda e: e[0] if delta < 0 else -e[0])
        top = rows[:5]
        label = M.DIM_LABEL[dim]
        out = {"title": f"By {label.lower()}", "columns": [label, prev.label, cur.label, "Change", "Effect on total"],
               "rows": [[x["label"], y["display"], x["display"], _pts(x["value"] - y["value"], m.fmt),
                         _pts(eff, m.fmt)] for eff, x, y in top]}
        if skipped:
            out["note"] = f"{skipped} {label.lower()}(s) with under {floor:,.0f} {unit} in either period left out."
        eff, x, y = top[0]
        if (eff < 0) == (delta < 0) and eff != 0:
            out["top"] = {"dim": dim, "code": str(x["label"]).split()[0], "effect": eff,
                          "text": f"{x['label']} fell from {y['display']} to {x['display']}, "
                                  f"{_pts(abs(eff), m.fmt, signed=False)} of the total move"
                          if (x["value"] < y["value"]) else
                                  f"{x['label']} rose from {y['display']} to {x['display']}, "
                                  f"{_pts(abs(eff), m.fmt, signed=False)} of the total move"}
        return out

    def _reason_bridge(self, m, f, cur, prev):
        """Exact decomposition for fill: change in fill = -(change in short share by reason)."""
        col = "ord_cases" if m.key == "case_fill" else "ord_each"
        short = "short_cases" if m.key == "case_fill" else "(ord_each - del_each)"
        params_where, clauses = [], ["in_fill=1"]
        for k, v in f.items():
            clauses.append(f"{M.DIMS['f_line'][k].replace('f.', '')} = ?")
            params_where.append(v)
        where = " AND ".join(clauses)
        res = {}
        for per in (prev, cur):
            rng = [per.start.isoformat(), per.end.isoformat()]
            tot = self.con.execute(f"SELECT sum({col}) FROM f_line WHERE {where} AND commit_date BETWEEN ? AND ?",
                                   params_where + rng).fetchone()[0] or 0
            for reason, sv in self.con.execute(f"SELECT short_reason, sum({short}) FROM f_line WHERE {where} "
                                               f"AND commit_date BETWEEN ? AND ? GROUP BY 1", params_where + rng):
                res.setdefault(reason, [0, 0])[0 if per is prev else 1] = (sv or 0) / tot if tot else 0
        effects = {r: -(b - a) for r, (a, b) in res.items()}
        rows = [[r, "No (customer)" if r == CUSTOMER_REASON else "Yes", f"{res[r][0] * 100:.2f}%",
                 f"{res[r][1] * 100:.2f}%", f"{e * 100:+.2f} pts"] for r, e in sorted(effects.items(), key=lambda kv: kv[1])]
        ctrl = sum(e for r, e in effects.items() if r != CUSTOMER_REASON)
        cust = effects.get(CUSTOMER_REASON, 0)
        worst = min(((r, e) for r, e in effects.items() if r != CUSTOMER_REASON), key=lambda kv: kv[1], default=None)
        top = (f"{REASON_NAMES.get(worst[0], worst[0])}, {_pts(-worst[1], 'pct', signed=False)}"
               if worst and worst[1] < 0 else None)
        out = {"title": "Fill bridge by short reason (exact: the effects add up to the total change)",
               "columns": ["Short reason", "Kestrel controls?", f"Short share {prev.label}",
                           f"Short share {cur.label}", "Effect on fill"], "rows": rows}
        return out, (ctrl, cust, top)

    # ------------------------------------------------------------ SKU vs shelf price
    def _price_sku(self, p):
        """Our MRP vs the lowest shelf price for our top SKUs, led by what to act on."""
        n = p["limit"] or 20
        city = p["filters"].get("city")
        period = p["period"]
        if not self.con.execute("SELECT 1 FROM f_price LIMIT 1").fetchone():
            return dict(status="unavailable", question=p["text"], answer=self._source_missing("price_gap"),
                        interpretation={}, notes=p["notes"], columns=None, rows=None)
        top = self.engine.query(M.Query("dispatch_value", "sku", {}, period, "value_desc", n))
        rows, below_trade, above_mrp, missing, gaps, over_listings = [], [], [], [], [], 0
        for x in top["rows"]:
            prod = self.con.execute("SELECT sku_code, product_name, mrp_inr, list_price_inr FROM dim_product "
                                    "WHERE product_id=?", (x["key"],)).fetchone()
            ls = self.con.execute("SELECT shelf_price, retailer, city, in_stock FROM f_price WHERE product_id=?"
                                  + (" AND city=?" if city else ""), [x["key"]] + ([city] if city else [])).fetchall()
            over_listings += sum(1 for l in ls if l["shelf_price"] > prod["mrp_inr"] + 0.005)
            instock = [l for l in ls if l["in_stock"]]
            name = f"{prod['sku_code']} {prod['product_name']}"
            if not ls:
                missing.append(name)
                rows.append([name, x["display"], f"\u20b9{prod['mrp_inr']:,.0f}", f"\u20b9{prod['list_price_inr']:,.2f}",
                             "-", "-", "-", "-", "0", "not listed" + (f" in {city}" if city else "")])
                continue
            best = min(instock or ls, key=lambda l: l["shelf_price"])
            gap = (best["shelf_price"] - prod["mrp_inr"]) / prod["mrp_inr"]
            vs_trade = (best["shelf_price"] - prod["list_price_inr"]) / prod["list_price_inr"]
            gaps.append(gap)
            status = "ok"
            if best["shelf_price"] < prod["list_price_inr"]:
                status = "below our trade price"
                below_trade.append(f"{name} at {best['retailer']}{'' if city else ' ' + best['city']} "
                                   f"(\u20b9{best['shelf_price']:,.2f} vs our \u20b9{prod['list_price_inr']:,.2f} trade price)")
            elif best["shelf_price"] > prod["mrp_inr"]:
                status = "every listing above MRP"
                above_mrp.append(f"{name} at {best['retailer']} ({gap * 100:+.1f}%)")
            if not instock:
                status += "; only out-of-stock listings"
            rows.append([name, x["display"], f"\u20b9{prod['mrp_inr']:,.0f}", f"\u20b9{prod['list_price_inr']:,.2f}",
                         f"\u20b9{best['shelf_price']:,.2f}", best["retailer"] + ("" if city else f" ({best['city']})"),
                         f"{gap * 100:+.1f}%", f"{vs_trade * 100:+.1f}%", str(len(ls)), status])
        where = f" in {city}" if city else ""
        listed = len(top["rows"]) - len(missing)
        parts = [f"Of our top {n} SKUs by dispatch value ({period.label if period else 'all data'}), {listed} are on "
                 f"BazaarPulse shelves{where}" + (f" and {len(missing)} aren't listed there at all." if missing else ".")]
        if gaps:
            parts.append(f"Where listed, the lowest shelf price is a median {abs(statistics.median(gaps)) * 100:.1f}% "
                         f"{'below' if statistics.median(gaps) < 0 else 'above'} our MRP "
                         f"(range {min(gaps) * 100:+.1f}% to {max(gaps) * 100:+.1f}%).")
        if below_trade:
            parts.append(f"Act on: {len(below_trade)} {'sells' if len(below_trade) == 1 else 'sell'} below our own "
                         f"trade price, which means the retailer is "
                         f"pricing under what it pays us (diverted stock, or a promotion we aren't funding): "
                         + "; ".join(below_trade[:3]) + ".")
        if above_mrp:
            parts.append(f"{len(above_mrp)} {'sits' if len(above_mrp) == 1 else 'sit'} above MRP at every retailer, "
                         f"which is illegal at retail: "
                         + "; ".join(above_mrp[:3]) + ".")
        if over_listings:
            parts.append(f"Across all listings of these SKUs{where}, {over_listings} are priced above MRP.")
        return dict(status="ok", question=p["text"],
                    interpretation={"metric": "Our MRP vs lowest observed shelf price",
                                    "breakdown": f"top {n} SKUs by dispatch value",
                                    "period": period.label if period else "all data",
                                    "filters": {"city": city} if city else "none",
                                    "price source": "latest BazaarPulse scrape; in-stock listings preferred"},
                    answer=" ".join(parts),
                    columns=["SKU", "Dispatch value", "Our MRP", "Our trade price", "Lowest shelf price", "Retailer",
                             "vs MRP", "vs trade price", "Listings", "Status"], rows=rows, notes=p["notes"],
                    definition=M.METRICS["price_gap"].definition, caveat="", sql=None)

    def _unsupported(self, p, why):
        return dict(status="unsupported", question=p["text"], answer=why + " I would rather say so than guess.",
                    interpretation={k: v for k, v in (("metric", p["metric"] and M.METRICS[p["metric"]].label),
                                                      ("breakdown", p["by"])) if v},
                    suggestions=EXAMPLES, metrics=[m.label for m in M.METRICS.values() if m.synonyms])


def _pts(v, fmt, signed=True):
    s = "+" if signed and v > 0 else ""
    if fmt in ("pct", "pct_signed"):
        return f"{s}{v * 100:.2f} pts"
    if fmt == "per100":
        return f"{s}{v:.2f} per 100"
    if fmt == "inr":
        return (s if v > 0 else "") + M.inr(v)
    if fmt == "inr_per_case":
        return f"{s}₹{v:,.1f}/case"
    return f"{s}{v:,.1f}"
