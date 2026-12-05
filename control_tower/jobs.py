"""Sync status bookkeeping and background jobs (NOTES.md D-17).

Each external source records when it last ran and when it last succeeded, so a
panel can say "synced 3 min ago" or "unavailable; showing copy from ...", rather
than silently showing stale numbers.
"""
import threading
import traceback
from datetime import datetime, timezone

_lock = threading.Lock()


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def record_status(con, source, state, rows=None, message=None, success=False):
    with _lock, con:
        prev = con.execute("SELECT last_success_at, rows FROM sync_status WHERE source=?", (source,)).fetchone()
        last_ok = _now() if success else (prev[0] if prev else None)
        if rows is None and prev:
            rows = prev[1]
        started = _now() if state == "running" else None
        con.execute("""INSERT INTO sync_status(source,state,started_at,finished_at,last_success_at,rows,message)
                       VALUES (?,?,?,?,?,?,?)
                       ON CONFLICT(source) DO UPDATE SET state=excluded.state,
                         started_at=COALESCE(excluded.started_at, sync_status.started_at),
                         finished_at=excluded.finished_at, last_success_at=excluded.last_success_at,
                         rows=excluded.rows, message=excluded.message""",
                    (source, state, started, None if state == "running" else _now(), last_ok, rows, message))


def run_in_background(name, fn, *args, log=print, **kwargs):
    def target():
        try:
            fn(*args, log=lambda m: log(f"[{name}] {m.strip()}"), **kwargs)
        except Exception:  # a failed sync must never take the dashboard down
            log(f"[{name}] failed:\n{traceback.format_exc()}")
    t = threading.Thread(target=target, name=name, daemon=True)
    t.start()
    return t
