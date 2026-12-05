"""Build the analytical mart from the operational database.

The source is opened read-only and never modified. Every exclusion and unit
conversion happens here, once, so the dashboard and the ask box cannot drift
apart (NOTES.md D-07..D-12).
"""
import sqlite3
import time
from pathlib import Path

from . import config

SCHEMA_EXT = """
CREATE TABLE IF NOT EXISTS f_freight (
  invoice_id TEXT PRIMARY KEY, carrier_id TEXT, carrier_name TEXT,
  warehouse_code TEXT, warehouse_id INTEGER, region_id INTEGER, route_code TEXT,
  invoice_date TEXT, service_date TEXT, month TEXT,
  base_inr REAL, fuel_inr REAL, detention_inr REAL, total_inr REAL,
  fuel_surcharge_pct REAL, status TEXT, temperature_controlled INTEGER,
  carrier_reefer_capable INTEGER, carrier_serves_region INTEGER,
  wh_matches_route INTEGER, distance_km REAL, weight_kg REAL,
  created_at_utc TEXT, created_at_ist TEXT);
CREATE TABLE IF NOT EXISTS freight_carriers (
  carrier_id TEXT PRIMARY KEY, name TEXT, mode TEXT, reefer_capable INTEGER,
  sla_hours INTEGER, regions TEXT);
CREATE TABLE IF NOT EXISTS f_price (
  listing_id INTEGER PRIMARY KEY, city TEXT, region_id INTEGER, retailer TEXT,
  title TEXT, variant TEXT, category TEXT, pack TEXT, shelf_price REAL,
  listed_mrp REAL, in_stock INTEGER, last_seen TEXT, product_id INTEGER,
  sku_code TEXT, match_method TEXT, our_mrp REAL, our_list_price REAL,
  gap_pct REAL, above_mrp INTEGER, below_trade INTEGER, source_url TEXT,
  scraped_at TEXT);
CREATE TABLE IF NOT EXISTS price_history (
  listing_id INTEGER, observed_on TEXT, price REAL,
  PRIMARY KEY (listing_id, observed_on));
CREATE TABLE IF NOT EXISTS sync_status (
  source TEXT PRIMARY KEY, state TEXT, started_at TEXT, finished_at TEXT,
  last_success_at TEXT, rows INTEGER, message TEXT);
"""


def ro_uri(path):
    """Read-only SQLite URI. as_uri() percent-encodes spaces and handles Windows drive letters."""
    return Path(path).resolve().as_uri() + "?mode=ro"


def connect(path=None, readonly=False):
    path = Path(path or config.MART_DB)
    if readonly:
        con = sqlite3.connect(ro_uri(path), uri=True, check_same_thread=False)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(path), uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def fy_label_sql(col):
    """SQL expression for Kestrel FY quarter label, e.g. 'FY27 Q1' (Apr-Jun 2026)."""
    m = f"CAST(strftime('%m',{col}) AS INTEGER)"
    y = f"CAST(strftime('%Y',{col}) AS INTEGER)"
    s = config.FY_START_MONTH
    fy = f"({y} + CASE WHEN {m} >= {s} AND {s} > 1 THEN 1 ELSE 0 END)"
    q = f"((({m} - {s} + 12) % 12) / 3 + 1)"
    return f"('FY' || substr({fy},3,2) || ' Q' || {q})"


