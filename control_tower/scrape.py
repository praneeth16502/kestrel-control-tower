"""BazaarPulse scraper and SKU matcher (NOTES.md D-04, D-16, F-17..F-20).

Rules this module keeps:
  * robots.txt is honoured, including Crawl-delay (never faster, only slower).
  * Only the site shipped with the pack is crawled; URLs are confined to SITE_URL.
  * A page is trusted only if its own breadcrumb says it is the page we asked for.
    This is what stops the Bengaluru/Chennai `?p=N` pager links (which a static
    server answers with page 1) from producing duplicates or an endless crawl.
"""
import html
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone

from . import config

CITY_REGION = {"mumbai": 1, "bengaluru": 2, "chennai": 2, "delhi": 3}
BRAND_ALIAS = {"kestrel sel.": "Kestrel Select", "kestrel select": "Kestrel Select",
               "amritvalley": "Amrit", "amrit": "Amrit", "kestrel": "Kestrel",
               "coastline": "Coastline", "hillfare": "Hillfare", "marwar": "Marwar",
               "bluepeak": "Bluepeak"}
SUBCAT_ALIAS = {"inst. noodles": "instant noodles", "frzn paratha": "frozen paratha"}
TITLE_RE = re.compile(
    r"(?i)\b(kestrel sel\.|kestrel select|kestrel|amritvalley|amrit|coastline|hillfare|marwar|bluepeak)"
    r"\s+(.+?)\s+(\d+(?:\.\d+)?)\s*(ml|g|kg)\b")
CARD_RE = re.compile(r'<div class="card product-item" data-listing-id="(\d+)">(.*?Last seen:\s*[\d-]+)', re.S)
PAGE_OF_RE = re.compile(r"page (\d+) of (\d+)", re.I)


class Fetcher:
    """Polite HTTP client: robots.txt, crawl delay, same-origin only, bounded retries."""

    def __init__(self, base_url, log=print, min_delay=None):
        self.base = base_url.rstrip("/")
        self.log = log
        self.robots = urllib.robotparser.RobotFileParser()
        self.robots.set_url(self.base + "/robots.txt")
        self.robots.read()
        delay = self.robots.crawl_delay(config.USER_AGENT)
        self.delay = max(float(delay or 0), float(min_delay or 0))
        self._last = 0.0
        self.requests = 0
        self.skipped_by_robots = []

    def get(self, path):
        url = urllib.parse.urljoin(self.base + "/", path.lstrip("/"))
        if not url.startswith(self.base + "/"):
            raise ValueError(f"refusing off-site URL {url}")
        if not self.robots.can_fetch(config.USER_AGENT, url):
            self.skipped_by_robots.append(url)
            return None, None
        for attempt in range(3):
            wait = self._last + self.delay - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.requests += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": config.USER_AGENT})
                with urllib.request.urlopen(req, timeout=15) as r:
                    return r.status, r.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as e:
                if e.code in (404, 410):
                    return e.code, None
                if attempt == 2:
                    return e.code, None
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 2:
                    raise
            time.sleep(2 ** attempt)
        return None, None


def _price(block):
    """Four cities, four markups (F-17). Returns rupees or None."""
    for pat, scale in ((r'class="price">\s*&#8377;\s*([\d,]+(?:\.\d+)?)', 1),
                       (r'class="sellingPrice">\s*INR\s*([\d,]+(?:\.\d+)?)', 1),
                       (r'<em>Rs\.</em>\s*([\d,]+(?:\.\d+)?)', 1),
                       (r'data-price-paise="(\d+)"', 100)):
        m = re.search(pat, block)
        if m:
            return float(m.group(1).replace(",", "")) / scale
    return None


