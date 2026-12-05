# Working notes and decision log

This is the long form behind `DECISIONS.md`. Every decision has an ID so the
one-pager, the code and the interview can point at the same thing. Findings
(F-xx) are facts verified against the data; decisions (D-xx) are judgements.

## 1. How I read the brief

Divya's real problem is not a missing chart. It is **trust**: "four people send
me four different numbers for the same thing". So the system's first job is to
publish one governed definition per metric, say which rows it excludes and
why, and show its working. Dashboards and the ask box are both views over
those same definitions. If they ever disagreed, I would have rebuilt her
problem inside the tool.

Second job: tell her where to look before she asks ("without me asking"). So
the front page ranks the worst performers. It is not a menu of reports.

## 2. Contradictions and ambiguities in the brief

| # | Conflict | Judgement | Why |
|---|---|---|---|
| D-01 | Divya: fill rate in **cases**. Rakesh: in **eaches**. | Compute both from the same lines. **Cases is the headline**; eaches sits next to it everywhere, and is the default for the MT channel view. | Divya owns the brief. Rakesh's point is real: the two numbers do differ, and seeing both side by side is what explains "our numbers never match". Choosing one would silently fail the other stakeholder. Flagged for the client to confirm. |
| D-02 | "Put Q1 on the front page" | Q1 means **Kestrel FY Q1 = April to June**. The front page shows Q1 FY27 (Apr to Jun 2026) against Q1 FY26. | The brief states the FY runs April to March. Q1 FY27 is also the last complete quarter, so it is the most useful one. If the board means calendar Q1, that is a one-line config change (`FY_START_MONTH`). |
| D-03 | "Today's gap", "last month", "last week" | Anchored to the **data as-of date (30 Jun 2026)**, not the wall clock. The as-of date sits in the page header. | The clock says December 2026. "Last month" by the clock would be an empty month and look like a broken system. |
| D-04 | "Competitors' prices" | BazaarPulse lists the **same brands Kestrel distributes** (Amrit, Bluepeak, Coastline, Hillfare, Kestrel, Marwar) at five retailers. So the comparison is **retailer shelf price vs Kestrel MRP** (and vs Kestrel trade price), per SKU. | That is the only comparison the data supports, and it is the one a commercial team acts on: who is discounting our SKUs, and who is pricing above MRP. |
| D-05 | Regional managers "want their own view" | A region selector scopes every panel and the ask box (`?region=West`). **No authentication.** | It is a view, not a security boundary. Real access control needs the client's identity provider; see "not built". |
| D-06 | OTIF definition not given | On-time = `delay_minutes <= 30`; in-full = order case fill >= 95%. Both are configurable in `config.py`. Strict OTIF (100% in full) is also reported. | See F-01. Strict OTIF is 0% everywhere, which is true but useless for ranking. |

## 3. Findings in the data (verified, with counts)

Known-issue tickets from the dictionary, checked:

| Ticket | What the data actually shows | Handling |
|---|---|---|
| KP-2211 duplicates | Outlet 724 `OUT90118` is a copy of outlet 18 (same GST, phone, coordinates); both DELETED. Name collisions such as "Anand Stores" are different outlets (different coordinates and GST). | Deleted outlets excluded (D-07). Name collisions not merged. |
| KP-2288 city spelling | `Bangalore`/`Bengaluru`, `New Delhi`/`Delhi` | Conformed city column; raw kept. |
| KP-2301 header vs lines | Gross header **does** tie to lines for all three sources. The defect is the **net** value: for every `PARTNER_API` order, net = 1.085 x (gross - discount + tax). | All value metrics use line values. Header net is never used. |
| KP-2340 UoM per line | 112,775 of 511,516 lines (22%) are in EACH. Price confirms the unit (EACH price = list price per unit; CASE price = list x case pack). | Every quantity converted to both cases and eaches with `case_pack_at_order`. |
| KP-2377 test outlets | `TST00001-3` (ZZ_TEST_OUTLET, migration dummy, TEST KIRANA 01) are ACTIVE with 260 orders. They share GST and phone with real outlet 1. | Excluded everywhere. |
| KP-2402 negative credit qty | 900 of 14,000 credit note lines have negative qty. Values are never negative. | `abs(qty)`. |

Found without a ticket:

