"""Kestrel Logistics Partner API client (NOTES.md D-11, F-14..F-16).

Contract quirks handled here:
  * ~1 in 9 requests -> 429 with Retry-After; ~1 in 25 -> 503. Both retried with backoff.
  * Cursor pagination; the walk is checkpointed so a crash resumes instead of restarting.
  * A cursor that does not advance aborts the walk (the "never terminates" failure mode).
  * `amount` and `detention_charge` are paise; timestamps are UTC.
  * A partial walk is never published: rows land in staging and are swapped into
    f_freight only when the walk completes, so freight-per-case is never silently low.
"""
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from . import config
from .jobs import record_status

MAX_ATTEMPTS = 8


class PartnerAPIError(RuntimeError):
    pass


class Client:
    def __init__(self, base_url=None, api_key=None, log=print, sleep=time.sleep):
        self.base = (base_url or config.PARTNER_API_URL).rstrip("/")
        self.key = api_key or config.PARTNER_API_KEY
        self.log = log
        self.sleep = sleep
        self.stats = {"requests": 0, "429": 0, "503": 0, "errors": 0}

    def get(self, path, **params):
        params = {k: v for k, v in params.items() if v is not None}
        url = f"{self.base}{path}" + (f"?{urllib.parse.urlencode(params)}" if params else "")
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self.stats["requests"] += 1
            req = urllib.request.Request(url, headers={"X-API-Key": self.key, "Accept": "application/json",
                                                       "User-Agent": config.USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    raise PartnerAPIError("401 from partner API: check KP_API_KEY") from e
                if e.code == 429:
                    self.stats["429"] += 1
                    wait = _retry_after(e.headers.get("Retry-After"), attempt)
                elif e.code >= 500:
                    self.stats["503"] += 1
                    wait = _backoff(attempt)
                else:
                    raise PartnerAPIError(f"HTTP {e.code} for {url}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                self.stats["errors"] += 1
                if attempt == 1 and isinstance(getattr(e, "reason", None), ConnectionRefusedError):
                    raise PartnerAPIError(f"partner API not reachable at {self.base}") from e
                wait = _backoff(attempt)
            if attempt == MAX_ATTEMPTS:
                break
            self.sleep(wait)
        raise PartnerAPIError(f"gave up on {url} after {MAX_ATTEMPTS} attempts")


def _retry_after(header, attempt):
    try:
        return min(float(header), 30.0)
    except (TypeError, ValueError):
        return _backoff(attempt)


def _backoff(attempt):
    return min(2 ** (attempt - 1), 30) * (0.5 + random.random() / 2)


STAGING_DDL = """
CREATE TABLE IF NOT EXISTS freight_staging (invoice_id TEXT PRIMARY KEY, payload TEXT);
CREATE TABLE IF NOT EXISTS freight_checkpoint (id INTEGER PRIMARY KEY CHECK (id=1),
  cursor TEXT, pages INTEGER, started_at TEXT, total_estimate INTEGER);
"""


def walk_invoices(con, client, log=print, limit=200, date_from=None, date_to=None, resume=True):
    """Walk /v1/freight_invoices into freight_staging. Returns (rows_staged, pages)."""
    con.executescript(STAGING_DDL)
    cp = con.execute("SELECT cursor, pages, total_estimate FROM freight_checkpoint WHERE id=1").fetchone()
    if cp and resume and cp[0]:
        cursor, pages = cp[0], cp[1]
        log(f"  resuming freight walk at {cursor} (page {pages})")
    else:
        with con:
            con.execute("DELETE FROM freight_staging")
            con.execute("DELETE FROM freight_checkpoint")
        cursor, pages = None, 0
    seen_cursors = set()
    max_pages = None
    while True:
        page = client.get("/v1/freight_invoices", cursor=cursor, limit=limit,
                          **{"from": date_from, "to": date_to})
        total = page.get("total_estimate") or 0
        max_pages = max_pages or (total // max(limit, 1) + 5) * 2
        rows = page.get("data") or []
        nxt = page.get("next_cursor")
        pages += 1
        with con:
            con.executemany("INSERT OR REPLACE INTO freight_staging VALUES (?,?)",
                            [(r["invoice_id"], json.dumps(r)) for r in rows])
            con.execute("INSERT OR REPLACE INTO freight_checkpoint VALUES (1,?,?,?,?)",
                        (nxt, pages, time.strftime("%Y-%m-%d %H:%M:%S"), total))
        if pages % 25 == 0:
            n = con.execute("SELECT count(*) FROM freight_staging").fetchone()[0]
            log(f"  page {pages}: {n} invoices staged (429s {client.stats['429']}, 5xx {client.stats['503']})")
        if not nxt:
            break
        if nxt in seen_cursors or nxt == cursor:
            raise PartnerAPIError(f"cursor did not advance ({nxt}); aborting to avoid an endless walk")
        if pages > max_pages:
            raise PartnerAPIError(f"walk exceeded {max_pages} pages; aborting")
        seen_cursors.add(nxt)
        cursor = nxt
    staged = con.execute("SELECT count(*) FROM freight_staging").fetchone()[0]
    return staged, pages, total


def publish(con, carriers):
    """Transform staged invoices and swap them into f_freight atomically."""
    car = {c["carrier_id"]: c for c in carriers}
    wh = {r["warehouse_code"]: (r["warehouse_id"], r["region_id"], r["region_name"])
          for r in con.execute("SELECT * FROM dim_warehouse")}
    route_wh = {r["route_code"]: r["warehouse_id"] for r in con.execute("SELECT * FROM dim_route")}
    out = []
    for (payload,) in con.execute("SELECT payload FROM freight_staging"):
        r = json.loads(payload)
        base = r["amount"] / 100.0                         # paise -> rupees (F-14)
        fuel = base * (r.get("fuel_surcharge_pct") or 0) / 100.0
        det = (r.get("detention_charge") or 0) / 100.0      # assumed paise, same as amount
        w = wh.get(r["warehouse_code"], (None, None, None))
        c = car.get(r["carrier_id"], {})
        utc = r.get("created_at_utc")
        ist = None
        if utc:
            ist = (datetime.strptime(utc.rstrip("Z"), "%Y-%m-%dT%H:%M:%S") + timedelta(hours=5, minutes=30)
                   ).strftime("%Y-%m-%d %H:%M:%S")
        out.append((r["invoice_id"], r["carrier_id"], r.get("carrier_name"), r["warehouse_code"], w[0], w[1],
                    r.get("route_code"), r.get("invoice_date"), r.get("service_date"),
                    (r.get("service_date") or "")[:7], base, fuel, det, base + fuel + det,
                    r.get("fuel_surcharge_pct"), r.get("status"), int(bool(r.get("temperature_controlled"))),
                    int(bool(c.get("reefer_capable"))), int(w[2] in (c.get("regions") or [])),
                    int(route_wh.get(r.get("route_code")) == w[0]), r.get("distance_km"), r.get("weight_kg"),
                    utc, ist))
    with con:
        con.execute("DELETE FROM f_freight")
        con.executemany(f"INSERT INTO f_freight VALUES ({','.join('?' * 24)})", out)
        con.execute("DELETE FROM freight_carriers")
        con.executemany("INSERT INTO freight_carriers VALUES (?,?,?,?,?,?)",
                        [(c["carrier_id"], c["name"], c.get("mode"), int(bool(c.get("reefer_capable"))),
                          c.get("sla_hours"), ",".join(c.get("regions") or [])) for c in carriers])
        con.execute("DELETE FROM freight_staging")
        con.execute("DELETE FROM freight_checkpoint")
    return len(out)


def run(con, base_url=None, api_key=None, log=print, client=None):
    client = client or Client(base_url, api_key, log=log)
    record_status(con, "partner_api", "running", message=f"walking invoices at {client.base}")
    t0 = time.time()
    try:
        carriers = client.get("/v1/carriers")["data"]
        staged, pages, total = walk_invoices(con, client, log=log)
        if total and staged < total:
            raise PartnerAPIError(f"walk finished with {staged} of ~{total} invoices; not publishing")
        n = publish(con, carriers)
        s = client.stats
        msg = (f"{n} invoices, {pages} pages in {time.time() - t0:.0f}s; "
               f"{s['requests']} requests, {s['429']} rate-limited, {s['503']} 5xx retried")
        record_status(con, "partner_api", "ok", rows=n, message=msg, success=True)
        log("  " + msg)
        return n
    except PartnerAPIError as e:
        record_status(con, "partner_api", "error", message=f"{e}. Showing last complete copy if any; "
                                                           "the next sync resumes from the checkpoint.")
        log(f"  partner API: {e}")
        return None
