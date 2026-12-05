"""A stdlib stand-in for the Kestrel Logistics Partner API, for tests and offline demos.

It reproduces the contract that matters to the client: X-API-Key auth, cursor
pagination at 200 per page, 429 + Retry-After and 503 chaos, slow first page,
paise amounts. By default it generates its own small deterministic data set.
Pass --pack-server /path/to/partner_api/server.py to replay that file's own
invoice generator (data-generation code only), which gives byte-identical data
to the real mock without needing FastAPI installed.

    python3 tests/fake_partner_api.py --port 8088 [--pack-server PATH] [--chaos 0.15]
"""
import argparse
import datetime as dt
import hashlib
import json
import random
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_KEY = "kp_live_7f3a9c21"


def builtin_generator(total):
    carriers = [
        {"carrier_id": "CR-101", "name": "Alpha Haul", "mode": "SURFACE", "reefer_capable": True,
         "sla_hours": 24, "regions": ["West", "Central"]},
        {"carrier_id": "CR-102", "name": "Beta Roadways", "mode": "SURFACE", "reefer_capable": False,
         "sla_hours": 36, "regions": ["North"]},
    ]

    def h(*parts):
        return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16)

    def invoice(i):
        d = dt.date(2025, 1, 1) + dt.timedelta(days=h("d", i) % 540)
        c = carriers[h("c", i) % 2]
        return {"invoice_id": f"FI-{i:07d}", "carrier_id": c["carrier_id"], "carrier_name": c["name"],
                "warehouse_code": f"WH{h('w', i) % 8 + 1:02d}", "route_code": f"RT{h('r', i) % 140 + 1:04d}",
                "invoice_date": d.isoformat(), "service_date": d.isoformat(),
                "amount": 10_000 + h("a", i) % 5_000_000, "currency": "INR",
                "fuel_surcharge_pct": 5.0, "detention_charge": 0, "distance_km": 50.0, "weight_kg": 500.0,
                "temperature_controlled": False, "status": "PAID",
                "created_at_utc": f"{d.isoformat()}T10:00:00Z"}
    return carriers, invoice


def pack_generator(server_py):
    """Exec only the data-generation section of the pack's server.py (no FastAPI needed)."""
    src = open(server_py).read()
    ns = {"dt": dt, "hashlib": hashlib}
    exec(src[src.index("CARRIERS = ["):src.index("def _auth")], ns)
    return ns["CARRIERS"], ns["_invoice"], ns["TOTAL_INVOICES"]


def make_handler(carriers, invoice, total, chaos, slow_first, forced=()):
    forced = list(forced)  # status codes returned, in order, before random chaos applies (deterministic tests)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, code, body, headers=None):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            if u.path == "/v1/health":
                return self._json(200, {"status": "ok"})
            if self.headers.get("X-API-Key") != API_KEY:
                return self._json(401, {"detail": "Invalid or missing X-API-Key"})
            if u.path == "/v1/carriers":
                return self._json(200, {"data": carriers, "count": len(carriers)})
            if u.path == "/v1/freight_invoices":
                if forced:
                    code = forced.pop(0)
                    if code == 429:
                        return self._json(429, {"error": "rate_limited"}, {"Retry-After": "1"})
                    return self._json(code, {"error": "upstream_unavailable"})
                r = random.random()
                if r < chaos * 0.74:
                    return self._json(429, {"error": "rate_limited"}, {"Retry-After": "1"})
                if r < chaos:
                    return self._json(503, {"error": "upstream_unavailable"})
                start = int(q["cursor"].split("_")[-1]) if q.get("cursor") else 0
                if start == 0 and slow_first:
                    time.sleep(slow_first)
                limit = min(int(q.get("limit", 200)), 200)
                rows, i = [], start
                while len(rows) < limit and i < total:
                    inv = invoice(i)
                    i += 1
                    if q.get("from") and inv["invoice_date"] < q["from"]:
                        continue
                    if q.get("to") and inv["invoice_date"] > q["to"]:
                        continue
                    rows.append(inv)
                return self._json(200, {"data": rows, "next_cursor": f"cur_{i}" if i < total else None,
                                        "page_size": len(rows), "total_estimate": total})
            return self._json(404, {"detail": "not found"})
    return H


def serve(port=0, pack_server=None, total=1000, chaos=0.15, slow_first=0.0, forced=()):
    if pack_server:
        carriers, invoice, total = pack_generator(pack_server)
    else:
        carriers, invoice = builtin_generator(total)
    srv = ThreadingHTTPServer(("127.0.0.1", port), make_handler(carriers, invoice, total, chaos, slow_first, forced))
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8088)
    ap.add_argument("--pack-server")
    ap.add_argument("--total", type=int, default=1000)
    ap.add_argument("--chaos", type=float, default=0.15)
    a = ap.parse_args()
    s = serve(a.port, a.pack_server, a.total, a.chaos, slow_first=1.0)
    print(f"fake partner API on http://127.0.0.1:{s.server_address[1]} (Ctrl-C to stop)")
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.shutdown()