- **F-01 Nothing is delivered in full.** Every one of 511,516 lines has delivered < ordered, and every line has a short reason. No order is complete, so strict OTIF = 0%. `DELIVERED` and `PARTIAL` statuses show the same fill distribution, so the status is meaningless for "in full".
- **F-02 Arrival timestamps are unreliable; `delay_minutes` is trustworthy.** The timestamp difference disagrees with `delay_minutes` by whole hours on most rows, and 5,671 arrivals are before dispatch. `delay_minutes` > 120 matches `failure_reason_code` being populated exactly (19,473 rows, zero exceptions). Vendor B also uses a different timestamp format.
- **F-03 The excursion flag doesn't track the sensor.** Flagged and unflagged deliveries have the same mean `max_temp_celsius` (~5.5 C). 2,371 deliveries are flagged. Chilled orders also travel on non-reefer routes. I report the vendor flag as the system of record and show the sensor-derived count beside it.
- **F-04 Cold-chain master data is wrong.** Frozen SKUs carry `storage_temp_band = CHILLED` and are stored at 2-8 C. Batch expiry is further away than the product's whole shelf life for 37,189 of 131,040 snapshot rows (e.g. a dairy SKU with a 7 to 20 day life showing a batch with 100+ days left). `ageing_bucket` does not correlate with days to expiry.
- **F-05 Orders after closure.** 2,493 orders from CLOSED outlets are dated after `closed_date`. Deleted outlets still have 4,812 orders up to June 2026.
- **F-06 Credit notes against nothing.** 855 credit notes are raised on CANCELLED orders (nothing was delivered). 1,291 have returned qty > delivered qty. `approval_date` is never populated, even on APPROVED notes.
- **F-07 OPEN orders have deliveries recorded on their lines** (10,147 lines with delivered qty > 0) but no delivery note. They are excluded from service metrics.
- **F-08 Promotions outside their window.** 19,316 of 20,306 promo-coded orders fall outside the promotion's start/end dates.
- **F-09 Discontinued SKUs still ordered.** 14,370 lines across all 24 discontinued SKUs, after the discontinuation date.
- **F-10 Credit hold is not enforced.** 3,160 credit-hold orders were delivered or part-delivered.
- **F-11 Order region is the outlet's region.** The serving warehouse and route are in a different region for 79% of orders. "By region" therefore means the customer's region; "by warehouse" means the serving warehouse.
- **F-12 `created_at` has three formats** (ISO local, `DD/MM/YYYY`, ISO UTC with `Z`). `order_date` is consistent, so I use `order_date` and `requested_delivery_date` only.
- **F-13 Pack-size units are junk.** `"Atta 200 ML"`, `"Buns 750 KG"` weighing 789 g. The numeric value is consistent with `unit_weight_grams`; the unit label is not. The same junk appears on BazaarPulse, so matching ignores the unit.

Partner API:

- **F-14 `amount` is in paise** (stated only in `server.py`). I assume `detention_charge` is too (its range is 0 to 32,000).
- **F-15 Invoices can't be tied to deliveries.** The only keys are warehouse, route and service date. The invoice's `warehouse_code` disagrees with the route master for 88% of invoices. 4,896 temperature-controlled invoices come from carriers that are not reefer-capable. 57% of invoices are from a carrier billing outside its declared service regions. 40% of invoices are DISPUTED or PENDING.
- **F-16 Date filters don't shorten the walk.** `from`/`to` are applied after the server scans the cursor range, so a filtered walk still visits all ~208 pages. I walk once, checkpoint, and cache.

BazaarPulse:

- **F-17** Four price markups (one per city; Bengaluru carries the price in paise in an attribute). Bengaluru and Chennai pager links use `?p=N`, which a static server answers with page 1 forever; the real pages are `index_pN.html` (per `PAGINATION.txt`). The last pages of Mumbai and Chennai repeat page-1 listings. Detail pages 387, 458 and 777 don't exist. `/internal/` is disallowed by robots.txt and contains a "confidential" margin sheet: **not fetched**.
- **F-18** The detail page's history row for the "last seen" date disagrees with the card's current price on 1,133 of 1,134 pages. I use the card price as today's price and the history for trend only.
- **F-19** 194 of 1,137 listings are priced **above MRP**, which is illegal at retail in India; either the retailer or our MRP master is wrong.
- **F-20** Matching: brand alias (`AmritValley` -> `Amrit`, `Kestrel Sel.` -> `Kestrel Select` line), subcategory alias (`Inst. Noodles`, `Frzn Paratha`), and pack value. 968 listings match one SKU; 169 match several and are resolved by exact MRP. **1,137 / 1,137 matched, all confirmed by MRP equality.** "Combo" and "Family Pack" listings price like single units (median price/MRP 0.875 and 0.882 vs 0.884 plain), so they are kept and labelled.

