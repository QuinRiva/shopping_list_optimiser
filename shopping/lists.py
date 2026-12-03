"""What to buy: the Needed / Worth grabbing / Holding groups for a store, and the delivery basket."""
import datetime as dt
from dataclasses import dataclass

from . import config, prices
from .entries import open_entries


@dataclass
class Offer:
    store: str
    product_id: str
    name: str
    size: str
    price: float | None
    usual: float | None
    day: dt.date | None       # the day the price is from
    on_sale: bool
    preferred: bool

    @property
    def saving(self):
        return 1 - self.price / self.usual if self.on_sale and self.usual else 0


@dataclass
class Line:
    entry: object
    item: object              # setup Item, or None when not matched yet
    qty: int
    group: str                # needed | grab | holding
    why: str
    offer: Offer | None = None

    @property
    def cost(self):
        return self.offer.price * self.qty if self.offer and self.offer.price is not None else None


def size_text(quantity, unit):
    if not quantity:
        return ""
    q = float(quantity)
    if unit == "g" and q >= 1000:
        q, unit = q / 1000, "kg"
    elif unit == "ml" and q >= 1000:
        q, unit = q / 1000, "L"
    elif unit == "ea":
        return f"{q:g} pack" if q > 1 else ""
    return f"{q:g}{unit}"


def offer(conn, product, asof):
    """Today's price of a setup product. Prices older than the latest dump are shown with their date."""
    info = prices.product_info(conn, product.store, product.id)
    h = prices.history(conn, product.store, product.id)
    if not info or not h:
        return Offer(product.store, product.id, product.name or f"product {product.id}", "", None, None, None,
                     False, product.preferred)
    fresh = asof is None or h.last_day >= asof
    return Offer(product.store, product.id, info["name"], size_text(info["quantity"], info["unit"]),
                 h.prices[-1], h.usual[-1], h.last_day, fresh and h.on[-1], product.preferred)


def best_offer(offers):
    """On special beats everything (cheapest first); otherwise the preferred product, else the cheapest."""
    priced = [o for o in offers if o.price is not None]
    on = [o for o in priced if o.on_sale]
    if on:
        return min(on, key=lambda o: o.price)
    pref = [o for o in offers if o.preferred]
    if pref:
        return pref[0]
    return min(priced, key=lambda o: o.price) if priced else (offers[0] if offers else None)


def asof_dates(conn):
    from .db import get_status
    out = {}
    for store in config.STORES:
        v, _ = get_status(conn, f"prices_{store}")
        out[store] = dt.date.fromisoformat(v) if v else None
    return out


def classify(conn, setup, entry, store, day, asof):
    item = setup.match(entry["text"])
    if item is None:
        return Line(entry, None, entry["quantity"] or 1, "needed", "")  # the page tags it "not matched yet"
    qty = entry["quantity"] or item.quantity
    here = [offer(conn, p, asof.get(p.store)) for p in item.at(store)]
    other_store = next(s for s in config.STORES if s != store)
    there = [offer(conn, p, asof.get(p.store)) for p in item.at(other_store)]
    best = best_offer(here)
    no_product = None if here else (f"from the {item.where}" if item.where
                                    else f"no {config.STORES[store]} product set up")

    if item.kind == "buy-now":
        why = no_product or ("on special" if best and best.on_sale else "")
        return Line(entry, item, qty, "needed", why, best)

    added = dt.datetime.fromisoformat(entry["added_at"]).date()
    days_left = item.deadline_days - (day - added).days
    due_in = "overdue" if days_left < 0 else f"due in {days_left} day{'s' if days_left != 1 else ''}"
    if best and best.on_sale:
        return Line(entry, item, qty, "grab", due_in, best)
    soon = setup.defaults["due_soon_days"]
    if days_left <= soon:
        return Line(entry, item, qty, "needed", no_product or due_in, best)
    on_there = [o for o in there if o.on_sale]
    if on_there:
        o = min(on_there, key=lambda o: o.price)
        return Line(entry, item, qty, "holding",
                    f"on special at {config.STORES[other_store]} now (${o.price:.2f}, usually ${o.usual:.2f}); {due_in}", best)
    window = days_left - soon
    chances = []
    for o in here + there:
        h = prices.history(conn, o.store, o.product_id)
        if h:
            p, _ = h.sale_chance(window)
            if p is not None:
                chances.append((p, o))
    if chances:
        p, o = max(chances, key=lambda c: c[0])
        if p >= setup.defaults["hold_if_sale_chance"]:
            return Line(entry, item, qty, "holding",
                        f"likely on sale at {config.STORES[o.store]} within {window} days "
                        f"(so far {p:.0%} of the time); {due_in}", best)
        why = f"rarely on sale ({p:.0%} chance in {window} days), no point waiting"
    else:
        why = "not enough price history to wait for a sale"
    return Line(entry, item, qty, "needed", no_product or why, best)


GROUPS = (("needed", "Needed"), ("grab", "Worth grabbing"), ("holding", "Holding"))


def shopping(conn, setup, store, day=None):
    """{group: [Line]} for shopping at `store` on `day` (default today)."""
    from .db import now
    day = day or now().date()
    asof = asof_dates(conn)
    out = {g: [] for g, _ in GROUPS}
    for e in open_entries(conn):
        line = classify(conn, setup, e, store, day, asof)
        out[line.group].append(line)
    return out


def delivery(conn, setup, day, store=None):
    """The basket for a delivery on `day`: one store, whichever is cheaper for the items both can supply."""
    views = {s: shopping(conn, setup, s, day) for s in config.STORES}
    baskets = {s: v["needed"] + v["grab"] for s, v in views.items()}
    costs = {s: {l.entry["id"]: l.cost for l in b if l.cost is not None} for s, b in baskets.items()}
    common = set.intersection(*(set(c) for c in costs.values()))
    totals = {s: sum(c[i] for i in common) for s, c in costs.items()}
    if store is None:
        # cheaper on the shared items; if nothing is shared, the store that can price more of the basket
        store = min(config.STORES, key=lambda s: (totals[s] if common else 0, -len(costs[s])))
    return {"store": store, "lines": baskets[store], "holding": views[store]["holding"],
            "common": len(common), "totals": totals,
            "total": sum(l.cost for l in baskets[store] if l.cost is not None)}