def parse_listing_page(text):
    """Return (page_no, page_count, [card dicts], [rejects])."""
    m = PAGE_OF_RE.search(text)
    page_no, pages = (int(m.group(1)), int(m.group(2))) if m else (None, None)
    cards, rejects = [], []
    for lid, block in CARD_RE.findall(text):
        try:
            title = html.unescape(re.search(r"<strong>(.*?)</strong>", block, re.S).group(1)).strip()
            meta = re.findall(r'<div class="muted">(.*?)</div>', block, re.S)
            retailer, pack, category = [html.unescape(x).strip() for x in meta[0].split("&middot;")]
            mrp = float(re.search(r"MRP\s*&#8377;\s*([\d,]+(?:\.\d+)?)", block).group(1).replace(",", ""))
            price = _price(block)
            last_seen = re.search(r"Last seen:\s*([\d-]+)", block).group(1)
            if price is None or price <= 0 or mrp <= 0:
                raise ValueError("no usable price")
            cards.append(dict(listing_id=int(lid), title=title, retailer=retailer, pack=pack,
                              category=category, shelf_price=round(price, 2), listed_mrp=mrp,
                              in_stock=0 if re.search(r"unavailable|out of stock", block, re.I) else 1,
                              last_seen=last_seen))
        except (AttributeError, ValueError, IndexError) as e:
            rejects.append((int(lid), str(e)))
    return page_no, pages, cards, rejects


def parse_detail_page(text):
    return [(d, float(p)) for d, p in
            re.findall(r"<td>(\d{4}-\d{2}-\d{2})</td><td>&#8377;([\d.]+)</td>", text)]


def crawl(base_url, with_history=False, log=print, min_delay=None):
    f = Fetcher(base_url, log=log, min_delay=min_delay)
    log(f"  robots.txt read; crawl delay {f.delay:.1f}s")
    status, sitemap = f.get("/sitemap.txt")
    entries = [ln.strip() for ln in (sitemap or "").splitlines() if "/city/" in ln]
    if not entries:  # fall back to the home page links
        _, home = f.get("/index.html")
        entries = re.findall(r'href="(/city/[^"]+)"', home or "")
    listings, rejects, problems, notes = {}, [], [], []
    for entry in entries:
        city = entry.split("/city/")[1].split("/")[0]
        status, text = f.get(entry)
        if not text:
            problems.append(f"{entry}: HTTP {status}")
            continue
        page_no, pages, cards, rej = parse_listing_page(text)
        seen_pages = {1}
        _add(listings, cards, city, base_url + entry)
        rejects += rej
        base_dir = entry.rsplit("/", 1)[0]
        hrefs = dict((int(n), h) for h, n in re.findall(r'<a href="([^"]+)">(\d+)</a>', text))
        templates = ["{href}", base_dir + "/index_p{n}.html", base_dir + "/{n}.html",
                     base_dir + "/page/{n}.html"]
        for n in range(2, (pages or 1) + 1):
            ok = False
            for tpl in list(templates):
                cand = tpl.format(n=n, href=hrefs.get(n) or "")
                if not cand:
                    continue
                status, t = f.get(cand)
                if not t:
                    continue
                got, _, cards, rej = parse_listing_page(t)
                if got != n:  # server ignored our page selector (e.g. ?p=N served page 1)
                    if tpl == "{href}":
                        notes.append(f"{city}: pager link {cand} serves page {got}, not {n}; "
                                        "switched to the published index_p{N} scheme")
                    continue
                templates.remove(tpl)
                templates.insert(0, tpl)  # remember the scheme that works for this city
                _add(listings, cards, city, base_url + cand)
                rejects += rej
                seen_pages.add(n)
                ok = True
                break
            if not ok:
                problems.append(f"{city}: page {n} of {pages} unreachable")
        log(f"  {city}: {len(seen_pages)}/{pages} pages, {sum(1 for v in listings.values() if v['city']==city)} listings")
    history = []
    if with_history:
        for lid in sorted(listings):
            status, t = f.get(f"/product/{lid}.html")
            if not t:
                problems.append(f"product {lid}: HTTP {status}")
                continue
            history += [(lid, d, p) for d, p in parse_detail_page(t)]
    return dict(listings=listings, rejects=rejects, problems=problems, notes=notes, history=history,
                requests=f.requests, robots_skipped=f.skipped_by_robots)


def _add(listings, cards, city, url):
    for c in cards:
        if c["listing_id"] in listings:  # last pages repeat page-1 listings (F-17)
            continue
        c.update(city=city, source_url=url)
        listings[c["listing_id"]] = c