Found while building (numbers from the running system):

- **F-21 Cold chain is structurally exposed.** 78% of deliveries carrying chilled or frozen SKUs ran on non-reefer routes (only 32 of 140 routes are reefer). This is a bigger signal than the excursion rate (~3 per 100), which the vendor flag probably under-reports (F-03).
- **F-22 Cases vs eaches matters per outlet, not in aggregate.** Overall the two differ by ~0.2 pts (84.4% vs 84.2% in Q1). Per outlet they differ by up to 7.5 pts, and 2 of the bottom-10 outlets change with the definition. Big case-pack SKUs fill worse (30-pack 83.8% vs 6-pack 85.2%), which is why eaches reads lower. EACH-booked lines fill better than CASE-booked lines (87.5% vs 83.3%).
- **F-23 Lateness is systemic.** 25% of deliveries are more than 2h late; 139 of 139 routes with deliveries exceed "one in ten". A route league table is the wrong tool; the fix is in planning (planned arrival times), not a few bad routes.
- **F-24 Discontinued SKUs** were ordered by all 679 in-scope outlets. That is a control gap in order capture, not outlet behaviour.
- **F-25 Price.** Shelf prices sit a median 11.7% below our MRP. 136 listings are below Kestrel's own **trade** price (diversion or a funded promotion we can't see). 83 listings are for discontinued SKUs that are still on shelf.
- **F-26 Freight.** Q1 FY27 freight is Rs 386 per delivered case. WH07 Hyderabad (Rs 595) and WH05 Bhiwadi (Rs 515) are the outliers. 20% of invoice value is DISPUTED. 39% of temperature-controlled billing comes from carriers that are not reefer-capable. Invoice amounts are uniform-random in the mock, so treat per-warehouse differences as illustrative.
- **F-27 Returns are small:** 0.044% of dispatch value. Near expiry (RT01) is the leading reason in every category. Rs 3.76 L of approved or pending credit notes sit on cancelled orders.

## 4. Decisions on scope and definitions

- **D-07 Row exclusions (applied in one place, `build.py`)**: test outlets are always excluded. Soft-deleted outlets are excluded, matching the application's behaviour ("direct SQL does not", which is one source of the four numbers). Closed outlets stay in totals (the trade happened) but are excluded from outlet rankings.
- **D-08 Fill-rate population**: lines on DELIVERED and PARTIAL orders, plus CANCELLED orders where the reason is `CR03_NO_STOCK` (our failure, 0 delivered). Excluded: OPEN orders (not complete) and cancellations for credit, outlet closed, or duplicate (not a service failure).
- **D-09 Dating**: service metrics are dated by `requested_delivery_date`, the date we committed to. Returns are dated by `return_date`, inventory by snapshot date, freight by `service_date`. Periods after the as-of date are excluded.
- **D-10 Returns leakage** = credit note value for APPROVED + PENDING notes. REJECTED notes are shown, not counted. As a share of dispatch value, the denominator is the delivered line value in the same period.
- **D-11 Freight** = `amount x (1 + fuel_surcharge_pct/100) + detention`, converted from paise. All statuses count as cost (accrual); DISPUTED is shown as at-risk. Per-case cost is computed **by warehouse only**, using the invoice's warehouse, because invoices can't be linked to individual deliveries (F-15). By carrier I show total, disputed share, detention and billing anomalies instead of a per-case figure, because carrier-to-case can't be attributed honestly.
- **D-12 Near expiry** = <= 30 days to batch expiry at the latest weekly snapshot, valued at current list price per case.
- **D-13 Ask-anything is deterministic.** Plain English is parsed into {metric, breakdown, period, filters, threshold} over the same registry the dashboard uses. The parse is shown back to the user ("I read this as ..."). Unknown questions get an honest "can't answer yet" with the nearest supported questions. No LLM writing SQL: one wrong number in front of Divya and she stops trusting the whole screen, and that trust is the entire brief. An LLM is the right *next* step, as a translator into the same structured query, never around it.
- **D-14 "Why" answers** read in the order a manager needs:
  1. **Verdict:** is the move real? I count how often a move at least this big happened in the last ~26 weeks (or months). This is an empirical frequency, not a standard-deviation rule. The first version used 1.5 x SD and called a 2.2-pt drop "normal" when it had happened once in 26 weeks; the count is both more honest and easier to explain.
  2. **Cause:** for fill, an exact short-reason bridge, split into what Kestrel controls (stockout, damage, vehicle capacity, expiry holds) and customer refusals.
  3. **Place:** segments ranked by their effect on the total, ignoring segments with tiny volumes.
  4. **Next question:** offered as clickable follow-ups.
