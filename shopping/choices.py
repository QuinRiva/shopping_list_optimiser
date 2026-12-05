"""Corrections made on an item's page, applied on top of setup.yaml (which the app never writes).

- Words setup.yaml doesn't know ("corn flakes") become an item of their own when a product is picked for
  them, or are said to be the same as an existing item ("can of drink" is Soft drink).
- An item's kind (buy now / can wait) can be changed.

- A brand of an item is Never (excluded), OK (competes on unit price), Prefer (an upgrade: bought
  when within the item's margin of the cheapest) or Only (at a store where the item has a product of
  that brand, every other brand is excluded). With no choice made, setup.yaml's upgrade marks stand.
- A product can be excluded on its own (Never), and a product from either store's range can be added.

Choices are keyed by item name, brand and product id, so they survive a re-draft of setup.yaml.
"""
from dataclasses import dataclass, replace

from . import catalogue, config, prices
from .db import now
from .entries import normalise
from .setup_file import Item, Product, Setup

RULES = ("never", "ok", "prefer", "only")


@dataclass
class Option:
    """One product of an item, and what the item's choices make of it."""
    product: Product          # with the upgrade mark the choices give it
    brand: str                # as shown
    brand_key: str
    added: bool               # added on the page, not in setup.yaml
    never: bool               # excluded on its own
    excluded: str = None      # why it is left out: "never", "brand never", "only other brands"


def _rows(conn, item):
    k = normalise(item.name)
    brands = {r["brand"]: r["rule"] for r in conn.execute("SELECT brand, rule FROM brand_rules WHERE item = ?", (k,))}
    products = {(r["store"], r["product_id"]): r for r in conn.execute("SELECT * FROM product_rules WHERE item = ?", (k,))}
    return brands, products


def options(conn, item):
    """Every product of `item` (from setup.yaml and added), and the brand rules: ([Option], {brand_key: rule})."""
    brand_rules, rows = _rows(conn, item)
    listed = [(p, False) for p in item.products]
    seen = {(p.store, p.id) for p in item.products}
    listed += [(Product(r["store"], r["product_id"], r["name"]), True)
               for key, r in rows.items() if r["added"] and key not in seen]
    out = []
    for p, added in listed:
        name = p.name or (prices.product_info(conn, p.store, p.id) or {"name": ""})["name"]
        r = rows.get((p.store, p.id))
        b = catalogue.brand_key(name)
        rule = brand_rules.get(b)
        up = {"prefer": True, "ok": False}.get(rule, p.upgrade)
        o = Option(replace(p, upgrade=up), catalogue.brand(name), b, added, bool(r and r["never"]))
        o.excluded = "never" if o.never else ("brand never" if rule == "never" else None)
        out.append(o)
    only = {b for b, rule in brand_rules.items() if rule == "only"}
    for store in config.STORES:
        here = [o for o in out if o.product.store == store and not o.excluded]
        if any(o.brand_key in only for o in here):
            for o in here:
                if o.brand_key not in only:
                    o.excluded = "only other brands"
    return out, brand_rules


def brand_state(brand_key, opts, brand_rules):
    """The state a brand's control shows: its choice, or what setup.yaml amounts to."""
    if brand_key in brand_rules:
        return brand_rules[brand_key]
    mine = [o for o in opts if o.brand_key == brand_key]
    return "prefer" if mine and all(o.product.upgrade for o in mine) else "ok"


def _base(conn, setup):
    """setup.yaml's items plus those made in the app, with kinds changed in the app: before product choices."""
    settings = {r["item"]: r for r in conn.execute("SELECT * FROM item_settings")}
    known = {normalise(i.name) for i in setup.items}
    items = setup.items + [Item(r["name"], [], "buy-now", setup.defaults["deadline_days"], 1, [],
                                upgrade_margin=setup.defaults["upgrade_margin"])
                           for k, r in settings.items() if r["created"] and k not in known]
    out = []
    for item in items:
        r = settings.get(normalise(item.name))
        if r:
            item = replace(item, **{k: r[k] for k in ("kind", "quantity", "deadline_days") if r[k] is not None})
        out.append(item)
    return out


def apply(conn, setup):
    """The setup with the app's choices applied: items made in the app, "same as" words, kinds, and each
    item's products (excluded ones dropped, added ones in)."""
    if not conn.execute("SELECT 1 FROM brand_rules UNION ALL SELECT 1 FROM product_rules UNION ALL "
                        "SELECT 1 FROM item_settings UNION ALL SELECT 1 FROM aliases LIMIT 1").fetchone():
        return setup
    base = _base(conn, setup)
    items = [replace(item, products=[o.product for o in options(conn, item)[0] if not o.excluded]) for item in base]
    by_name = {normalise(i.name): i for i in items}
    index = {k: by_name[normalise(v.name)] for k, v in setup.index.items()}
    for item in items[len(setup.items):]:
        for key in {normalise(item.name), normalise(item.name).rstrip("s")}:
            index.setdefault(key, item)
    for r in conn.execute("SELECT alias, item FROM aliases"):
        if r["item"] in by_name:
            for key in {r["alias"], r["alias"].rstrip("s")}:
                index[key] = by_name[r["item"]]
    return Setup(setup.defaults, items, index, setup.error)


def find(conn, setup, name):
    """The item a name means (its own name, an alias or a "same as"), before product choices; or None."""
    base = {normalise(i.name): i for i in _base(conn, setup)}
    item = base.get(normalise(name)) or apply(conn, setup).match(name)
    return item and base[normalise(item.name)]


