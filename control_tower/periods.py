"""Relative periods anchored to the data, not the wall clock (NOTES.md D-03).

The report date is the day after the last day of data, i.e. the Monday-morning
view of "what happened up to yesterday". With data to 30 Jun 2026 the report
date is 1 Jul 2026: last month = June, last week = 22-28 June, last complete
quarter = FY27 Q1 (Apr-Jun).
"""
import calendar
import re
from datetime import date, timedelta

from . import config

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}
MONTHS.update({m.lower(): i for i, m in enumerate(calendar.month_abbr) if m})
MONTHS["sept"] = 9


class Period:
    def __init__(self, start, end, label):
        self.start, self.end, self.label = start, end, label

    def days(self):
        return (self.end - self.start).days + 1

    def previous(self):
        """Previous comparable period: same length, immediately before (quarters/months aligned)."""
        if self.start.day == 1 and self.end == _month_end(self.end):
            months = (self.end.year - self.start.year) * 12 + self.end.month - self.start.month + 1
            s = _add_months(self.start, -months)
            e = self.start - timedelta(days=1)
            if months == 1:
                label = s.strftime("%b %Y")
            elif months == 3 and (s.month - config.FY_START_MONTH) % 3 == 0:
                label = quarter_label(fy_of(s), quarter_of(s))
            else:
                label = f"{s.strftime('%b %Y')}-{e.strftime('%b %Y')}"
            return Period(s, e, label)
        n = self.days()
        s, e = self.start - timedelta(days=n), self.start - timedelta(days=1)
        if n == 7 and s.weekday() == 0:
            return Period(s, e, f"week of {s.strftime('%d %b')}-{e.strftime('%d %b %Y')}")
        return Period(s, e, f"{s.strftime('%d %b')}-{e.strftime('%d %b %Y')}")

    def same_last_year(self):
        return Period(_add_months(self.start, -12), _add_months(self.end, -12), "same period last year")

    def as_dict(self):
        return {"start": self.start.isoformat(), "end": self.end.isoformat(), "label": self.label}

    def __repr__(self):
        return f"Period({self.start}..{self.end} {self.label!r})"


def _month_end(d):
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def _add_months(d, n):
    m = d.month - 1 + n
    y = d.year + m // 12
    m = m % 12 + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def fy_of(d):
    s = config.FY_START_MONTH
    return d.year + (1 if (d.month >= s and s > 1) else 0)


def fy_quarter_bounds(fy, q):
    s = config.FY_START_MONTH
    start_year = fy - 1 if s > 1 else fy
    start = _add_months(date(start_year, s, 1), 3 * (q - 1))
    end = _month_end(_add_months(start, 2))
    return start, end


def quarter_of(d):
    s = config.FY_START_MONTH
    return ((d.month - s) % 12) // 3 + 1


def fy_label(fy, q=None):
    return f"FY{str(fy)[2:]}" + (f" Q{q}" if q else "")


def quarter_label(fy, q):
    s, e = fy_quarter_bounds(fy, q)
    return f"{fy_label(fy, q)} ({s.strftime('%b')}-{e.strftime('%b %Y')})"


def report_date(as_of):
    return as_of + timedelta(days=1)


def last_complete_quarter(as_of):
    r = report_date(as_of)
    fy, q = fy_of(r), quarter_of(r)
    q -= 1
    if q == 0:
        fy, q = fy - 1, 4
    s, e = fy_quarter_bounds(fy, q)
    return Period(s, e, quarter_label(fy, q))


def last_month(as_of):
    r = report_date(as_of)
    e = date(r.year, r.month, 1) - timedelta(days=1)
    return Period(date(e.year, e.month, 1), e, e.strftime("%b %Y"))


def last_week(as_of):
    r = report_date(as_of)
    this_monday = r - timedelta(days=r.weekday())
    s = this_monday - timedelta(days=7)
    e = s + timedelta(days=6)
    return Period(s, e, f"week of {s.strftime('%d %b')}-{e.strftime('%d %b %Y')}")


def parse(text, as_of, default=None):
    """Find a period in free text. Returns (Period, matched_text) or (default, None)."""
    t = text.lower()
    r = report_date(as_of)

    m = re.search(r"\b(?:last|past|previous)\s+(\d+)\s+(day|week|month)s?\b", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        if unit == "day":
            return Period(as_of - timedelta(days=n - 1), as_of, f"last {n} days"), m.group(0)
        if unit == "week":
            lw = last_week(as_of)
            return Period(lw.start - timedelta(days=7 * (n - 1)), lw.end, f"last {n} weeks"), m.group(0)
        lm = last_month(as_of)
        return Period(_add_months(lm.start, -(n - 1)), lm.end, f"last {n} months"), m.group(0)

    m = re.search(r"\b(?:fy\s?'?(\d{2,4})\s*)?q([1-4])(?:\s*(?:of\s*)?fy\s?'?(\d{2,4}))?\b", t)
    if m:
        q = int(m.group(2))
        fy_txt = m.group(1) or m.group(3)
        if fy_txt:
            fy = int(fy_txt) + (2000 if len(fy_txt) == 2 else 0)
        else:  # most recent completed instance of that quarter
            lcq = last_complete_quarter(as_of)
            fy = fy_of(lcq.start)
            if q > quarter_of(lcq.start):
                fy -= 1
        s, e = fy_quarter_bounds(fy, q)
        return Period(s, e, quarter_label(fy, q)), m.group(0)

    for pat, fn in ((r"\blast (?:complete |full )?quarter\b|\bprevious quarter\b", last_complete_quarter),
                    (r"\blast month\b|\bprevious month\b", last_month),
                    (r"\blast week\b|\bprevious week\b", last_week)):
        m = re.search(pat, t)
        if m:
            return fn(as_of), m.group(0)

    m = re.search(r"\b(this|current) (fy|financial year|year)\b|\bytd\b|\bfytd\b|\byear to date\b", t)
    if m:
        fy = fy_of(as_of)
        s, _ = fy_quarter_bounds(fy, 1)
        return Period(s, as_of, f"{fy_label(fy)} to date"), m.group(0)

    m = re.search(r"\blast (fy|financial year|year)\b", t)
    if m:
        fy = fy_of(as_of) - 1
        s, _ = fy_quarter_bounds(fy, 1)
        _, e = fy_quarter_bounds(fy, 4)
        return Period(s, e, fy_label(fy)), m.group(0)

    m = re.search(r"\b(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b\.?\s*(\d{4})?", t)
    if m and not re.search(r"\bmay (i|we|you)\b", t[m.start():m.start() + 8]):
        mon = MONTHS[m.group(1)]
        yr = int(m.group(2)) if m.group(2) else (as_of.year if mon <= as_of.month else as_of.year - 1)
        s = date(yr, mon, 1)
        return Period(s, _month_end(s), s.strftime("%b %Y")), m.group(0)

    m = re.search(r"\b(all time|ever|since (?:the )?start|all data|whole period|overall|by month|monthly|trend|over time)\b", t)
    if m:
        return None, m.group(0)  # caller decides full history

    return default, None
