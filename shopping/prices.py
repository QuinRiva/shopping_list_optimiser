"""Prices from hotprices.org, copied daily into the app's own history for the products in setup.yaml
(and any added on an item's page).

hotprices drops a product's whole history when one daily scrape misses it, so the app keeps one row
per product per day and never overwrites it. The first time a product is seen, its history is filled
from today's dump plus a Wayback Machine copy of the dump from 2025-04-06 (Sep 2023 to Apr 2025).

Sale rules (from research/README.md):
- usual price on a day: the 90th percentile of the prices within 91 days either side
- deep sale: price at least 30% below the usual price; runs 3 days or less apart are one sale
- chance of a sale within X days: on the past days when the product was not on sale, the share
  after which a sale started within X days
"""
import bisect
import datetime as dt
import gzip
import json
import time
import urllib.request

from . import config
from .db import set_status

URL = "https://hotprices.org/data/latest-canonical.{store}.compressed.json.gz"
WAYBACK_URL = "https://web.archive.org/web/20250406024153id_/https://hotprices.org/data/latest-canonical.{store}.compressed.json.gz"
WAYBACK_DATE = dt.date(2025, 4, 6)
DEPTH = 0.30
MERGE_GAP = 3
USUAL_WINDOW = 91


def _download(url, path, max_age_hours):
    if path.exists() and time.time() - path.stat().st_mtime < max_age_hours * 3600:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "household-shopping-list (sloth)"})
    with urllib.request.urlopen(req, timeout=120) as r:
        body = r.read()
    json.loads(gzip.decompress(body))  # refuse to cache a broken download
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(body)
    tmp.replace(path)
    return path


def fetch_dump(store, max_age_hours=6):
    return _download(URL.format(store=store), config.HOTPRICES_DIR / f"{store}.json.gz", max_age_hours)


def load_dump(path):
    return {str(x["id"]): x for x in json.load(gzip.open(path))}


def dump_date(dump):
    return max(e["date"] for x in dump.values() for e in x["priceHistory"])


def _daily_rows(store, pid, history, end):
    """Expand hotprices change-points to one (store, id, day, price) row per day up to `end` inclusive."""
    h = sorted((dt.date.fromisoformat(e["date"]), float(e["price"])) for e in history)
    rows, i, day, price = [], 0, h[0][0], h[0][1]
    while day <= end:
        while i < len(h) and h[i][0] <= day:
            price = h[i][1]
            i += 1
        rows.append((store, pid, day.isoformat(), price))
        day += dt.timedelta(days=1)
    return rows


def refresh(conn, wanted, max_age_hours=6):
    """Fetch today's dumps and store the day's prices of every wanted (store, product id)."""
    notes = []
    for store, label in config.STORES.items():
        ids = {pid for s, pid in wanted if s == store}
        dump = load_dump(fetch_dump(store, max_age_hours))
        missing = _store(conn, store, ids, dump)
        set_status(conn, f"prices_{store}", dump_date(dump))
        if missing:
            notes.append(f"{label} has no product {', '.join(missing)} today")
    set_status(conn, "prices", "; ".join(notes) or "ok")


def add_product(conn, store, pid):
    """Store one product's prices straight away (a product added on an item's page), from the cached dump."""
    _store(conn, store, {str(pid)}, load_dump(fetch_dump(store, max_age_hours=24 * 7)))


def _store(conn, store, ids, dump):
    """Store today's prices of `ids` from `dump`, with their history the first time. Returns the ids missing."""
    asof = dump_date(dump)
    end = dt.date.fromisoformat(asof)
    with conn:
        for pid in ids & set(dump):
            x = dump[pid]
            conn.execute(
                "INSERT INTO products(store, product_id, name, quantity, unit, last_seen) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(store, product_id) DO UPDATE SET name=excluded.name, quantity=excluded.quantity, "
                "unit=excluded.unit, last_seen=excluded.last_seen",
                (store, pid, x["name"], x.get("quantity"), x.get("unit"), asof))
            conn.executemany("INSERT OR IGNORE INTO prices VALUES (?,?,?,?)",
                             _daily_rows(store, pid, x["priceHistory"], end))
    _wayback(conn, store, ids)
    return sorted(ids - set(dump))


