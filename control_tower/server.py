"""Stdlib HTTP server for the control tower (NOTES.md D-15).

Binds to 127.0.0.1 by default: this is client data and there is no auth (D-05).
"""
import json
import mimetypes
import os
import sqlite3
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import ask as ask_mod
from . import config
from . import dashboard as dash_mod
from . import metrics as M

STATIC = Path(__file__).resolve().parent / "static"
_cache = {}
_cache_lock = threading.Lock()


def _con():
    con = sqlite3.connect(str(config.MART_DB), check_same_thread=False, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def _version(con):
    st = con.execute("SELECT group_concat(source || coalesce(finished_at,'') || state) FROM sync_status").fetchone()[0]
    return f"{os.path.getmtime(config.MART_DB)}|{st}"


def dashboard_json(region):
    con = _con()
    try:
        key = (region or "", _version(con))
        with _cache_lock:
            if key in _cache:
                return _cache[key]
        data = dash_mod.Dashboard(con, region).build()
        body = json.dumps(data, default=str).encode()
        with _cache_lock:
            _cache.clear() if len(_cache) > 20 else None
            _cache[key] = body
        return body
    finally:
        con.close()


def trust_json():
    con = _con()
    try:
        dq = [dict(r) for r in con.execute("SELECT * FROM dq_findings ORDER BY CASE severity WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END, id")]
        rec = [dict(r) for r in con.execute("SELECT * FROM reconciliation ORDER BY step")]
        meta = dict(con.execute("SELECT key, value FROM meta").fetchall())
        syncs = [dict(r) for r in con.execute("SELECT * FROM sync_status")]
        defs = [{"key": m.key, "label": m.label, "definition": m.definition, "caveat": m.caveat,
                 "breakdowns": sorted(k for k, v in M.DIMS[m.fact].items() if v) if not m.composite else list(m.dims or [])}
                for m in M.METRICS.values() if m.synonyms]
        return json.dumps({"dq": dq, "reconciliation": rec, "meta": meta, "syncs": syncs, "definitions": defs}).encode()
    finally:
        con.close()


class Handler(BaseHTTPRequestHandler):
    server_version = "KestrelControlTower/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("CT_ACCESS_LOG"):
            super().log_message(fmt, *args)

    def _send(self, code, body, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text", "application/json", "application/javascript")) else ""))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        region = q.get("region") or None
        try:
            if u.path in ("/", "/index.html"):
                return self._static("index.html")
            if u.path.startswith("/static/"):
                return self._static(u.path[len("/static/"):])
            if u.path == "/api/health":
                return self._send(200, b'{"status":"ok"}')
            if u.path == "/api/dashboard":
                return self._send(200, dashboard_json(region))
            if u.path == "/api/trust":
                return self._send(200, trust_json())
            if u.path == "/api/status":
                con = _con()
                try:
                    body = json.dumps([dict(r) for r in con.execute("SELECT * FROM sync_status")]).encode()
                finally:
                    con.close()
                return self._send(200, body)
            if u.path == "/api/ask":
                text = (q.get("q") or "").strip()[:500]
                if not text:
                    return self._send(400, b'{"error":"empty question"}')
                con = _con()
                try:
                    res = ask_mod.Asker(con).ask(text, region=region)
                finally:
                    con.close()
                return self._send(200, json.dumps(res, default=str).encode())
            return self._send(404, b'{"error":"not found"}')
        except Exception:
            traceback.print_exc()
            return self._send(500, json.dumps({"error": "internal error; see server log"}).encode())

    def _static(self, rel):
        path = (STATIC / rel).resolve()
        if STATIC not in path.parents or not path.is_file():  # no path traversal
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        return self._send(200, path.read_bytes(), ctype)


def serve(host="127.0.0.1", port=8000, log=print):
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    log(f"\n  Control tower running at http://{'localhost' if host in ('127.0.0.1', '0.0.0.0') else host}:{port}\n"
        f"  (Ctrl-C to stop)\n")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log("  stopping")
    finally:
        httpd.server_close()


def warm(regions, log=print):
    """Pre-compute the front page so the first click is instant."""
    t = time.time()
    for r in [None] + list(regions):
        try:
            dashboard_json(r)
        except Exception:
            log(traceback.format_exc())
    log(f"  front page pre-computed for all {len(regions) + 1} views in {time.time() - t:.1f}s")
