# Kestrel Provisions: Supply Chain Control Tower

A morning briefing for Kestrel's supply chain team. It opens with one sentence on what matters, then a
ranked list of what to act on, each with its size and a small chart as evidence. A box answers plain-English
questions with the numbers behind them. Regional managers get the same page for their region.

![The front page: a one-line briefing, the ranked list of what to act on, and Q1 vital signs](docs/screenshot.png)

Read [`DECISIONS.md`](DECISIONS.md) first. [`NOTES.md`](NOTES.md) has the full decision log and every
data finding with counts; [`docs/DESIGN.md`](docs/DESIGN.md) is the UI spec.

## Run it (cold start)

**Requirements:** Python 3.9 or newer. **Nothing to install.** The app uses only the standard library.

```bash
git clone https://github.com/praneeth16502/kestrel-control-tower.git
cd kestrel-control-tower
unzip -q ~/Downloads/FDE_Assignment_Pack_Kestrel_v1.1.zip -d ../kestrel-pack   # the assessment pack, once
python3 ct.py up --pack ../kestrel-pack
```

`unzip` prints "stripped absolute path spec from /" and "conversion of failed". That comes from a stray
entry in the pack's zip; every file still extracts correctly.

Then open **http://localhost:8000** in any browser. The page works offline and needs no sign-in; it
listens on your machine only.

**What to try first** (about two minutes):
1. Read the sentence at the top, then the list under "Act on these first". The big number on the right of
   each item is its size; the small chart is the evidence.
2. Click **Explain this** on the first item. The answer starts with one sentence, then shows the breakdown.
3. Type your own question in the box, for example *why did fill rate drop in the West last week*, or
   *which five outlets had the lowest case fill last month*. Each answer says how it read the question.
4. Switch region with the buttons at the top right, then open **Data trust** to see how the raw order lines
   become the numbers on the page.

`--pack` is wherever you unzipped the pack: the folder that contains `data/`, `bazaarpulse_site/` and
`partner_api/`. If you'd rather not pass it, copy `kestrel_ops.db` into `./data/` and run
`python3 ct.py up`. The database is never committed (brief section 6), and it is only ever read.

What `up` does on first run:

| Step | Time | Notes |
|---|---|---|
| Build the analytical mart from `kestrel_ops.db` | 10-30 s | Writes `var/mart.db`. Re-runs only when the source DB changes (or `--rebuild`). |
| Start the BazaarPulse static site from the pack on :8080 | instant | Skipped if something is already serving it. |
| Start the partner API from the pack on :8088 | instant | Needs `pip install fastapi uvicorn` (the pack's own dependency). If missing, `up` says so and carries on. |
| **Dashboard is served** | | Usable immediately. The next two steps run in the background. |
| Scrape competitor prices | ~70 s | Honours `robots.txt` and `Crawl-delay: 1`, so it is deliberately not faster. |
| Pull freight invoices | ~1 min | 41,500 invoices, 208 pages, with 429/503 retries. |

The lines under Vital signs show each source's state ("synced 2 min ago", "unavailable"). Panels that depend
on a source still syncing say so rather than showing zeros. Restarting reuses the last good data;
syncs repeat after 24 h or with `--resync`.

### If the partner API won't start

The pack's `server.py` needs FastAPI. Either `pip install fastapi uvicorn`, or run the
standard-library stand-in, which replays the pack's own invoice generator (same data, same 429/503
behaviour):

```bash
python3 tests/fake_partner_api.py --pack-server /path/to/pack/partner_api/server.py &
python3 ct.py freight
```

## Tests

```bash
KESTREL_DB=../kestrel-pack/data/kestrel_ops.db python3 -m unittest discover -s tests
```

18 tests, about 15 seconds. They include an independent recalculation of fill rate from the raw tables
and the brief's nine sample questions. Without `KESTREL_DB` (or the database in `./data/`), the data tests
are skipped and say so.

## Other commands

These work once `up` (or `build`) has run once:

```bash
python3 ct.py ask "why did fill rate drop in the West last week"      # ask from the terminal
python3 ct.py ask --region South "worst routes for OTIF last quarter"  # as a regional manager
python3 ct.py check          # data-quality findings, reconciliation, sync status
python3 ct.py build --db PATH
python3 ct.py scrape
python3 ct.py freight
python3 ct.py serve --port 8000
```

Questions it is built for (examples, not a fixed list): rankings ("which five outlets had the lowest
case fill last month"), breakdowns ("OTIF by region for the last complete quarter"), trends
("excursions per hundred chilled deliveries by month"), thresholds ("routes more than two hours late
on more than one delivery in ten"), "why" questions, and our MRP vs the lowest shelf price. Every
answer says how it read the question; the definition and the query are one click away. A question it
can't map gets "I can't answer that yet" plus what it can answer, never a guess.

## Configuration

All judgement calls are in [`control_tower/config.py`](control_tower/config.py): FY start month
(April), on-time tolerance (30 min), in-full threshold (95%), near-expiry window (30 days), ranking
volume floors. Environment overrides: `KESTREL_DB`, `KESTREL_PACK`, `BAZAARPULSE_URL`, `KP_API_URL`,
`KP_API_KEY`, `KESTREL_VAR`.

The server binds to `127.0.0.1` because there is no authentication. Use `--host 0.0.0.0` only on a
trusted network.

## Layout

```
ct.py                      entry point (up / build / scrape / freight / ask / check / serve)
control_tower/
  build.py                 source DB (read-only) -> var/mart.db; every exclusion and unit conversion
  dq.py                    23 data-quality checks + reconciliation, counted on every build
  metrics.py               metric registry (definition in words + SQL) and the one query engine
  periods.py               "last month", "Q1", "last week" anchored to the data, FY April-March
  ask.py                   plain English -> governed query; "why" decomposition
  dashboard.py             front-page payload (uses metrics.py, nothing else)
  scrape.py                BazaarPulse crawler + SKU matcher
  freight.py               partner API client (retry, checkpoint, atomic publish)
  jobs.py, server.py       background sync + stdlib HTTP server
  static/                  HTML/CSS/JS, no CDN (design spec: docs/DESIGN.md)
tests/                     unit tests, data tests, stdlib partner-API stand-in
docs/                      UI spec (DESIGN.md) and the README screenshot
DECISIONS.md, NOTES.md     one-page decisions; the full decision log behind them
```

## Troubleshooting

- **Port in use:** `python3 ct.py up --port 8010`. If 8080/8088 are taken by something else, set
  `BAZAARPULSE_URL` / `KP_API_URL`.
- **Windows:** use `py ct.py up --pack C:\path\to\pack`.
- **A panel says a source is unavailable:** the site and partner API write their own logs to
  `var/logs/`. The partner API needs `pip install fastapi uvicorn`; without it the rest still works.
- **Stopped `up` mid-sync?** The next `up` resumes the freight walk from its checkpoint.
- **Start from scratch:** delete `var/` and run `up` again.
