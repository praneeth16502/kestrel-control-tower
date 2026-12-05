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

## 4. Decisions on scope and definitions

- **D-07 Row exclusions (applied in one place, `build.py`)**: test outlets are always excluded. Soft-deleted outlets are excluded, matching the application's behaviour ("direct SQL does not", which is one source of the four numbers). Closed outlets stay in totals (the trade happened) but are excluded from outlet rankings.
- **D-08 Fill-rate population**: lines on DELIVERED and PARTIAL orders, plus CANCELLED orders where the reason is `CR03_NO_STOCK` (our failure, 0 delivered). Excluded: OPEN orders (not complete) and cancellations for credit, outlet closed, or duplicate (not a service failure).
- **D-09 Dating**: service metrics are dated by `requested_delivery_date`, the date we committed to. Returns are dated by `return_date`, inventory by snapshot date, freight by `service_date`. Periods after the as-of date are excluded.
- **D-10 Returns leakage** = credit note value for APPROVED + PENDING notes. REJECTED notes are shown, not counted. As a share of dispatch value, the denominator is the delivered line value in the same period.
- **D-11 Freight** = `amount x (1 + fuel_surcharge_pct/100) + detention`, converted from paise. All statuses count as cost (accrual); DISPUTED is shown as at-risk. Per-case cost is computed **by warehouse only**, using the invoice's warehouse, because invoices can't be linked to individual deliveries (F-15). By carrier I show total, disputed share, detention and billing anomalies instead of a per-case figure, because carrier-to-case can't be attributed honestly.
- **D-12 Near expiry** = <= 30 days to batch expiry at the latest weekly snapshot, valued at current list price per case.
- **D-13 Ask-anything is deterministic.** Plain English is parsed into {metric, breakdown, period, filters, threshold} over the same registry the dashboard uses. The parse is shown back to the user ("I read this as ..."). Unknown questions get an honest "can't answer yet" with the nearest supported questions. No LLM writing SQL: one wrong number in front of Divya and she stops trusting the whole screen, and that trust is the entire brief. An LLM is the right *next* step, as a translator into the same structured query, never around it.
- **D-14 "Why" answers** compare the period with the previous equal period. They decompose the change by warehouse, route, category and short reason (rate effect weighted by volume). They also state whether the move is outside normal week-to-week variation, so nobody chases noise.
- **D-15 Zero third-party dependencies.** Python 3.9+ standard library only: sqlite3, http.server, urllib, html.parser. "If it does not open, I will not use it." There is no pip step to fail on a client laptop or behind a proxy. The cost is a plainer UI and hand-drawn SVG instead of a chart library.
- **D-16 Scrape politely, scrape less.** robots.txt is honoured, including `Crawl-delay: 1`. Today's gap only needs listing pages (66 pages, ~1 minute). Detail pages (1,137 at 1/s, ~19 minutes) are an optional `--with-history` flag.
- **D-17 Background sync.** The dashboard opens as soon as the data layer is built. Scrape and freight sync run in the background, and each panel shows its source's freshness ("synced 2 min ago", "unavailable: last good copy from ...").

## 5. Not built (deliberately)

- Weather and holiday enrichment: I'd want to establish that excursions or demand actually vary with temperature before adding a network dependency ("it was available" is not a reason).
- Authentication and row-level security for regional managers.
- Forecasting, alerting by email or WhatsApp, write-back.
- Fixing the source data. The tool reports defects; it does not silently correct them.

## 6. Open questions I would put to the client

1. Cases or eaches as the contractual fill measure, per channel? (D-01)
2. Board "Q1": FY or calendar? (D-02)
3. OTIF tolerance: what window counts as on time, and what fill counts as in full? (D-06)
4. Which telematics vendor's excursion logic is authoritative? (F-03)
5. Does `amount` include fuel surcharge? (D-11)
6. Who owns the outlet master (duplicates, closed outlets still ordering)?
