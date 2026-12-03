"""Both stores' whole product range, from the cached hotprices dumps: searching it, and guessing brands.

hotprices has no brand field, so a product's brand is guessed from the start of its name: the first
word, or the first two when the first word is a common word that is not a brand on its own ("Farmers
Union", "Red Bull", "La Casa", "Mt Franklin"), or three for "Head & Shoulders". It is approximate;
a product the guess gets wrong can still be excluded on its own.
"""
import collections
import gzip
import json

from . import config
from .entries import normalise

_cache = {"stamp": None, "products": [], "first": collections.Counter(), "later": collections.Counter()}


def _load():
    paths = [config.HOTPRICES_DIR / f"{s}.json.gz" for s in config.STORES]
    stamp = tuple(p.stat().st_mtime if p.exists() else None for p in paths)
    if stamp != _cache["stamp"]:
        products, first, later = [], collections.Counter(), collections.Counter()
        for store, path in zip(config.STORES, paths):
            if not path.exists():
                continue
            for x in json.load(gzip.open(path)):
                words = x["name"].lower().split()
                if words:
                    first[words[0]] += 1
                    later.update(words[1:])
                products.append({"store": store, "id": str(x["id"]), "name": x["name"], "key": normalise(x["name"]),
                                 "price": x.get("price"), "quantity": x.get("quantity"), "unit": x.get("unit")})
        _cache.update(stamp=stamp, products=products, first=first, later=later)
    return _cache


def brand(name):
    """The brand guessed from a product name, as shown ("Farmers Union")."""
    c = _load()
    words = (name or "").split()
    if not words:
        return "Unknown"
    low = [w.lower() for w in words]
    if len(words) > 2 and low[1] in ("&", "and", "n"):
        return " ".join(words[:3])
    if len(words) > 1 and (len(low[0]) <= 2 or c["later"][low[0]] >= 0.5 * c["first"][low[0]] > 0):
        return " ".join(words[:2])
    return words[0]


def brand_key(name):
    """A brand as stored in the database: "Cottee's" and "Cottees" are one brand."""
    return normalise(brand(name).replace("'", "").replace("\u2019", ""))


def search(query, limit=8):
    """{store: ([product], total matches)} for products whose name holds every word of `query`."""
    words = normalise(query).split()
    out = {s: ([], 0) for s in config.STORES}
    if not words:
        return out
    hits = {s: [] for s in config.STORES}
    for p in _load()["products"]:
        if all(w in p["key"] for w in words):
            hits[p["store"]].append(p)
    for s, ps in hits.items():
        # names that start with the search first, then the shortest (the plainest product)
        ps.sort(key=lambda p: (not p["key"].startswith(words[0]), len(p["key"])))
        out[s] = (ps[:limit], len(ps))
    return out


def get(store, pid):
    return next((p for p in _load()["products"] if p["store"] == store and p["id"] == str(pid)), None)
