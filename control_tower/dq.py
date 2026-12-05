"""Data-quality checks.

The brief says: you are not expected to fix the data, you are expected to notice.
Each check is counted from the data on every build (nothing is hard-coded), and
says how the control tower handles it, so a reader can see why our number may
differ from someone else's.
"""

# (id, area, severity, title, count_sql, denominator_sql, handling)
CHECKS = [
    ("DQ01", "Outlets", "high", "Test / migration outlets live in production (KP-2377)",
     "SELECT count(*) FROM dim_outlet WHERE is_test=1",
     "SELECT count(*) FROM dim_outlet",
     "Excluded from every metric."),
    ("DQ02", "Outlets", "medium", "Soft-deleted outlets still trading (is_deleted=1 with orders)",
     "SELECT count(*) FROM src.orders o JOIN dim_outlet t USING(outlet_id) WHERE t.is_deleted=1",
     "SELECT count(*) FROM src.orders",
     "Orders excluded, matching the application. Raw SQL that forgets this filter will disagree with us."),
    ("DQ03", "Outlets", "medium", "Duplicate outlet records (same GST + phone) (KP-2211)",
     "SELECT count(*) FROM (SELECT gst_number, contact_phone FROM src.outlets GROUP BY 1,2 HAVING count(*)>1)",
     None, "Duplicates found are test or deleted rows, so already excluded. Name look-alikes are distinct outlets and are not merged."),
    ("DQ04", "Outlets", "medium", "Orders from CLOSED outlets dated after their closure date",
     "SELECT count(*) FROM src.orders o JOIN src.outlets t USING(outlet_id) WHERE t.status='CLOSED' AND o.order_date > t.closed_date",
     "SELECT count(*) FROM src.orders",
     "Kept in totals (goods moved); closed outlets are excluded from outlet rankings."),
    ("DQ05", "Outlets", "low", "City spelled more than one way (KP-2288)",
     "SELECT count(*) FROM src.outlets WHERE lower(city) IN ('bangalore','new delhi')",
     "SELECT count(*) FROM src.outlets",
     "Conformed: Bangalore->Bengaluru, New Delhi->Delhi."),
    ("DQ06", "Orders", "high", "PARTNER_API order net value inflated vs gross-discount+tax (KP-2301)",
     "SELECT count(*) FROM src.orders WHERE source_system='PARTNER_API' AND abs(order_value_net_inr-(order_value_gross_inr-discount_amount_inr+tax_amount_inr))>1",
     "SELECT count(*) FROM src.orders WHERE source_system='PARTNER_API'",
     "Header net value is never used; all value comes from order lines."),
    ("DQ07", "Orders", "high", "Order lines booked in EACH rather than CASE (KP-2340)",
     "SELECT count(*) FROM src.order_lines WHERE qty_uom<>'CASE'",
     "SELECT count(*) FROM src.order_lines",
     "Every line converted to both cases and eaches using case_pack_at_order."),
    ("DQ08", "Orders", "high", "Order lines delivered in full",
     "SELECT count(*) FROM src.order_lines WHERE delivered_qty >= ordered_qty",
     "SELECT count(*) FROM src.order_lines",
     "Zero means strict OTIF is 0% everywhere; OTIF uses a 95% in-full tolerance (config)."),
    ("DQ09", "Orders", "medium", "OPEN orders with delivered quantity but no delivery note",
     "SELECT count(DISTINCT o.order_id) FROM src.orders o JOIN src.order_lines l USING(order_id) WHERE o.order_status='OPEN' AND l.delivered_qty>0",
     "SELECT count(*) FROM src.orders WHERE order_status='OPEN'",
     "OPEN orders excluded from service metrics."),
    ("DQ10", "Orders", "medium", "Discontinued SKUs ordered after discontinuation",
     "SELECT count(*) FROM src.order_lines l JOIN src.orders o USING(order_id) JOIN src.products p USING(product_id) WHERE p.discontinued_date IS NOT NULL AND o.order_date > p.discontinued_date",
     "SELECT count(*) FROM src.order_lines",
     "Reported (ask: 'which outlets ordered a discontinued SKU')."),
    ("DQ11", "Orders", "medium", "Promo code used outside the promotion's dates",
     "SELECT count(*) FROM src.orders o JOIN src.promotions p USING(promo_code) WHERE o.order_date NOT BETWEEN p.start_date AND p.end_date",
     "SELECT count(*) FROM src.orders WHERE promo_code IS NOT NULL",
     "Reported as commercial leakage; not netted off anything."),
    ("DQ12", "Orders", "medium", "Credit-hold orders delivered anyway",
     "SELECT count(*) FROM src.orders WHERE credit_hold_flag=1 AND order_status IN ('DELIVERED','PARTIAL')",
     "SELECT count(*) FROM src.orders WHERE credit_hold_flag=1",
     "Reported only."),
    ("DQ13", "Orders", "low", "created_at stored in three formats across source systems",
     "SELECT count(DISTINCT CASE WHEN created_at LIKE '%Z' THEN 'iso_utc' WHEN created_at LIKE '__/__/____%' THEN 'dmy' ELSE 'iso_local' END) FROM src.orders",
     None, "Not used; order_date and requested_delivery_date are consistent."),
    ("DQ14", "Deliveries", "high", "Arrival timestamp disagrees with delay_minutes / arrives before dispatch",
     "SELECT count(*) FROM src.deliveries WHERE telematics_vendor='TELEMATICS_A' AND actual_arrival < dispatch_datetime",
     "SELECT count(*) FROM src.deliveries WHERE telematics_vendor='TELEMATICS_A'",
     "Timestamps ignored; delay_minutes is used (it matches failure_reason_code exactly at >120 min). Count shown is vendor A only, where formats are comparable."),
    ("DQ15", "Cold chain", "high", "Excursion flag doesn't track the temperature sensor",
     "SELECT count(*) FROM src.deliveries WHERE temperature_excursion_flag=1 AND max_temp_celsius <= 8",
     "SELECT count(*) FROM src.deliveries WHERE temperature_excursion_flag=1",
     "Vendor flag is the system of record; sensor-derived breaches shown alongside."),
    ("DQ16", "Cold chain", "high", "Chilled loads dispatched on non-reefer routes",
     "SELECT count(*) FROM f_delivery WHERE chilled_load=1 AND reefer_route=0",
     "SELECT count(*) FROM f_delivery WHERE chilled_load=1",
     "Reported as a cold-chain risk in its own right."),
    ("DQ17", "Cold chain", "medium", "Frozen SKUs mastered as CHILLED band",
     "SELECT count(*) FROM src.products WHERE category='Frozen' AND storage_temp_band<>'FROZEN'",
     "SELECT count(*) FROM src.products WHERE category='Frozen'",
     "Frozen treated as chilled for 'chilled deliveries' (is_chilled=1)."),
    ("DQ18", "Inventory", "medium", "Batch expiry further away than the product's whole shelf life",
     "SELECT count(*) FROM f_inventory WHERE expiry_beyond_life=1",
     "SELECT count(*) FROM f_inventory",
     "Near-expiry uses batch expiry_date as given; flagged as unreliable for short-life SKUs."),
    ("DQ19", "Returns", "high", "Credit notes raised against CANCELLED orders (nothing delivered)",
     "SELECT count(*) FROM src.returns_credit_notes c JOIN src.orders o USING(order_id) WHERE o.order_status='CANCELLED'",
     "SELECT count(*) FROM src.returns_credit_notes",
     "Counted in leakage and called out separately."),
    ("DQ20", "Returns", "medium", "Returned quantity exceeds delivered quantity",
     "SELECT count(*) FROM src.returns_credit_notes c JOIN src.order_lines l USING(order_line_id) WHERE abs(c.return_qty) > l.delivered_qty",
     "SELECT count(*) FROM src.returns_credit_notes",
     "Reported only."),
    ("DQ21", "Returns", "low", "Negative return quantities from one upstream feed (KP-2402)",
     "SELECT count(*) FROM src.returns_credit_notes WHERE return_qty < 0",
     "SELECT count(*) FROM src.returns_credit_notes",
     "abs(qty) used."),
    ("DQ22", "Returns", "low", "approval_date never populated, even on APPROVED notes",
     "SELECT count(*) FROM src.returns_credit_notes WHERE status='APPROVED' AND approval_date IS NULL",
     "SELECT count(*) FROM src.returns_credit_notes WHERE status='APPROVED'",
     "Approval ageing cannot be measured."),
    ("DQ23", "Products", "low", "Pack-size unit label contradicts unit weight (e.g. 'Buns 750 KG')",
     "SELECT count(*) FROM src.products WHERE pack_size_uom='KG' AND unit_weight_grams < 2000",
     "SELECT count(*) FROM src.products WHERE pack_size_uom='KG'",
     "Unit label ignored for competitor matching; numeric size used."),
]


