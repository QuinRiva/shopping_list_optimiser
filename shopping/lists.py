"""What to buy: the Needed / Worth grabbing / Holding groups for a store, and the delivery basket."""
import datetime as dt
from dataclasses import dataclass, replace

from . import config, prices
from .entries import normalise, open_entries, other_shops_names


# hotprices unit -> (unit shown, how many of that unit's base it holds)
STORE_URLS = {"coles": "https://www.coles.com.au/product/{id}",
              "woolies": "https://www.woolworths.com.au/shop/productdetails/{id}"}
UNITS = {"g": ("kg", 1000), "ml": ("L", 1000), "cm": ("m", 100), "ea": ("each", 1)}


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
    upgrade: bool
    quantity: float | None = None   # pack size in `unit` (hotprices: g, ml, cm or ea)
    unit: str | None = None

    @property
    def url(self):
        """The product's page on the store's website."""
        return STORE_URLS[self.store].format(id=self.product_id)

    @property
    def saving(self):
        return 1 - self.price / self.usual if self.on_sale and self.usual else 0

    @property
    def per(self):
        """The unit the unit price is in ("kg", "L", "m", "each"), or None without a usable size."""
        return UNITS[self.unit][0] if self.unit in UNITS and self.quantity else None

    @property
    def unit_price(self):
        if self.per is None or self.price is None:
            return None
        return self.price / self.quantity * UNITS[self.unit][1]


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
                     False, product.upgrade)
    fresh = asof is None or h.last_day >= asof
    return Offer(product.store, product.id, info["name"], size_text(info["quantity"], info["unit"]),
                 h.prices[-1], h.usual[-1], h.last_day, fresh and h.on[-1], product.upgrade,
                 info["quantity"], info["unit"])


def best_offer(offers, margin=0.0):
    """The product to buy at one store: the lowest unit price, unless an upgrade is within `margin` of it.

    Unit prices are compared when every priced product has a size in the same unit; otherwise pack prices.
    Ties go to the product listed first in the setup file.
    """
    priced = [o for o in offers if o.price is not None]
    if not priced:
        return offers[0] if offers else None
    by_unit = len({o.per for o in priced}) == 1 and priced[0].per is not None
    cost = (lambda o: o.unit_price) if by_unit else (lambda o: o.price)
    cheapest = min(priced, key=cost)
    upgrades = [o for o in priced if o.upgrade and cost(o) <= cost(cheapest) * (1 + margin) + 1e-9]
    return min(upgrades, key=cost) if upgrades else cheapest


def could_win_on_sale(o, offers, margin):
    """Would a deep sale on `o` make it the product to buy? Only those sales are worth holding out for."""
    if o.usual is None:
        return False
    sale = replace(o, price=o.usual * (1 - prices.DEPTH), on_sale=True)
    return best_offer([sale if x is o else x for x in offers], margin) is sale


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
    best = best_offer(here, item.upgrade_margin)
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
    o = best_offer(there, item.upgrade_margin)
    if o and o.on_sale:
        return Line(entry, item, qty, "holding",
                    f"on special at {config.STORES[other_store]} now (${o.price:.2f}, usually ${o.usual:.2f}); {due_in}", best)
    window = days_left - soon
    chances = []
    for o in [o for offers in (here, there) for o in offers if could_win_on_sale(o, offers, item.upgrade_margin)]:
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


def item_name(setup, entry):
    """The name an entry is remembered by: its setup item's, or its own words when not matched."""
    item = setup.match(entry["text"])
    return item.name if item else entry["text"]


def bought_where(setup, overrides, entry):
    """Where an entry is bought when not at Coles or Woolworths ("pharmacy", "other shops"), else None."""
    item = setup.match(entry["text"])
    other = overrides.get(normalise(item_name(setup, entry)))
    if other is False:
        return None
    if item and item.where:
        return item.where
    return "other shops" if other else None


def other_shops(conn, setup):
    """{where: [entry]} for open entries bought outside the supermarkets."""
    overrides = other_shops_names(conn)
    out = {}
    for e in open_entries(conn):
        where = bought_where(setup, overrides, e)
        if where:
            out.setdefault(where, []).append(e)
    return out


GROUPS = (("needed", "Needed"), ("grab", "Worth grabbing"), ("holding", "Holding"))


def shopping(conn, setup, store, day=None):
    """{group: [Line]} for shopping at `store` on `day` (default today)."""
    from .db import now
    day = day or now().date()
    asof = asof_dates(conn)
    out = {g: [] for g, _ in GROUPS}
    overrides = other_shops_names(conn)
    for e in open_entries(conn):
        if bought_where(setup, overrides, e):
            continue                  # on the Other shops page instead
        line = classify(conn, setup, e, store, day, asof)
        out[line.group].append(line)
    return out


def delivery(conn, setup, day, store=None):
    """The basket for a delivery on `day`: one store, whichever is cheaper for the same items.

    The stores' baskets differ (an item on special at one store is bought there but held at the other), so
    they are compared on the same items: everything either basket would take, at each store's price today,
    counting only the items both stores have a price for.
    """
    views = {s: shopping(conn, setup, s, day) for s in config.STORES}
    baskets = {s: v["needed"] + v["grab"] for s, v in views.items()}
    wanted = {l.entry["id"] for b in baskets.values() for l in b}
    costs = {s: {l.entry["id"]: l.cost for g in v.values() for l in g if l.cost is not None and l.entry["id"] in wanted}
             for s, v in views.items()}
    common = set.intersection(*(set(c) for c in costs.values()))
    totals = {s: sum(c[i] for i in common) for s, c in costs.items()}
    if store is None:
        # cheaper on the same items; if nothing is priced at both, the store that can price more of the basket
        store = min(config.STORES, key=lambda s: (totals[s] if common else 0, -len(costs[s])))
    lines = baskets[store]
    priced = [l for l in lines if l.cost is not None]
    return {"store": store, "lines": lines, "holding": views[store]["holding"],
            "common": len(common), "totals": totals,
            "total": sum(l.cost for l in priced), "priced": len(priced), "unpriced": len(lines) - len(priced)}