def variant_of(title):
    t = title.lower()
    if t.startswith("combo"):
        return "combo"
    if "family pack" in t:
        return "family pack"
    if re.match(r"pack of \d+", t):
        return "pack of " + re.match(r"pack of (\d+)", t).group(1)
    return "single"


def match(listing, products_by_key):
    """Match a listing to a Kestrel SKU (F-20). Returns (product_row, method) or (None, reason)."""
    m = TITLE_RE.search(listing["title"])
    if not m:
        return None, "title not parsed"
    line = BRAND_ALIAS[m.group(1).lower()]
    sub = SUBCAT_ALIAS.get(m.group(2).lower().strip(), m.group(2).lower().strip())
    size = float(m.group(3))
    cands = products_by_key.get((line.lower(), sub, size), [])
    if not cands:
        return None, f"no SKU for {line} / {sub} / {size:g}"
    best = min(cands, key=lambda p: abs(p["mrp_inr"] - listing["listed_mrp"]))
    mrp_ok = abs(best["mrp_inr"] - listing["listed_mrp"]) < 0.5
    if len(cands) == 1:
        return best, "brand+subcategory+size" + ("; MRP confirms" if mrp_ok else "; MRP differs")
    if mrp_ok:
        return best, f"{len(cands)} candidates; resolved by exact MRP"
    return None, f"{len(cands)} candidate SKUs, none with matching MRP"


def store(con, result):
    prods = [dict(r) for r in con.execute("SELECT * FROM dim_product")]
    by_key = {}
    for p in prods:
        by_key.setdefault((p["brand_line"].lower(), p["subcategory"].lower(), p["pack_size_value"]), []).append(p)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    rows, unmatched = [], []
    for lid, c in sorted(result["listings"].items()):
        p, method = match(c, by_key)
        if p is None:
            unmatched.append((lid, method))
        gap = (c["shelf_price"] - p["mrp_inr"]) / p["mrp_inr"] if p else None
        rows.append((lid, c["city"].title(), CITY_REGION.get(c["city"]), c["retailer"], c["title"],
                     variant_of(c["title"]), c["category"], c["pack"], c["shelf_price"], c["listed_mrp"],
                     c["in_stock"], c["last_seen"], p and p["product_id"], p and p["sku_code"], method,
                     p and p["mrp_inr"], p and p["list_price_inr"], gap,
                     int(bool(p) and c["shelf_price"] > p["mrp_inr"] + 0.005),
                     int(bool(p) and c["shelf_price"] < p["list_price_inr"] - 0.005),
                     c["source_url"], now))
    with con:
        con.execute("DELETE FROM f_price")
        con.executemany(f"INSERT INTO f_price VALUES ({','.join('?' * 22)})", rows)
        if result["history"]:
            con.execute("DELETE FROM price_history")
            con.executemany("INSERT OR REPLACE INTO price_history VALUES (?,?,?)", result["history"])
    return len(rows), unmatched


def run(con, base_url=None, with_history=False, log=print):
    from .jobs import record_status
    base_url = base_url or config.SITE_URL
    record_status(con, "bazaarpulse", "running", message=f"crawling {base_url}")
    try:
        result = crawl(base_url, with_history=with_history, log=log)
        n, unmatched = store(con, result)
        msg = (f"{n} listings from {result['requests']} requests; {len(unmatched)} unmatched; "
               f"{len(result['rejects'])} unparseable cards; {len(result['problems'])} unreachable pages; "
               f"robots.txt excluded {len(result['robots_skipped'])} URLs")
        record_status(con, "bazaarpulse", "ok", rows=n, message=msg, success=True)
        log("  " + msg)
        for p in result["notes"] + result["problems"]:
            log("   - " + p)
        return result
    except (urllib.error.URLError, ConnectionError, OSError) as e:
        record_status(con, "bazaarpulse", "error",
                      message=f"site unreachable at {base_url} ({e}); showing last good copy if any")
        log(f"  BazaarPulse unreachable: {e}")
        return None
