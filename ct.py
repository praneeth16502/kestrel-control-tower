#!/usr/bin/env python3
"""Kestrel control tower: one entry point, standard library only.

    python3 ct.py up --pack /path/to/FDE_Assignment_Pack     # everything, then open http://localhost:8000
    python3 ct.py ask "why did fill rate drop in the West last week"

Run `python3 ct.py -h` for the other commands.
"""
import argparse
import atexit
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

if sys.version_info < (3, 9):
    sys.exit("Python 3.9 or newer is required (you have %s)." % sys.version.split()[0])

# Progress lines must appear immediately even when output goes to a file or a pipe (`ct.py up > log`).
sys.stdout.reconfigure(line_buffering=True)
sys.stderr.reconfigure(line_buffering=True)

from control_tower import config  # noqa: E402

CHILDREN = []


def _reachable(url, timeout=2):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status < 500
    except Exception:
        return False


def _spawn(cmd, name, cwd=None):
    # Child output goes to a file, not a pipe: the pack's servers log every request, and an unread
    # pipe fills after a few syncs and blocks them mid-walk.
    logs = config.VAR / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f"{name}.log"
    with open(log, "ab") as fh:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=fh, stderr=subprocess.STDOUT)
    p.log_path = log
    CHILDREN.append(p)
    return p


@atexit.register
def _cleanup():
    for p in CHILDREN:
        if p.poll() is None:
            p.terminate()


def resolve(args):
    pack = Path(args.pack).expanduser().resolve() if getattr(args, "pack", None) else (
        Path(os.environ["KESTREL_PACK"]).expanduser().resolve() if os.environ.get("KESTREL_PACK") else None)
    if getattr(args, "db", None):
        config.SOURCE_DB = Path(args.db).expanduser().resolve()
    elif pack and (pack / "data" / "kestrel_ops.db").exists() and not config.SOURCE_DB.exists():
        config.SOURCE_DB = pack / "data" / "kestrel_ops.db"
    return pack


def cmd_build(args):
    resolve(args)
    from control_tower import build
    print(f"Building analytical mart from {config.SOURCE_DB}")
    build.build()


def ensure_built(args):
    from control_tower import build
    src, mart = config.SOURCE_DB, config.MART_DB
    if args.rebuild or not mart.exists() or (src.exists() and src.stat().st_mtime > mart.stat().st_mtime):
        print(f"Building analytical mart from {src}")
        build.build()
    else:
        print(f"Using existing mart {mart} (pass --rebuild to rebuild)")


def start_sources(pack):
    """Start the pack's static site and mock API if they aren't already running."""
    if not _reachable(config.SITE_URL + "/robots.txt"):
        site = pack and pack / "bazaarpulse_site"
        if site and site.is_dir() and config.SITE_URL.startswith("http://localhost:"):
            port = config.SITE_URL.rsplit(":", 1)[1]
            _spawn([sys.executable, "-m", "http.server", port, "--bind", "127.0.0.1", "--directory", str(site)],
                   "bazaarpulse_site")
            for _ in range(20):
                if _reachable(config.SITE_URL + "/robots.txt"):
                    print(f"  started BazaarPulse site from {site} on {config.SITE_URL}")
                    break
                time.sleep(0.25)
        else:
            print(f"  BazaarPulse not reachable at {config.SITE_URL} and no --pack given; price panel will wait")
    if not _reachable(config.PARTNER_API_URL + "/v1/health"):
        server = pack and pack / "partner_api" / "server.py"
        if server and server.exists():
            p = _spawn([sys.executable, str(server)], "partner_api")
            for _ in range(40):
                if _reachable(config.PARTNER_API_URL + "/v1/health"):
                    print(f"  started partner API from {server}")
                    break
                if p.poll() is not None:
                    err = p.log_path.read_text(errors="replace")[-4000:]
                    hint = " (it needs: pip install fastapi uvicorn)" if "ModuleNotFoundError" in err else ""
                    print(f"  partner API could not start{hint}; freight panel will show as unavailable "
                          f"(details: {p.log_path})")
                    break
                time.sleep(0.25)
        else:
            print(f"  partner API not reachable at {config.PARTNER_API_URL}; freight panel will wait")


def needs_sync(source, max_age_h=24):
    from control_tower import build
    con = build.connect()
    try:
        r = con.execute("SELECT last_success_at, state FROM sync_status WHERE source=?", (source,)).fetchone()
    finally:
        con.close()
    if not r or not r[0]:
        return True
    if r[1] in ("running", "error"):
        # A previous run was interrupted (Ctrl-C) or failed: resume from its checkpoint now,
        # otherwise the page would show "syncing now" forever.
        return True
    import calendar
    t = calendar.timegm(time.strptime(r[0], "%Y-%m-%d %H:%M:%S UTC"))
    return (time.time() - t) > max_age_h * 3600