def run_checks(con, as_of):
    con.execute("""CREATE TABLE dq_findings (id TEXT PRIMARY KEY, area TEXT, severity TEXT,
                   title TEXT, count INTEGER, denominator INTEGER, handling TEXT)""")
    rows = []
    for cid, area, sev, title, num_sql, den_sql, handling in CHECKS:
        n = con.execute(num_sql).fetchone()[0]
        d = con.execute(den_sql).fetchone()[0] if den_sql else None
        rows.append((cid, area, sev, title, n, d, handling))
    con.executemany("INSERT INTO dq_findings VALUES (?,?,?,?,?,?,?)", rows)

    # Reconciliation: how 511k source lines become the fill-rate population.
    con.execute("CREATE TABLE reconciliation (step INTEGER, label TEXT, lines INTEGER)")
    steps = [
        ("All order lines in source", "SELECT count(*) FROM src.order_lines"),
        ("minus test outlets", "SELECT count(*) FROM src.order_lines l JOIN src.orders o USING(order_id) JOIN dim_outlet t USING(outlet_id) WHERE t.is_test=1"),
        ("minus soft-deleted outlets", "SELECT count(*) FROM src.order_lines l JOIN src.orders o USING(order_id) JOIN dim_outlet t USING(outlet_id) WHERE t.is_test=0 AND t.is_deleted=1"),
        (f"minus lines due after as-of date {as_of}", "SELECT count(*) FROM src.order_lines l JOIN src.orders o USING(order_id) JOIN dim_outlet t USING(outlet_id) WHERE t.in_scope=1 AND o.requested_delivery_date > (SELECT value FROM meta WHERE key='as_of')"),
        ("minus OPEN orders", "SELECT count(*) FROM f_line WHERE order_status='OPEN'"),
        ("minus cancellations that are not a service failure", "SELECT count(*) FROM f_line WHERE order_status='CANCELLED' AND in_fill=0"),
        ("= fill-rate population", "SELECT count(*) FROM f_line WHERE in_fill=1"),
    ]
    for i, (label, sql) in enumerate(steps):
        con.execute("INSERT INTO reconciliation VALUES (?,?,?)", (i, label, con.execute(sql).fetchone()[0]))
    con.commit()
    return len(rows)
