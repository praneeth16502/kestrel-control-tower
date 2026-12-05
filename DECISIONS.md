# Decisions (one page; detail and IDs in NOTES.md)

**The problem I solved.** Divya's pain is trust ("four people, four numbers"), not a missing chart. So I
built one governed definition per metric. The front page and the ask box both run through the same
engine, so they can't disagree. Every exclusion is stated, and a Data trust tab shows exactly how
511,516 order lines become the 439,076 that fill rate is measured on.

**What I built.** `python3 ct.py up`, standard library only, so there is no install step to fail. It
builds a read-only mart in ~8 s and serves one page:

- a **one-sentence briefing** generated from the data, read first ("Two unusual drops last week, fill is
  stuck at 84.5%, and 76% of chilled loads went without a reefer");
- **ranked call-outs** with their impact figures set large, flagging only moves that history says are rare;
- **Q1 vital signs** (FY Q1 = Apr to Jun 2026, vs last year);
- tabs for service, cold chain, money and price, plus a regional view;
- an **ask box** that shows how it read the question, answers with numbers, and refuses rather than
  guesses. "Why" answers compare periods, give an exact short-reason bridge, and say when a move is
  within normal variation.

Prices are scraped politely (robots + crawl delay); freight is pulled with retries, a checkpoint
and an all-or-nothing publish. 18 tests include an independent recompute of fill.

**Where the brief contradicts itself, and what I assumed.**

- *Cases vs eaches.* Both are shown everywhere, with cases as the headline. They differ by only
  0.2 pts overall, but by up to 7.5 pts per outlet, and 2 of the worst-10 outlets change with the
  definition. Which one is contractual, per channel, is the client's call.
- *"Q1"* = FY Q1 (Apr to Jun). That is a single config value if the board means calendar Q1.
- *"Today / last month"* are anchored to the data (to 30 Jun 2026), not the clock.
- *"Competitor prices"*: BazaarPulse lists the brands Kestrel distributes, so the gap is retailer
  shelf price vs our MRP and trade price. 1,137/1,137 listings matched, each confirmed by MRP.
- *OTIF*: no order line is ever delivered in full, so strict OTIF is 0% everywhere. I use on time
  ≤30 min and in full ≥95%, show the strict figure too, and flag that fill rate, not OTIF, is the
  discriminating measure in this data.
- *Freight per case* is by warehouse only. Invoices carry no delivery key, and 88% name a
  warehouse that doesn't own the billed route. I show carrier leakage (disputes, reefer billing
  by non-reefer carriers, out-of-region billing) instead of an invented per-carrier rate.
  Freight = amount + fuel surcharge + detention, in paise.

**What I noticed in the data** (23 checks, counted on every build). Test outlets are live. Soft-deleted
outlets are still ordering. PARTNER_API net values are inflated 8.5% (KP-2301). 22% of lines are in
eaches. Arrival timestamps contradict `delay_minutes`. The excursion flag ignores the sensor. **78% of
chilled loads ran on non-reefer routes.** ₹3.8 L of credit notes sit on cancelled orders.
Discontinued SKUs were ordered by every outlet. 194 shelf prices are above MRP.

**Deliberately not built.** Auth or row-level security (the regional view is a filter, not a
boundary). Weather/holiday enrichment (no evidence yet that excursions track temperature). An LLM in
the answer path. Forecasting. Alerts. Fixing source data: the tool reports defects, it doesn't hide
them.

**Next two weeks.** Agree definitions with Divya and Rakesh (NOTES §6). Add an LLM as a
*translator* into the same structured query, never writing SQL, parse still shown. Add a 7 a.m.
digest, carrier-to-delivery matching on route + date, SSO-backed regional access, and price history.

**What breaks first in production.**

1. The freight walk: no `updated_since` and no date ordering, so every sync re-reads everything.
   That's 208 pages today, ~20,000 at 100×.
2. Full mart rebuilds and per-request aggregation on SQLite. Both are fine at 0.8 M rows, minutes
   at 80 M. The fix: incremental loads on `updated_at`, daily pre-aggregates, and DuckDB or Postgres.
3. Scraper selectors when BazaarPulse changes markup. Pages are verified by their breadcrumb and
   rejects are counted, so it fails loudly, not silently.
4. Parser vocabulary: new phrasings get "can't answer yet". Safe, but frustrating until the
   translator lands.