def cmd_up(args):
    pack = resolve(args)
    if not config.SOURCE_DB.exists() and not config.MART_DB.exists():
        sys.exit(f"Can't find kestrel_ops.db. Put it in ./data/, or run with --pack /path/to/the/unzipped/pack "
                 f"or --db /path/to/kestrel_ops.db")
    ensure_built(args)
    from control_tower import build, freight, jobs, scrape, server
    if not args.no_sync:
        start_sources(pack)
        if args.resync or needs_sync("bazaarpulse"):
            jobs.run_in_background("prices", lambda log: scrape.run(build.connect(), log=log))
        if args.resync or needs_sync("partner_api"):
            jobs.run_in_background("freight", lambda log: freight.run(build.connect(), log=log))
    con = build.connect()
    regions = [r[0] for r in con.execute("SELECT region_name FROM dim_region")]
    con.close()
    import threading
    threading.Thread(target=server.warm, args=(regions,), daemon=True).start()  # first click is fast; serve now
    if args.open:
        import webbrowser
        webbrowser.open(f"http://localhost:{args.port}")
    server.serve(args.host, args.port)


def cmd_serve(args):
    from control_tower import server
    if not config.MART_DB.exists():
        sys.exit("No mart yet. Run: python3 ct.py build --db /path/to/kestrel_ops.db")
    server.serve(args.host, args.port)


def cmd_scrape(args):
    from control_tower import build, scrape
    if args.site:
        config.SITE_URL = args.site
    scrape.run(build.connect())


def cmd_freight(args):
    from control_tower import build, freight
    if args.api:
        config.PARTNER_API_URL = args.api
    freight.run(build.connect())


def cmd_ask(args):
    from control_tower import ask, build
    r = ask.Asker(build.connect()).ask(" ".join(args.question), region=args.region)
    print("\nI read this as:", r.get("interpretation"))
    print("\n" + r["answer"] + "\n")
    for n in r.get("notes") or []:
        print("  note:", n)
    if r.get("rows"):
        widths = [max(len(str(x)) for x in col) for col in zip(r["columns"], *r["rows"])]
        for row in [r["columns"]] + r["rows"][:25]:
            print("  " + "  ".join(str(c).ljust(w) for c, w in zip(row, widths)))
    for t in r.get("tables") or []:
        print(f"\n  {t['title']}")
        for row in [t["columns"]] + t["rows"][:6]:
            print("   ", " | ".join(map(str, row)))
    if r.get("suggestions"):
        print("  Try:", *r["suggestions"], sep="\n   - ")


def cmd_check(args):
    from control_tower import build
    con = build.connect()
    print("\nReconciliation (order lines):")
    for r in con.execute("SELECT label, lines FROM reconciliation ORDER BY step"):
        print(f"  {r[0]:<55}{r[1]:>10,}")
    print("\nData-quality findings:")
    for r in con.execute("SELECT id, severity, title, count, denominator FROM dq_findings"):
        print(f"  {r[0]} {r[1]:<6} {r[3]:>8,}{(' / ' + format(r[4], ',')) if r[4] else '':<12} {r[2]}")
    print("\nExternal sources:")
    for r in con.execute("SELECT source, state, last_success_at, message FROM sync_status"):
        print(f"  {r[0]:<12} {r[1]:<8} {r[2] or 'never'}  {r[3] or ''}")


def main():
    ap = argparse.ArgumentParser(description="Kestrel supply chain control tower")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--pack", help="unzipped assessment pack (finds the DB, site and API inside it)")
        p.add_argument("--db", help="path to kestrel_ops.db (default ./data/kestrel_ops.db or $KESTREL_DB)")

    p = sub.add_parser("up", help="build if needed, start syncs in the background, serve the dashboard")
    common(p)
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1", help="bind address (default localhost only: there is no auth)")
    p.add_argument("--rebuild", action="store_true", help="rebuild the mart even if it looks current")
    p.add_argument("--resync", action="store_true", help="re-scrape prices and re-pull freight now")
    p.add_argument("--no-sync", action="store_true", help="don't touch external sources")
    p.add_argument("--open", action="store_true", help="open a browser tab")
    p.set_defaults(fn=cmd_up)

    p = sub.add_parser("build", help="(re)build the analytical mart from the operational DB")
    common(p)
    p.set_defaults(fn=cmd_build)

    p = sub.add_parser("serve", help="serve the dashboard from an existing mart")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("scrape", help="scrape BazaarPulse now")
    p.add_argument("--site", help=f"site URL (default {config.SITE_URL})")
    p.set_defaults(fn=cmd_scrape)

    p = sub.add_parser("freight", help="pull freight invoices from the partner API now")
    p.add_argument("--api", help=f"API base URL (default {config.PARTNER_API_URL})")
    p.set_defaults(fn=cmd_freight)

    p = sub.add_parser("ask", help="ask a question from the terminal")
    p.add_argument("question", nargs="+")
    p.add_argument("--region", help="answer as a regional manager would see it, e.g. West")
    p.set_defaults(fn=cmd_ask)

    p = sub.add_parser("check", help="print data-quality findings, reconciliation and sync status")
    p.set_defaults(fn=cmd_check)

    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