- **D-15 Zero third-party dependencies.** Python 3.9+ standard library only: sqlite3, http.server, urllib, html.parser. "If it does not open, I will not use it." There is no pip step to fail on a client laptop or behind a proxy. The cost is a plainer UI and hand-drawn SVG instead of a chart library.
- **D-16 Scrape politely, scrape less.** robots.txt is honoured, including `Crawl-delay: 1`. Today's gap only needs listing pages (66 pages, ~1 minute). Detail pages (1,137 at 1/s, ~19 minutes) are not crawled. I first built an optional `--with-history` flag, then removed it in step 3: it fetched data that no panel used, and dead features are what reviewers poke.
- **D-18 Region scoping.** Service, returns and OTIF use the outlet's region (what a regional manager owns). Inventory and freight use the warehouse's region. Price uses the city's region. East and Central have no BazaarPulse city, and the page says so.
- **D-19 Rankings ignore tiny populations** (e.g. outlets with under 200 cases in the month), and the answer states how many were ignored. Otherwise one 3-case order tops every "worst" list.
- **D-20 Hardening the ask box (step 1 of refinement).** I stress-tested it with 38 off-script questions phrased the way a reviewer would. None crashed, but 9 were *silently misread* (worse than refusing) and 5 were refused needlessly. Fixes:
  - "how many" now maps to count metrics;
  - "% returned" maps to returns %;
  - status words (pending/approved/rejected) and reason words (stockout/damage/...) become filters;
  - "trend / month over month" means by month;
  - "compare / vs / YoY" compares two periods, with a noise check;
  - "this quarter vs last quarter" uses the latest complete quarter, with a note;
  - "case vs each fill" shows both side by side;
  - vague questions ("where are we losing money") return the ranked call-outs;
  - "why is X so high" explains the level against peers (e.g. WH07: 12.8% of freight cost for 8.3% of cases, worse in 6 of 6 months), not a change over time;
  - month trends drop partial edge months;
  - a question on an unsynced source says so instead of "n/a".
  All of these are now regression tests. 38/38 stress questions and 9/9 sample questions answer.
- **D-21 Sharpening the three answers reviewers read closest (step 2).**
  - **OTIF** now explains itself: 59.5% on time x 1.0% in full = 0.59%. At a 90% in-full tolerance OTIF would be 10.9%. The spread between regions is only 0.41 pts, so OTIF can't rank them; the answer says so and points to fill.
  - **Price vs MRP** leads with action. It shows how many top SKUs aren't on shelf in that city, which SKUs a retailer sells below our *trade* price (diversion or an unfunded promotion), and which sit above MRP everywhere (illegal at retail). Every row gets a status column.
- **D-22 Cutting what wouldn't survive a poke (step 3).**
  - **Removed the "lowest warehouse" alert.** All 8 warehouses sit within 1.6 pts and fill has been between 84.0% and 85.0% every month for 18 months, so naming a "worst" site was noise. In its place:
    - an honest headline that the shortfall is company-wide (reasons split evenly, ~20% each);
    - an **unusual-move scanner**: last week's fill and on-time by region and warehouse, flagged only when a drop that big happened at most once in the previous 26 weeks. It found a real one the old page missed: East on-time fell 11.3 pts, driven by HORECA (83% to 50%).
  - **"Why" answers name a place only if it explains at least a quarter of the move.** The first version named WH08 as the cause of the East drop while WH08 explained 2% of it; small slices below the volume floor had been dropped silently. Failure codes are no longer used to explain lateness (they exist only for >2h-late deliveries, so that is circular).
  - **Removed `--with-history`** (dead feature). Freight alerts now need the worst warehouse to be at least 15% above average.
  - **Added caveats on tiles:**
    - OTIF: strict OTIF is 0%;
    - near-expiry: 28% of batches have expiry beyond shelf life;
    - cold chain: the vendor flag (3/100) and the sensor (21/100) disagree.
  - Regional tables say "serving West outlets", because cross-region warehouses are expected.
