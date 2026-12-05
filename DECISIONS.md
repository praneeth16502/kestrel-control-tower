# Decisions

**What I built, and why.** Divya's real problem isn't a missing chart. It's that four people bring her four
different numbers. So I wrote one definition per metric and made everything read from it: the front page,
the regional views and the ask box. The page opens with a one-line briefing and a ranked list of what to act
on. A plain-English question gets a number, a line saying how the question was read, and a refusal rather
than a guess when it's out of reach. It runs with one command and nothing to install (Python standard
library only), because "if it does not open, I will not use it."

**Where the brief contradicted itself, I chose:**
- **Cases vs eaches:** both, side by side, with cases as the headline. They differ by 0.2 pts overall but
  by up to 7.5 pts per outlet. Which one is contractual, per channel, is for Divya and Rakesh to agree.
- **"Q1"** means Kestrel's financial Q1 (Apr to Jun 2026). One setting changes it.
- **"Last month" and "today"** follow the data, which ends 30 Jun 2026, not the calendar.
- **Competitor prices:** BazaarPulse sells the brands Kestrel distributes, so the gap is shelf price
  against our MRP. All 1,137 listings were matched to a SKU.
- **OTIF:** no order line is ever delivered in full, so strict OTIF is 0%. I count "on time" as at most
  30 minutes late and "in full" as at least 95% complete, and say so wherever OTIF appears.
- **Freight per case:** by warehouse only. Invoices carry no delivery key, so per-carrier cost would be
  invented.

**What the data told me.** 23 checks, recounted on every build. Most important: test and deleted outlets
still trade, partner-API order values are inflated by 8.5%, arrival times contradict the delay field, the
temperature flag ignores its own sensor, 78% of chilled loads ran without a reefer, and ₹3.8 L of credit
notes sit on cancelled orders. The tool shows these; it doesn't quietly fix them.

**What I deliberately did not build.** Login and per-region security (the region view is a filter, not a
lock). Weather and holiday feeds (nothing yet shows they explain anything). Forecasting and alerts. And an AI
model writing queries: one wrong number would cost Divya's trust, so it comes next as a translator into
these same queries, never around them.

**With two more weeks.** Settle the six open definitions with Divya and Rakesh (NOTES.md, section 8), add
the AI translator, a 7 a.m. digest, sign-in with access per region, and price history.

**What breaks first in production:**
1. **Freight sync.** The partner API can't say what changed, so every sync re-reads every invoice
   (208 pages today, about 20,000 at 100 times the volume).
2. **Full rebuilds on SQLite.** 8 seconds today, far too slow at scale. Next: incremental loads into DuckDB
   or Postgres, with the same metric definitions.
3. **The scraper, when BazaarPulse changes its pages.** It fails loudly, not silently.
4. **Questions the ask box hasn't learned.** It says "I can't answer that yet", which is safe but frustrating.

The reasoning and counts behind every line are in `NOTES.md`.