def _wayback(conn, store, ids):
    todo = [r["product_id"] for r in conn.execute(
        "SELECT product_id FROM products WHERE store = ? AND wayback_done = 0", (store,)) if r["product_id"] in ids]
    if not todo:
        return
    path = _download(WAYBACK_URL.format(store=store), config.HOTPRICES_DIR / f"wayback-{store}-20250406.json.gz",
                     max_age_hours=24 * 365 * 10)
    old = load_dump(path)
    last = WAYBACK_DATE - dt.timedelta(days=1)
    with conn:
        for pid in todo:
            if pid in old:
                conn.executemany("INSERT OR IGNORE INTO prices VALUES (?,?,?,?)",
                                 _daily_rows(store, pid, old[pid]["priceHistory"], last))
            conn.execute("UPDATE products SET wayback_done = 1 WHERE store = ? AND product_id = ?", (store, pid))


# --- reading prices back ---------------------------------------------------------------------

def _pct(vals, q):
    vals = sorted(vals)
    k = (len(vals) - 1) * q
    f = int(k)
    c = min(f + 1, len(vals) - 1)
    return vals[f] + (vals[c] - vals[f]) * (k - f)


class History:
    """One product's observed daily prices, with deep-sale days and sale starts worked out."""

    def __init__(self, rows):
        self.ords = [dt.date.fromisoformat(d).toordinal() for d, _ in rows]
        self.prices = [p for _, p in rows]
        n = len(rows)
        self.usual, self.on = [], []
        lo = hi = 0
        for i in range(n):
            while self.ords[lo] < self.ords[i] - USUAL_WINDOW:
                lo += 1
            while hi < n and self.ords[hi] <= self.ords[i] + USUAL_WINDOW:
                hi += 1
            u = _pct(self.prices[lo:hi], 0.9)
            self.usual.append(u)
            self.on.append(self.prices[i] <= (1 - DEPTH) * u + 1e-9)
        self.starts, last_on = [], None
        for o, on in zip(self.ords, self.on):
            if on:
                if last_on is None or o - last_on > MERGE_GAP + 1:
                    self.starts.append(o)
                last_on = o

    @property
    def last_day(self):
        return dt.date.fromordinal(self.ords[-1])

    def sale_chance(self, days):
        """Share of past non-sale days after which a deep sale started within `days` days.

        Returns (share, number of days it is based on), or (None, n) when there is too little history.
        Days whose window falls in a gap in the record are skipped.
        """
        days = max(1, int(days))
        n = y = 0
        for i, o in enumerate(self.ords):
            if self.on[i] or o + days > self.ords[-1]:
                continue
            seen = bisect.bisect_right(self.ords, o + days) - i - 1
            if seen < 0.8 * days:
                continue
            k = bisect.bisect_right(self.starts, o)
            n += 1
            y += k < len(self.starts) and self.starts[k] <= o + days
        return (y / n if n >= 60 else None), n


_hist_cache = {}


def history(conn, store, pid):
    key = (store, pid)
    stamp = conn.execute("SELECT count(*), max(day) FROM prices WHERE store = ? AND product_id = ?", key).fetchone()
    if not stamp[0]:
        return None
    cached = _hist_cache.get(key)
    if cached and cached[0] == tuple(stamp):
        return cached[1]
    rows = conn.execute("SELECT day, price FROM prices WHERE store = ? AND product_id = ? ORDER BY day", key).fetchall()
    h = History([(r["day"], r["price"]) for r in rows])
    _hist_cache[key] = (tuple(stamp), h)
    return h


def product_info(conn, store, pid):
    return conn.execute("SELECT * FROM products WHERE store = ? AND product_id = ?", (store, pid)).fetchone()