- **D-23 Second-machine run (step 4).** I re-ran the committed code on a different machine: a Linux VM on the developer's Mac, with Python 3.10 instead of 3.13 and no internet, so the GitHub clone and `pip install fastapi` were both refused. Build, scrape, dashboard, ask and freight (via the stand-in) all gave identical numbers. It found two defects, both fixed:
  1. **A flaky test.** The chaos test relied on random 429s; with 5 pages there was a ~17% chance of none, so "chaos was exercised" failed intermittently (2 of 6 runs). The stand-in now injects a guaranteed 429/503 sequence first. 8/8 passes.
  2. **Silent logs.** With output redirected to a file, Python block-buffers it, so `ct.py up > log` showed nothing for minutes. stdout and stderr are now line-buffered.
  Not verifiable here: the pack's own FastAPI server, because no environment I control can install FastAPI. Closed in D-25.
- **D-24 Redesign: a morning shift briefing (step 5).** The first UI was a generic dashboard (navy bar, card grid, all-caps labels), and its most important content started below the fold. The redesign:
  - **The hero is one generated sentence** stating what matters, for example: "Two unusual drops last week, fill is stuck at 84.5%, and 76% of chilled loads went without a reefer."
  - **Below it, a ranked ledger** in which each item's **impact figure** is set large on the right, so the eye scans magnitudes first.
  - **Vital signs** sit beside it as a quiet list.
  - **Type:** DIN, the lettering of road and transport signage, from system fonts only (offline requirement).
  - **Colour:** a single turmeric accent; chilli for severe items.
  - **Regions:** a visible region switch replaces the dropdown.
  - **Acceptance test:** briefing, the top two items and the vitals all fit in a 1366x768 first screen.
  - **Checks:** no sideways scroll at 390px on any tab, and a two-tone focus ring that passes 3:1 contrast.
  - **Evidence charts:** each call-out carries a small chart that proves its claim, and each vital sign has a 12-month trend line. Examples: the East line shows last week below anything in the previous 26 weeks; fill sits flat under a dashed 100% line; WH07 towers over the other warehouses; shelf prices are mostly below MRP with a red tail above it.
  - **Honest scaling:** charts have minimum vertical spans (4 pts for percentages) so an 84-85% wiggle doesn't read as a trend, and no chart where a number says it all.
  - **Less text (second pass).**
    - Call-outs are now a short headline, the big number and the chart; the paragraph moved into "Explain this".
    - Answers lead with one sentence that answers the question, followed by short points. Only the first table shows; the others sit under "More breakdowns". Assumptions and definitions are folded away, but "I read this as..." stays visible because it is the trust feature.
    - Ranking answers state the one fact that matters instead of re-reading the table.
  - **Browser test:** 26 interactions (sample and off-script questions, every Explain button, chips, a follow-up, a region switch, an empty submit): all answered, no page errors, no failed requests.
  Spec in `docs/DESIGN.md`.