def made_in_app(conn, item):
    return bool(conn.execute("SELECT 1 FROM item_settings WHERE item = ? AND created = 1",
                             (normalise(item.name),)).fetchone())


def app_aliases(conn, item):
    return [r["alias"] for r in conn.execute("SELECT alias FROM aliases WHERE item = ? ORDER BY alias",
                                             (normalise(item.name),))]


def wanted(conn, setup):
    """Every (store, product id) whose prices are kept: setup.yaml's and those added on item pages."""
    return setup.products() | {(r["store"], r["product_id"]) for r in conn.execute(
        "SELECT store, product_id FROM product_rules WHERE added = 1")}


# --- making choices ---------------------------------------------------------------------------

def set_brand(conn, item, brand_key, rule):
    if rule not in RULES:
        raise ValueError(rule)
    with conn:
        conn.execute("INSERT OR REPLACE INTO brand_rules VALUES (?, ?, ?, ?)",
                     (normalise(item.name), brand_key, rule, now().isoformat()))


def _set_product(conn, item, store, pid, **cols):
    k, pid = normalise(item.name), str(pid)
    with conn:
        conn.execute("INSERT OR IGNORE INTO product_rules(item, store, product_id, name, added, never, at) "
                     "VALUES (?, ?, ?, '', 0, 0, ?)", (k, store, pid, now().isoformat()))
        for col, v in cols.items():
            conn.execute(f"UPDATE product_rules SET {col} = ?, at = ? WHERE item = ? AND store = ? AND product_id = ?",
                         (v, now().isoformat(), k, store, pid))


def set_never(conn, item, store, pid, never=True):
    _set_product(conn, item, store, pid, never=int(never))


def add(conn, item, store, pid):
    """Add a product from the store's range to the item (and fetch its prices now)."""
    p = catalogue.get(store, pid)
    if p is None:
        raise KeyError(f"{store} has no product {pid}")
    if (store, str(pid)) not in {(x.store, x.id) for x in item.products}:
        _set_product(conn, item, store, pid, added=1, name=p["name"])
    _set_product(conn, item, store, pid, never=0)
    prices.add_product(conn, store, pid)


def remove(conn, item, store, pid):
    """Take an added product off the item again."""
    with conn:
        conn.execute("DELETE FROM product_rules WHERE item = ? AND store = ? AND product_id = ?",
                     (normalise(item.name), store, str(pid)))


def use_only(conn, item, store, pid):
    """Add a product and exclude everything else listed for the item at that store: the fix for a wrong pick."""
    add(conn, item, store, pid)
    opts, brand_rules = options(conn, item)
    mine = next(o for o in opts if o.product.store == store and o.product.id == str(pid))
    for o in opts:
        if o.product.store == store and o is not mine and not o.never:
            set_never(conn, item, store, o.product.id)
    if brand_rules.get(mine.brand_key) == "never":
        # lift the brand's Never, keeping its other products out one by one
        for o in opts:
            if o.brand_key == mine.brand_key and o is not mine:
                set_never(conn, item, o.product.store, o.product.id)
        set_brand(conn, item, mine.brand_key, "ok")


def create(conn, name):
    """Make an item in the app for words setup.yaml doesn't know. Returns it (buy now, quantity 1)."""
    name = " ".join(name.split())
    name = name[:1].upper() + name[1:]
    with conn:
        conn.execute("INSERT OR IGNORE INTO item_settings(item, name, created, kind, at) VALUES (?, ?, 1, NULL, ?)",
                     (normalise(name), name, now().isoformat()))
    return name


def same_as(conn, words, item):
    """Words that mean an existing item from now on. If the words were made an item in the app, it is merged
    into `item`: its added products move there and its own settings go."""
    k, target = normalise(words), normalise(item.name)
    with conn:
        if conn.execute("SELECT 1 FROM item_settings WHERE item = ? AND created = 1", (k,)).fetchone():
            conn.execute("INSERT OR IGNORE INTO product_rules SELECT ?, store, product_id, name, added, never, at "
                         "FROM product_rules WHERE item = ? AND added = 1", (target, k))
            for t in ("product_rules", "brand_rules", "item_settings"):
                conn.execute(f"DELETE FROM {t} WHERE item = ?", (k,))
        conn.execute("INSERT OR REPLACE INTO aliases VALUES (?, ?, ?)", (k, target, now().isoformat()))


def forget_alias(conn, words):
    with conn:
        conn.execute("DELETE FROM aliases WHERE alias = ?", (normalise(words),))


def set_settings(conn, item, **values):
    """Change an item's kind, usual quantity or deadline (over setup.yaml's)."""
    if "kind" in values and values["kind"] not in ("buy-now", "can-wait"):
        raise ValueError(values["kind"])
    for col in ("quantity", "deadline_days"):
        if col in values and not 1 <= int(values[col]) <= 365:
            raise ValueError(f"{col} {values[col]}")
    with conn:
        conn.execute("INSERT OR IGNORE INTO item_settings(item, name, created, kind, at) VALUES (?, ?, 0, NULL, ?)",
                     (normalise(item.name), item.name, now().isoformat()))
        for col, v in values.items():
            if col in ("kind", "quantity", "deadline_days"):
                conn.execute(f"UPDATE item_settings SET {col} = ?, at = ? WHERE item = ?",
                             (v, now().isoformat(), normalise(item.name)))