def build(source_db=None, mart_db=None, log=print):
    source_db = Path(source_db or config.SOURCE_DB)
    mart_db = Path(mart_db or config.MART_DB)
    if not source_db.exists():
        raise FileNotFoundError(
            f"Source database not found at {source_db}.\n"
            "Copy kestrel_ops.db into ./data/ or pass --db /path/to/kestrel_ops.db")
    t0 = time.time()
    tmp = mart_db.with_suffix(".building")
    if tmp.exists():
        tmp.unlink()
    con = connect(tmp)
    con.execute("ATTACH DATABASE ? AS src", (ro_uri(source_db),))
    S = con.executescript
    q1 = lambda sql: con.execute(sql).fetchone()[0]

    as_of = q1("SELECT max(order_date) FROM src.orders")
    log(f"  source as-of date: {as_of}")
    fyq = fy_label_sql

    S(f"""
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE dim_region AS SELECT region_id, region_code, region_name, regional_manager, hq_city FROM src.regions;
    CREATE TABLE dim_warehouse AS
      SELECT w.warehouse_id, w.warehouse_code, w.warehouse_name, w.city, w.region_id, r.region_name
      FROM src.warehouses w JOIN src.regions r USING(region_id);
    CREATE TABLE dim_route AS
      SELECT route_id, route_code, route_name, warehouse_id, region_id, is_reefer, vehicle_type
      FROM src.routes;

    -- D-07: one place decides which outlets count
    CREATE TABLE dim_outlet AS
      SELECT outlet_id, outlet_code, outlet_name, channel, outlet_format, city AS city_raw,
        CASE lower(trim(city)) WHEN 'bangalore' THEN 'Bengaluru' WHEN 'new delhi' THEN 'Delhi'
             ELSE trim(city) END AS city,
        region_id, status, closed_date, is_deleted,
        CASE WHEN outlet_code LIKE 'TST%' OR upper(outlet_name) LIKE '%TEST%'
               OR upper(outlet_name) LIKE '%DO NOT USE%' OR upper(outlet_name) LIKE '%DUMMY%'
             THEN 1 ELSE 0 END AS is_test
      FROM src.outlets;
    ALTER TABLE dim_outlet ADD COLUMN in_scope INTEGER;
    ALTER TABLE dim_outlet ADD COLUMN rankable INTEGER;
    UPDATE dim_outlet SET in_scope = (is_test = 0 AND is_deleted = 0),
                          rankable = (is_test = 0 AND is_deleted = 0 AND status = 'ACTIVE');

    CREATE TABLE dim_product AS
      SELECT product_id, sku_code, product_name, brand,
        CASE WHEN product_name LIKE 'Kestrel Select %' THEN 'Kestrel Select' ELSE brand END AS brand_line,
        category, subcategory, pack_size_value, pack_size_uom, case_pack, mrp_inr, list_price_inr,
        is_chilled, storage_temp_band, shelf_life_days, abc_class, status, discontinued_date
      FROM src.products;
    """)

    # ---- order lines: the single source for fill rate and dispatch value (D-01, D-08, D-09)
    cancel_codes = ",".join(f"'{c}'" for c in config.SERVICE_FAILURE_CANCEL_CODES)
    S(f"""
    CREATE TABLE f_line AS
    SELECT l.order_line_id, l.order_id, o.order_date,
      o.requested_delivery_date AS commit_date,
      substr(o.requested_delivery_date,1,7) AS month,
      {fyq('o.requested_delivery_date')} AS fy_quarter,
      o.outlet_id, t.region_id, o.warehouse_id,
      (SELECT w.region_id FROM dim_warehouse w WHERE w.warehouse_id = o.warehouse_id) AS wh_region_id,
      o.route_id, o.channel, o.source_system, t.city,
      l.product_id, p.category, o.order_status, o.cancelled_reason_code AS cancel_code,
      l.qty_uom,
      CASE WHEN l.qty_uom='CASE' THEN l.ordered_qty ELSE l.ordered_qty*1.0/l.case_pack_at_order END AS ord_cases,
      CASE WHEN l.qty_uom='CASE' THEN l.delivered_qty ELSE l.delivered_qty*1.0/l.case_pack_at_order END AS del_cases,
      CASE WHEN l.qty_uom='CASE' THEN l.ordered_qty*l.case_pack_at_order ELSE l.ordered_qty END AS ord_each,
      CASE WHEN l.qty_uom='CASE' THEN l.delivered_qty*l.case_pack_at_order ELSE l.delivered_qty END AS del_each,
      l.line_value_inr AS ord_value,
      CASE WHEN l.ordered_qty>0 THEN l.line_value_inr*l.delivered_qty/l.ordered_qty ELSE 0 END AS del_value,
      l.short_reason_code AS short_reason,
      CASE WHEN o.order_status IN ('DELIVERED','PARTIAL')
             OR (o.order_status='CANCELLED' AND o.cancelled_reason_code IN ({cancel_codes}))
           THEN 1 ELSE 0 END AS in_fill,
      CASE WHEN p.discontinued_date IS NOT NULL AND o.order_date > p.discontinued_date THEN 1 ELSE 0 END AS after_discontinued,
      CASE WHEN t.status='CLOSED' AND o.order_date > t.closed_date THEN 1 ELSE 0 END AS after_closed
    FROM src.order_lines l
    JOIN src.orders o USING(order_id)
    JOIN dim_outlet t ON t.outlet_id = o.outlet_id AND t.in_scope = 1
    JOIN dim_product p ON p.product_id = l.product_id
    WHERE o.requested_delivery_date <= '{as_of}';
    ALTER TABLE f_line ADD COLUMN short_cases REAL;
    UPDATE f_line SET short_cases = CASE WHEN in_fill=1 THEN ord_cases - del_cases ELSE 0 END;
    CREATE INDEX ix_fl_date ON f_line(commit_date);
    CREATE INDEX ix_fl_order ON f_line(order_id);
    """)

    # ---- orders and deliveries (OTIF, on time, cold chain)
    S(f"""
    CREATE TABLE f_order AS
    SELECT l.order_id, min(l.commit_date) AS commit_date, min(l.month) AS month,
      min(l.fy_quarter) AS fy_quarter, l.outlet_id, l.region_id, l.warehouse_id, l.route_id, l.channel,
      sum(l.ord_cases) AS ord_cases, sum(l.del_cases) AS del_cases,
      sum(l.del_cases)/sum(l.ord_cases) AS fill,
      max(p.is_chilled) AS has_chilled
    FROM f_line l JOIN dim_product p USING(product_id)
    WHERE l.in_fill = 1 GROUP BY l.order_id;
    ALTER TABLE f_order ADD COLUMN delivery_id INTEGER;
    ALTER TABLE f_order ADD COLUMN delay_minutes INTEGER;
    ALTER TABLE f_order ADD COLUMN on_time INTEGER;
    ALTER TABLE f_order ADD COLUMN in_full INTEGER;
    ALTER TABLE f_order ADD COLUMN otif INTEGER;
    ALTER TABLE f_order ADD COLUMN otif_strict INTEGER;
    UPDATE f_order SET
      delivery_id = (SELECT d.delivery_id FROM src.deliveries d WHERE d.order_id = f_order.order_id),
      delay_minutes = (SELECT d.delay_minutes FROM src.deliveries d WHERE d.order_id = f_order.order_id);
    UPDATE f_order SET
      on_time = CASE WHEN delivery_id IS NOT NULL AND delay_minutes <= {config.ON_TIME_TOLERANCE_MIN} THEN 1 ELSE 0 END,
      in_full = CASE WHEN fill >= {config.IN_FULL_MIN_FILL} - 1e-9 THEN 1 ELSE 0 END;
    UPDATE f_order SET otif = on_time * in_full,
      otif_strict = on_time * (CASE WHEN fill >= 1 - 1e-9 THEN 1 ELSE 0 END);
    CREATE INDEX ix_fo_date ON f_order(commit_date);

    CREATE TABLE f_delivery AS
    SELECT d.delivery_id, d.order_id, o.requested_delivery_date AS commit_date,
      substr(o.requested_delivery_date,1,7) AS month, {fyq('o.requested_delivery_date')} AS fy_quarter,
      o.outlet_id, t.region_id, d.warehouse_id, d.route_id, o.channel,
      r.is_reefer AS reefer_route, fo.has_chilled AS chilled_load,
      d.temperature_excursion_flag AS excursion, d.max_temp_celsius AS max_temp,
      CASE WHEN fo.has_chilled=1 AND d.max_temp_celsius > {config.CHILLED_MAX_C} THEN 1 ELSE 0 END AS sensor_breach,
      d.delay_minutes, CASE WHEN d.delay_minutes > {config.LATE_THRESHOLD_MIN} THEN 1 ELSE 0 END AS late_2h,
      CASE WHEN d.delay_minutes <= {config.ON_TIME_TOLERANCE_MIN} THEN 1 ELSE 0 END AS on_time,
      d.failure_reason_code AS failure_reason, d.telematics_vendor AS vendor,
      fo.del_cases, d.returned_cases, d.pod_captured
    FROM src.deliveries d
    JOIN src.orders o USING(order_id)
    JOIN dim_outlet t ON t.outlet_id = o.outlet_id AND t.in_scope = 1
    JOIN dim_route r ON r.route_id = d.route_id
    JOIN f_order fo ON fo.order_id = d.order_id
    WHERE o.requested_delivery_date <= '{as_of}';
    CREATE INDEX ix_fd_date ON f_delivery(commit_date);
    """)

    # ---- returns and credit notes (D-10, KP-2402)
    S(f"""
    CREATE TABLE f_return AS
    SELECT c.return_id, c.credit_note_number, c.return_date,
      substr(c.return_date,1,7) AS month, {fyq('c.return_date')} AS fy_quarter,
      c.order_id, c.order_line_id, c.outlet_id, t.region_id, o.warehouse_id, o.route_id, o.channel,
      c.product_id, p.category, p.is_chilled, c.return_reason_code AS reason, c.status, c.disposition,
      abs(c.return_qty) AS qty, c.qty_uom,
      CASE WHEN c.qty_uom='CASE' THEN abs(c.return_qty) ELSE abs(c.return_qty)*1.0/l.case_pack_at_order END AS qty_cases,
      c.credit_note_value_inr AS value,
      CASE WHEN c.status IN ('APPROVED','PENDING') THEN 1 ELSE 0 END AS counted,
      CASE WHEN c.return_qty < 0 THEN 1 ELSE 0 END AS negative_qty_source,
      CASE WHEN o.order_status = 'CANCELLED' THEN 1 ELSE 0 END AS on_cancelled_order,
      CASE WHEN abs(c.return_qty) > l.delivered_qty THEN 1 ELSE 0 END AS exceeds_delivered
    FROM src.returns_credit_notes c
    JOIN src.order_lines l ON l.order_line_id = c.order_line_id
    JOIN src.orders o ON o.order_id = c.order_id
    JOIN dim_outlet t ON t.outlet_id = c.outlet_id AND t.in_scope = 1
    JOIN dim_product p ON p.product_id = c.product_id
    WHERE c.return_date <= '{as_of}';
    CREATE INDEX ix_fr_date ON f_return(return_date);
    """)

    # ---- inventory (D-12, F-04)
    S(f"""
    CREATE TABLE f_inventory AS
    SELECT i.snapshot_date, i.warehouse_id, w.region_id, i.product_id, p.category, p.is_chilled,
      i.batch_id, i.on_hand_cases, i.available_cases, i.damaged_cases, i.blocked_cases,
      i.expiry_date, CAST(julianday(i.expiry_date) - julianday(i.snapshot_date) AS INTEGER) AS days_to_expiry,
      p.list_price_inr * p.case_pack AS case_value,
      i.on_hand_cases * p.list_price_inr * p.case_pack AS value_on_hand,
      CASE WHEN julianday(i.expiry_date) - julianday(i.snapshot_date) > p.shelf_life_days THEN 1 ELSE 0 END AS expiry_beyond_life,
      i.ageing_bucket, i.storage_temp_celsius
    FROM src.inventory_snapshots i
    JOIN dim_product p USING(product_id)
    JOIN dim_warehouse w USING(warehouse_id)
    WHERE i.snapshot_date <= '{as_of}';
    ALTER TABLE f_inventory ADD COLUMN near_expiry INTEGER;
    UPDATE f_inventory SET near_expiry = CASE WHEN days_to_expiry <= {config.NEAR_EXPIRY_DAYS} THEN 1 ELSE 0 END;
    CREATE INDEX ix_fi_date ON f_inventory(snapshot_date);
    """)
    con.executescript(SCHEMA_EXT)

    meta = {
        "as_of": as_of,
        "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "source_db": str(source_db),
        "fy_start_month": str(config.FY_START_MONTH),
        "on_time_tolerance_min": str(config.ON_TIME_TOLERANCE_MIN),
        "in_full_min_fill": str(config.IN_FULL_MIN_FILL),
        "near_expiry_days": str(config.NEAR_EXPIRY_DAYS),
    }
    con.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    con.commit()

    from . import dq
    n = dq.run_checks(con, as_of)
    log(f"  data-quality checks recorded: {n}")
    con.execute("DETACH DATABASE src")
    con.commit()
    con.close()

    # Carry over previously synced external data so a rebuild doesn't blank the price/freight panels
    if mart_db.exists():
        _carry_over(mart_db, tmp)
    tmp.replace(mart_db)
    log(f"  mart built in {time.time() - t0:.1f}s -> {mart_db}")
    return mart_db


def _carry_over(old_path, new_path):
    con = sqlite3.connect(str(new_path), uri=True)
    con.execute("ATTACH DATABASE ? AS old", (ro_uri(old_path),))
    for table in ("f_freight", "freight_carriers", "f_price", "price_history", "sync_status"):
        try:
            con.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM old.{table}")
        except sqlite3.Error:
            pass  # schema changed between versions; the next sync repopulates it
    con.commit()
    con.execute("DETACH DATABASE old")
    con.close()