- **D-25 Running the pack's real `server.py` (step 6).** PyPI is blocked everywhere I can run, so FastAPI still can't be installed. To stop relying only on the stand-in, I ran the pack's **unmodified** `server.py` (same SHA-1 as the pack) on a 60-line FastAPI-compatible shim kept outside the repo, so the real routes, auth, `from`/`to` aliases, slow first page and random 429/503 logic all executed. Results:
  - **Full walk:** 41,500 invoices, 208 pages in 94s; 235 requests, 21 rate-limited (8.9%), 5 server errors (2.1%), all retried, nothing lost.
  - **Failure paths:** wrong key fails in 0.08s and keeps the last good 41,500 rows; API down says so; a walk killed at page 167 resumed from `cur_33400`.
  - **Two real defects found and fixed, each with a regression test that fails on the old code:**
    1. **Ctrl-C during the first sync left the page saying "syncing now" forever.** The next `up` saw a recent success and skipped the sync, so the checkpoint was never resumed and the page polled every 15s indefinitely. `up` now resyncs any source left `running` or `error`.
    2. **The partner API would freeze after a few syncs.** Child servers wrote stderr to a pipe nobody read after start-up. Real uvicorn logs every request (~20 KB per walk), so the 64 KB buffer fills and the server blocks mid-walk. I reproduced it: with request logging on, the old launcher stalled at page 25 of 208. Child output now goes to `var/logs/<name>.log`, which is also where to look when a source is unavailable.
  - **Then verified on real FastAPI** (developer's Mac, `pip install fastapi uvicorn`, OpenAPI 3.1 so Pydantic v2): a fresh `up` on the current commit synced 41,500 invoices in 208 pages (153 s; 250 requests, 35 rate-limited, 6 server errors retried) and 1,137 prices. WH07 at ₹595.2 vs ₹386.4 overall, identical to the stand-in and the shim. The briefing, evidence charts, Explain buttons and ask box all worked in the browser with no failed requests. The real-server gap is closed.
- **D-17 Background sync.** The dashboard opens as soon as the data layer is built. Scrape and freight sync run in the background, and each panel shows its source's freshness ("synced 2 min ago", "unavailable: last good copy from ...").

## 5. Not built (deliberately)

- Weather and holiday enrichment: I'd want to establish that excursions or demand actually vary with temperature before adding a network dependency ("it was available" is not a reason).
- Authentication and row-level security for regional managers.
- Forecasting, alerting by email or WhatsApp, write-back.
- Fixing the source data. The tool reports defects; it does not silently correct them.

## 6. Deviations: where I departed from the brief or the pack, on purpose

| What the pack / brief says | What I did | Why |
|---|---|---|
| Quick start uses the `sqlite3` CLI and `pip install fastapi uvicorn` | The tower needs neither. FastAPI is only needed to run the pack's own mock API. | "Assume nothing about my patience for setup." |
| Fill rate "measured on cases" (Divya) and "in eaches" (Rakesh) | Both are shown, cases as headline | D-01 |
| Partner API returns UTC; DB is IST | Stored both (`created_at_utc`, `created_at_ist`). Attribution uses `service_date`, which has no time zone. | No conversion error possible on the date used |
| `fuel_cost_inr` exists in deliveries | Not used for freight cost | The external sources doc says it is driver-entered and not billed |
| Detail pages carry price history | Not scraped | Crawl-delay 1 means 19 minutes for data that "today's gap" doesn't need (D-16) |
| Two public APIs offered (weather, holidays) | Not used | No hypothesis yet that justifies a network dependency |
| `.md` brief is v1.0, `.docx` is v1.1 | Read both; the text is identical apart from the version line | Noted so nobody wonders which one I followed |
| Data dictionary row counts | Verified: all 13 tables match on rows and columns (818,901 rows) | Dictionary is right on counts, wrong or silent on semantics |

## 7. What changes at 100x volume (the interview question)

At 80 M order lines and 4 M invoices:

1. **Storage and compute.** SQLite single-file full rebuilds (8 s today) become ~15 to 20 minutes, and per-request aggregation becomes seconds to minutes. Move the mart to DuckDB (one machine, columnar) or Postgres/warehouse (multi-user). Load incrementally on `updated_at`/`created_at` with a high-water mark. Pre-aggregate a daily grain (date x outlet x SKU x warehouse x route) that every metric is built from. The metric registry stays the same; only the FROM clause changes.
2. **Freight API.** A full cursor walk is ~20,000 pages. Ask the partner for `updated_since` and date-ordered cursors. Until then, walk in date windows in parallel within the rate limit and keep the checkpoint/atomic-publish design.
3. **Scraping** is bound by the crawl delay, not volume. More cities means a scheduler and politeness per host, not more threads.
4. **Ask.** Parsing cost doesn't change; query cost does, so it sits on the pre-aggregates. Cache by (question parse, data version).
5. **Data quality** checks become incremental assertions on each load, with alerting, instead of full recounts.

## 8. Open questions I would put to the client

1. Cases or eaches as the contractual fill measure, per channel? (D-01)
2. Board "Q1": FY or calendar? (D-02)
3. OTIF tolerance: what window counts as on time, and what fill counts as in full? (D-06)
4. Which telematics vendor's excursion logic is authoritative? (F-03)
5. Does `amount` include fuel surcharge? (D-11)
6. Who owns the outlet master (duplicates, closed outlets still ordering)?
