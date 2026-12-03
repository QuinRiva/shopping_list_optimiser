"""Load hotprices.org dumps (current + Wayback 2025-04-06 snapshot) and merge per-product price history.

hotprices drops a product's whole history if it is missing from a single day's scrape,
so the current dump alone has short Coles histories. The Wayback snapshot restores
Sep 2023 - Apr 2025; the period between the snapshot and the start of the current
history is unknown (a gap) and is excluded from analysis.
"""
import gzip, json, datetime as dt, os

HP = os.environ.get("HP_DIR", "/tmp/hp")
SNAP_DATE = dt.date(2025, 4, 6)
TODAY = dt.date(2026, 12, 3)

def _load(path):
    return {x["id"]: x for x in json.load(gzip.open(path))}

def load(store):
    cur = _load(f"{HP}/{store}.json.gz")
    old = _load(f"{HP}/wb-{store}-20250406.json.gz")
    return cur, old

def segments(item_cur, item_old):
    """Return list of (start_date, end_date_exclusive, [(date, price) ascending]) observed segments."""
    segs = []
    if item_old is not None:
        h = sorted((dt.date.fromisoformat(e["date"]), e["price"]) for e in item_old["priceHistory"])
        segs.append([h[0][0], SNAP_DATE, h])
    if item_cur is not None:
        h = sorted((dt.date.fromisoformat(e["date"]), e["price"]) for e in item_cur["priceHistory"])
        if segs and h[0][0] <= SNAP_DATE:
            # current history covers the snapshot: it already contains the old one
            segs = []
        segs.append([h[0][0], TODAY + dt.timedelta(days=1), h])
    return segs

def daily(seg):
    """Expand a segment to {date: price} for each day (forward-filled)."""
    start, end, h = seg
    out = {}
    i = 0
    d = start
    p = h[0][1]
    while d < end:
        while i < len(h) and h[i][0] <= d:
            p = h[i][1]; i += 1
        out[d] = p
        d += dt.timedelta(days=1)
    return out
