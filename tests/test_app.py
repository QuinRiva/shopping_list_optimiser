"""Run with: python -m pytest tests   (no network; Keep is a fake object)"""
import datetime as dt
import gzip
import json

import pytest

from shopping import config, db, entries, keep, lists, prices, setup_file


# --- fakes -----------------------------------------------------------------------------------

class FakeItem:
    def __init__(self, id, text, checked=False):
        self.id, self.text, self.checked, self.deleted = id, text, checked, False

    def delete(self):
        self.deleted = True


class FakeList:
    trashed = deleted = False

    def __init__(self, title, items):
        self.title, self.children = title, items

    @property
    def unchecked(self):
        return [i for i in self.children if not i.checked and not i.deleted]


FakeList.__name__ = "List"


class FakeKeep:
    """Mimics gkeepapi: local deletes only reach the 'server' on a successful sync."""
    fail_sync = False

    def __init__(self, server):
        self.server = server   # {item id: text} of unchecked items on Google's side
        self.lst = None

    def authenticate(self, email, token, device_id=None):
        self._pull()

    def _pull(self):
        self.lst = FakeList("Shopping List", [FakeItem(k, v) for k, v in self.server.items()]
                            + [FakeItem("old", "ticked long ago", checked=True)])

    def sync(self):
        if FakeKeep.fail_sync:
            raise ConnectionError("network down")
        for i in self.lst.children:
            if i.deleted:
                self.server.pop(i.id, None)
        self._pull()

    def all(self):
        return [self.lst]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    prices._hist_cache.clear()      # keyed by product, not by database: one test's history must not leak into another
    c = db.connect(tmp_path / "t.sqlite")
    yield c
    c.close()


def secrets(tmp_path):
    p = tmp_path / "keep.json"
    p.write_text(json.dumps({"email": "bot@example.com", "master_token": "aas_et/x", "device_id": "abc"}))
    return p


# --- Keep ------------------------------------------------------------------------------------

def test_keep_waits_for_token(conn, tmp_path):
    inbox = keep.Inbox(keep_factory=lambda: pytest.fail("must not connect"), secrets_path=tmp_path / "none.json")
    assert inbox.poll(conn) == 0
    assert db.get_status(conn, "keep")[0].startswith("waiting for the Keep token")


@pytest.fixture
def keep_clear(monkeypatch):
    monkeypatch.setattr(config, "KEEP_CLEAR", True)


def test_keep_read_only_by_default_never_changes_keep(conn, tmp_path):
    server = {"k1": "cordial", "k2": "2 milk"}
    inbox = keep.Inbox(keep_factory=lambda: FakeKeep(server), secrets_path=secrets(tmp_path))
    assert inbox.poll(conn) == 2
    assert inbox.poll(conn) == 0                            # no duplicates on the next poll
    assert server == {"k1": "cordial", "k2": "2 milk"}      # Keep untouched
    assert sorted(r["text"] for r in entries.open_entries(conn)) == ["cordial", "milk"]
    del server["k1"]                                        # someone ticks cordial in Keep
    inbox.poll(conn)
    assert [r["text"] for r in entries.open_entries(conn)] == ["milk"]
    assert "read-only" in db.get_status(conn, "keep")[0]


def test_keep_moves_items_in_and_clears_them(conn, tmp_path, keep_clear):
    server = {"k1": "cordial", "k2": "2 milk", "k3": "kale chips"}
    inbox = keep.Inbox(keep_factory=lambda: FakeKeep(server), secrets_path=secrets(tmp_path))
    assert inbox.poll(conn) == 3
    assert server == {}                                     # gone from Keep
    rows = {r["text"]: r for r in entries.open_entries(conn)}
    assert set(rows) == {"cordial", "milk", "kale chips"}
    assert rows["milk"]["quantity"] == 2 and rows["milk"]["source"] == "keep"
    assert inbox.poll(conn) == 0                            # nothing new; checked item untouched
    assert db.get_status(conn, "keep")[0].startswith("ok")


def test_keep_never_loses_or_duplicates_when_delete_fails(conn, tmp_path, keep_clear):
    server = {"k1": "cordial"}
    inbox = keep.Inbox(keep_factory=lambda: FakeKeep(server), secrets_path=secrets(tmp_path))
    FakeKeep.fail_sync = True
    try:
        inbox.poll(conn)                                    # stored, but the Keep delete fails
    finally:
        FakeKeep.fail_sync = False
    assert [r["text"] for r in entries.open_entries(conn)] == ["cordial"]
    assert server == {"k1": "cordial"}                      # still in Keep: nothing lost
    assert db.get_status(conn, "keep")[0].startswith("error")
    inbox.poll(conn)                                        # retry: deleted, not added twice
    assert server == {}
    assert len(entries.open_entries(conn)) == 1


def test_keep_item_not_deleted_if_db_write_fails(conn, tmp_path, monkeypatch, keep_clear):
    server = {"k1": "cordial"}
    inbox = keep.Inbox(keep_factory=lambda: FakeKeep(server), secrets_path=secrets(tmp_path))
    monkeypatch.setattr(entries, "add", lambda *a, **k: (_ for _ in ()).throw(OSError("disk full")))
    inbox.poll(conn)
    assert server == {"k1": "cordial"}


def test_same_item_twice_is_one_entry(conn):
    a = entries.add(conn, "milk", "manual")
    b = entries.add(conn, "Milk", "keep", keep_id="k9")
    assert a == b and len(entries.open_entries(conn)) == 1


# --- parsing and matching --------------------------------------------------------------------

@pytest.mark.parametrize("raw,text,qty", [
    ("milk", "milk", None), ("2 milk", "milk", 2), ("milk x2", "milk", 2), ("milk x 3", "milk", 3),
    ("two bananas", "bananas", 2), ("2L milk", "2L milk", None), ("onion", "onion", None),
    ("milk 2", "milk", 2), ("Tim Tams", "Tim Tams", None),
])
def test_parse(raw, text, qty):
    assert entries.parse(raw) == (text, qty)


SETUP = {
    "items": [
        {"name": "Milk", "kind": "buy-now", "products": [{"store": "coles", "id": 1}]},
        {"name": "Coffee", "aliases": ["moccona"], "kind": "can-wait",
         "products": [{"store": "coles", "id": 2}, {"store": "woolies", "id": 3}]},
        {"name": "Tomato", "kind": "can-wait", "products": [{"store": "coles", "id": 4}]},
    ]
}


def test_matching():
    s = setup_file.parse(SETUP)
    assert s.match("milk").name == "Milk"
    assert s.match("Moccona").name == "Coffee"
    assert s.match("tomatoes").name == "Tomato"
    assert s.match("kale chips") is None


# --- prices and the lists --------------------------------------------------------------------

def put_history(conn, store, pid, series, end, quantity=1, unit="ea"):
    """series: list of (days before end, price) change points."""
    with conn:
        conn.execute("INSERT INTO products(store, product_id, name, quantity, unit, last_seen, wayback_done) "
                     "VALUES (?,?,?,?,?,?,1)", (store, str(pid), f"Product {pid}", quantity, unit, end.isoformat()))
        hist = [{"date": (end - dt.timedelta(days=d)).isoformat(), "price": p} for d, p in series]
        conn.executemany("INSERT INTO prices VALUES (?,?,?,?)", prices._daily_rows(store, str(pid), hist, end))
    db.set_status(conn, f"prices_{store}", end.isoformat())


def sale_every(period, length, days, full=10.0, sale=5.0, on_sale_today=False):
    """Change points for a product that halves in price for `length` days every `period` days."""
    pts = []
    for start in range(days, 0, -period):
        pts += [(start, sale), (start - length, full)]
    pts = [(d, p) for d, p in pts if d >= 0]
    pts.append((0, sale if on_sale_today else full))
    return pts


def test_shopping_groups_and_delivery(conn):
    today = db.now().date()
    s = setup_file.parse(SETUP)
    put_history(conn, "coles", 1, [(400, 3.0)], today)                         # milk, never on sale
    put_history(conn, "coles", 2, sale_every(14, 7, 400), today)               # coffee: on sale every fortnight
    put_history(conn, "woolies", 3, sale_every(14, 7, 400), today)
    put_history(conn, "coles", 4, sale_every(30, 7, 400, on_sale_today=True), today)  # tomato on sale today
    for t in ("2 milk", "coffee", "tomatoes", "kale chips"):
        entries.add(conn, t, "manual")

    g = lists.shopping(conn, s, "coles")
    names = {k: [l.item.name if l.item else l.entry["text"] for l in v] for k, v in g.items()}
    assert names == {"needed": ["Milk", "kale chips"], "grab": ["Tomato"], "holding": ["Coffee"]}
    milk = g["needed"][0]
    assert milk.qty == 2 and milk.cost == 6.0
    assert g["needed"][1].item is None                     # shown as "not matched yet"
    assert "likely on sale" in g["holding"][0].why

    # coffee added 40 days ago is due soon -> needed
    with conn:
        conn.execute("UPDATE entries SET added_at = ? WHERE text = 'coffee'",
                     ((db.now() - dt.timedelta(days=40)).isoformat(),))
    g = lists.shopping(conn, s, "woolies")
    needed = {l.item.name: l for l in g["needed"] if l.item}
    assert set(needed) == {"Milk", "Coffee"}
    assert needed["Milk"].why == "no Woolworths product set up"

    d = lists.delivery(conn, s, today + dt.timedelta(days=1))
    assert d["store"] in config.STORES
    ids = [l.entry["id"] for l in d["lines"]]
    entries.finish(conn, ids, "ordered")
    left = [e["text"] for e in entries.open_entries(conn)]
    assert "milk" not in left and "kale chips" not in left


def test_list_only_item_says_no_product(conn):
    s = setup_file.parse({"items": [{"name": "Polaramine", "where": "pharmacy", "products": []},
                                    {"name": "Wine", "products": []}]})
    entries.add(conn, "polaramine", "manual")
    entries.add(conn, "wine", "manual")
    why = {l.item.name: l.why for l in lists.shopping(conn, s, "coles")["needed"]}
    assert why == {"Wine": "no Coles product set up"}      # Polaramine is on the Other shops page


def test_sale_chance_reflects_history(conn):
    today = db.now().date()
    put_history(conn, "coles", 2, sale_every(14, 7, 400), today)
    put_history(conn, "coles", 1, [(400, 3.0)], today)
    assert prices.history(conn, "coles", "2").sale_chance(14)[0] > 0.9
    assert prices.history(conn, "coles", "1").sale_chance(38)[0] == 0


# --- which product to buy --------------------------------------------------------------------

def o(pid, price, quantity, unit="g", upgrade=False, usual=None):
    return lists.Offer("coles", str(pid), f"P{pid}", "", price, usual or price, None, False, upgrade, quantity, unit)


def test_pick_is_the_lowest_unit_price():
    small, big = o(1, 3.45, 180), o(2, 2.00, 90)          # $19.17/kg vs $22.22/kg
    assert lists.best_offer([big, small]) is small
    assert small.per == "kg" and round(small.unit_price, 2) == 19.17
    assert lists.best_offer([o(1, 5.0, 1, "ea"), o(2, 4.0, 1000)]).product_id == "2"   # mixed units: pack price


@pytest.mark.parametrize("upgrade_price,margin,wins", [
    (6.30, 0.20, True),     # 5% dearer per gram: about the same price
    (7.20, 0.20, True),     # exactly 20% dearer
    (7.30, 0.20, False),    # just outside
    (6.30, 0.0, False),     # an item with no margin
])
def test_upgrade_wins_only_within_the_margin(upgrade_price, margin, wins):
    cheap, up = o(1, 6.00, 130), o(2, upgrade_price, 130, upgrade=True)
    assert (lists.best_offer([cheap, up], margin) is up) == wins


def test_upgrade_margin_from_setup():
    s = setup_file.parse({"defaults": {"upgrade_margin": 0.2}, "items": [
        {"name": "Toothpaste", "products": [{"store": "coles", "id": 1}, {"store": "coles", "id": 2, "upgrade": True}]},
        {"name": "Butter", "upgrade_margin": 0.05, "products": []}]})
    assert [p.upgrade for p in s.items[0].products] == [False, True]
    assert [i.upgrade_margin for i in s.items] == [0.2, 0.05]
    with pytest.raises(ValueError, match="upgrade"):
        setup_file.parse({"items": [{"name": "Milk", "products": [{"store": "coles", "id": 1, "preferred": True}]}]})


def test_pick_on_the_shop_page_and_no_holding_for_sales_that_cannot_win(conn):
    today = db.now().date()
    s = setup_file.parse({"items": [{"name": "Butter", "kind": "can-wait", "products": [
        {"store": "coles", "id": 1}, {"store": "coles", "id": 2, "upgrade": True}]}]})
    put_history(conn, "coles", 1, [(400, 7.00)], today, 500, "g")                       # $14/kg, never on sale
    put_history(conn, "coles", 2, sale_every(14, 7, 400, full=7.25, sale=5.0), today, 250, "g")  # $29/kg, often 31% off
    entries.add(conn, "butter", "manual")
    g = lists.shopping(conn, s, "coles")
    line = g["needed"][0]
    assert line.offer.product_id == "1"                    # store brand: the upgrade is never within 20%
    assert "rarely on sale" in line.why or "not enough" in line.why   # the upgrade's sales are not worth waiting for


# --- other shops -----------------------------------------------------------------------------

def test_other_shops_move_remember_and_undo(conn):
    s = setup_file.parse({"items": [
        {"name": "Polaramine", "where": "pharmacy", "products": []},
        {"name": "Cat litter", "aliases": ["kitty litter"], "kind": "buy-now", "products": [{"store": "coles", "id": 1}]}]})
    today = db.now().date()
    put_history(conn, "coles", 1, [(400, 9.0)], today)
    for t in ("polaramine", "kitty litter", "fish food"):
        entries.add(conn, t, "manual")

    def on_shop_page():
        return sorted(l.item.name if l.item else l.entry["text"] for g in lists.shopping(conn, s, "coles").values() for l in g)

    def other():
        return {w: sorted(lists.item_name(s, e) for e in es) for w, es in lists.other_shops(conn, s).items()}

    assert on_shop_page() == ["Cat litter", "fish food"]   # a `where:` item is not a supermarket thing
    assert other() == {"pharmacy": ["Polaramine"]}

    # "Not a supermarket thing" on a matched and an unmatched entry
    ids = {e["text"]: e["id"] for e in entries.open_entries(conn)}
    entries.set_other_shops(conn, lists.item_name(s, {"text": "kitty litter"}), True)
    entries.set_other_shops(conn, "fish food", True)
    assert on_shop_page() == []
    assert other() == {"pharmacy": ["Polaramine"], "other shops": ["Cat litter", "fish food"]}
    assert lists.delivery(conn, s, today + dt.timedelta(days=1))["lines"] == []

    # remembered: the item comes back by another name (from Keep, say) and lands on Other shops again
    entries.finish(conn, [ids["kitty litter"], ids["fish food"]], "ticked on Other shops")
    entries.add(conn, "cat litter", "keep", keep_id="k1")
    entries.add(conn, "Fish food", "keep", keep_id="k2")
    assert on_shop_page() == []
    assert other()["other shops"] == ["Cat litter", "Fish food"]

    # "Back to supermarket", also for a `where:` item
    entries.set_other_shops(conn, "Cat litter", False)
    entries.set_other_shops(conn, "Polaramine", False)
    assert on_shop_page() == ["Cat litter", "Polaramine"]
    assert other() == {"other shops": ["Fish food"]}


# --- corrections on an item's page ----------------------------------------------------------

from shopping import catalogue, choices, web  # noqa: E402


def dump_entry(store, pid, name, price, quantity, unit="g"):
    return {"id": pid, "name": name, "price": price, "priceHistory": [{"date": "2026-01-01", "price": price}],
            "unit": unit, "quantity": quantity, "store": store}


CATALOGUE = {
    "coles": [dump_entry("coles", 11, "Coles Salted Butter", 5.00, 500),                      # $10/kg
              dump_entry("coles", 12, "Lurpak Butter Slightly Salted", 2.90, 250),            # $11.60/kg
              dump_entry("coles", 13, "Lurpak Butter Spreadable Slightly Salted", 5.20, 250),  # $20.80/kg
              dump_entry("coles", 14, "Lurpak Butter Spreadable Slightly Salted", 9.00, 400),  # $22.50/kg
              dump_entry("coles", 15, "Western Star Butter", 6.50, 500)],                     # $13/kg
    "woolies": [dump_entry("woolies", 21, "Woolworths Salted Butter", 5.00, 500),
                dump_entry("woolies", 22, "Lurpak Butter Slightly Salted Butter", 3.00, 250),
                dump_entry("woolies", 23, "Lurpak Butter Spreadable Slightly Salted", 6.50, 250),
                dump_entry("woolies", 24, "Head & Shoulders Shampoo", 13.00, 850, "ml")],
}

BUTTER = {"items": [{"name": "Butter", "aliases": ["lurpak"], "kind": "buy-now", "products": [
    {"store": "coles", "id": 11, "name": "Coles Salted Butter 500g"},
    {"store": "coles", "id": 12, "name": "Lurpak Butter Slightly Salted 250g"},
    {"store": "coles", "id": 15, "name": "Western Star Butter 500g"},
    {"store": "woolies", "id": 21, "name": "Woolworths Salted Butter 500g"},
    {"store": "woolies", "id": 22, "name": "Lurpak Butter Slightly Salted Butter 250g", "upgrade": True}]}]}


@pytest.fixture
def shop(conn, tmp_path, monkeypatch):
    """A fake hotprices catalogue for both stores, with every product's price stored."""
    hp = tmp_path / "hotprices"
    hp.mkdir()
    for store, products in CATALOGUE.items():
        with gzip.open(hp / f"{store}.json.gz", "wt") as f:
            json.dump(products, f)
    monkeypatch.setattr(config, "HOTPRICES_DIR", hp)
    monkeypatch.setattr(prices, "_wayback", lambda *a: None)
    catalogue._cache["stamp"] = None
    s = setup_file.parse(BUTTER)
    prices.refresh(conn, s.products())
    entries.add(conn, "butter", "manual")
    return s


def pick(conn, s, store):
    line = lists.shopping(conn, choices.apply(conn, s), store)["needed"][0]
    return line.offer.product_id if line.offer else None


def test_brand_guess():
    assert catalogue.brand("Head & Shoulders Clean & Balanced Shampoo") == "Head & Shoulders"
    assert catalogue.brand("Mt Franklin Still Water") == "Mt Franklin"
    assert catalogue.brand("Lurpak Butter Spreadable") == "Lurpak"
    assert catalogue.brand_key("Cottee's Jam") == catalogue.brand_key("Cottees Jam") == "cottees"


@pytest.mark.parametrize("brand,rule,coles,woolies", [
    (None, None, "11", "22"),              # setup: cheapest per kg at Coles; Lurpak is an upgrade within 20% at Woolworths
    ("lurpak", "prefer", "12", "22"),      # $11.60/kg is within 20% of $10/kg
    ("lurpak", "ok", "11", "21"),          # OK overrides setup.yaml's upgrade mark
    ("lurpak", "never", "11", "21"),
    ("coles", "never", "12", "22"),        # next cheapest per kg after the store brand
    ("western", "only", "15", "22"),       # Only applies where the brand is sold; Woolworths keeps its pick
    ("lurpak", "only", "12", "22"),
])
def test_brand_rules(conn, shop, brand, rule, coles, woolies):
    item = shop.items[0]
    if brand:
        choices.set_brand(conn, item, brand, rule)
    assert (pick(conn, shop, "coles"), pick(conn, shop, "woolies")) == (coles, woolies)
    opts, rules = choices.options(conn, item)
    if brand:
        assert choices.brand_state(brand, opts, rules) == rule
    else:
        assert choices.brand_state("lurpak", opts, rules) == "ok"            # mixed: one store's Lurpak is an upgrade
        assert choices.brand_state("woolworths", opts, rules) == "ok"


def test_never_one_product_and_allow_again(conn, shop):
    item = shop.items[0]
    choices.set_never(conn, item, "coles", "11")
    assert pick(conn, shop, "coles") == "12"
    assert pick(conn, shop, "woolies") == "22"                                  # other store untouched
    choices.set_never(conn, item, "coles", "11", False)
    assert pick(conn, shop, "coles") == "11"


def test_add_from_the_catalogue(conn, shop):
    item = shop.items[0]
    assert catalogue.search("lurpak spreadable")["coles"] == (
        [p for p in catalogue._load()["products"] if p["id"] in ("13", "14")], 2)
    choices.add(conn, item, "woolies", 23)
    assert prices.history(conn, "woolies", "23") is not None                   # priced straight away
    assert ("woolies", "23") in choices.wanted(conn, shop)                     # and kept up to date daily
    choices.set_brand(conn, item, "lurpak", "only")
    choices.set_never(conn, item, "woolies", "22")
    assert pick(conn, shop, "woolies") == "23"
    choices.remove(conn, item, "woolies", 23)
    assert pick(conn, shop, "woolies") is None or pick(conn, shop, "woolies") == "21"


def test_choices_win_over_setup_and_survive_a_redraft(conn, shop, tmp_path):
    item = shop.items[0]
    choices.set_brand(conn, item, "woolworths", "never")
    choices.set_never(conn, item, "coles", "11")
    # a re-drafted setup.yaml: same item name, products in another order, a new alias
    redrafted = setup_file.parse({"items": [{**BUTTER["items"][0], "aliases": ["lurpak", "spreadable"],
                                             "products": list(reversed(BUTTER["items"][0]["products"]))}]})
    c2 = db.connect(tmp_path / "t.sqlite")                                     # a fresh connection, as after a restart
    assert pick(c2, redrafted, "coles") == "12" and pick(c2, redrafted, "woolies") == "22"
    c2.close()


def test_butter_wrong_product_fixed_on_the_item_page(conn, shop, tmp_path, monkeypatch):
    """Butter picks block butter; search "lurpak spreadable" and Use only this at each store."""
    setup_path = tmp_path / "setup.yaml"
    import yaml
    setup_path.write_text(yaml.safe_dump(BUTTER))
    monkeypatch.setattr(config, "SETUP_FILE", setup_path)
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "t.sqlite")
    setup_file._cache.update(mtime=None, setup=None)
    client = web.app.test_client()

    shop_page = client.get("/shop/coles").get_data(as_text=True)
    assert 'href="/item/Butter?back=' in shop_page and "Coles Salted Butter" in shop_page

    page = client.get("/item/Butter?q=lurpak+spreadable&back=/shop/coles").get_data(as_text=True)
    assert "Lurpak Butter Spreadable Slightly Salted" in page and "Use only this" in page
    for store, pid in (("coles", "13"), ("woolies", "23")):
        r = client.post("/item/Butter/product", data={"store": store, "id": pid, "do": "only",
                                                      "back": "/shop/coles", "q": "lurpak spreadable"})
        assert r.status_code == 303 and r.headers["Location"].startswith("/item/Butter?")
    # the other Lurpak Spreadable size competes again with an Add
    assert client.post("/item/Butter/product", data={"store": "coles", "id": "14", "do": "add"}).status_code == 303

    assert pick(conn, setup_file.load(), "coles") == "13"                      # $20.80/kg beats $22.50/kg
    assert pick(conn, setup_file.load(), "woolies") == "23"
    assert "Lurpak Butter Spreadable" in client.get("/shop/coles").get_data(as_text=True)
    assert "Coles Salted Butter" not in client.get("/shop/coles").get_data(as_text=True)
    item_page = client.get("/item/Butter").get_data(as_text=True)
    assert item_page.count("✓ pick") == 2
    assert 'href="https://www.coles.com.au/product/13" target="_blank"' in item_page
    for path in ("/", "/shop/coles", "/shop/woolies", "/delivery", "/items", "/other", "/item/Butter",
                 "/item/Butter?q=butter"):
        assert client.get(path).status_code == 200, path
    assert "not set up yet" in client.get("/item/Nope").get_data(as_text=True)
    assert client.post("/item/Nope/brand", data={"brand": "x", "rule": "never"}).status_code == 404


def test_delivery_compares_the_same_items_at_both_stores(conn):
    """Cordial is on special at Woolworths, so Woolworths' trolley takes it and Coles holds it: the stores are
    compared on the same items anyway, cordial at Coles' price today included."""
    today = db.now().date()
    s = setup_file.parse({"items": [
        {"name": "Cheese", "products": [{"store": "coles", "id": 1}, {"store": "woolies", "id": 2}]},
        {"name": "Cordial", "kind": "can-wait", "products": [{"store": "coles", "id": 3}, {"store": "woolies", "id": 4}]},
        {"name": "Salad seeds", "products": []}]})
    put_history(conn, "coles", 1, [(400, 10.0)], today)
    put_history(conn, "woolies", 2, [(400, 10.0)], today)
    put_history(conn, "coles", 3, [(400, 5.70)], today)                             # never on sale at Coles
    put_history(conn, "woolies", 4, sale_every(200, 7, 400, full=5.90, sale=2.95, on_sale_today=True), today)
    for t in ("cheese", "cordial", "salad seeds"):
        entries.add(conn, t, "manual")

    d = lists.delivery(conn, s, today + dt.timedelta(days=1))
    assert d["store"] == "woolies"
    assert d["common"] == 2 and d["totals"] == {"coles": 15.70, "woolies": 12.95}
    assert (d["total"], d["priced"], d["unpriced"]) == (12.95, 2, 1)             # salad seeds has no price
    coles = lists.delivery(conn, s, today + dt.timedelta(days=1), "coles")
    assert [l.item.name for l in coles["lines"]] == ["Cheese", "Salad seeds"]    # cordial held at Coles
    assert coles["totals"] == d["totals"]                                        # same comparison either way


def test_products_link_to_the_store_website():
    assert o(5393910, 1, 1).url == "https://www.coles.com.au/product/5393910"
    assert lists.Offer("woolies", "223865", "", "", 1, 1, None, False, False).url == \
        "https://www.woolworths.com.au/shop/productdetails/223865"


@pytest.fixture
def client(conn, shop, tmp_path, monkeypatch):
    import yaml
    setup_path = tmp_path / "setup.yaml"
    setup_path.write_text(yaml.safe_dump({"items": [*BUTTER["items"],
        {"name": "Soft drink", "aliases": ["soda"], "products": [{"store": "woolies", "id": 24}]}]}))
    monkeypatch.setattr(config, "SETUP_FILE", setup_path)
    monkeypatch.setattr(config, "DB_FILE", tmp_path / "t.sqlite")
    setup_file._cache.update(mtime=None, setup=None)
    return web.app.test_client()


def names_on(conn, store):
    s = choices.apply(conn, setup_file.load())
    return {l.entry["text"]: (l.item.name if l.item else None, l.offer.product_id if l.offer else None)
            for g in lists.shopping(conn, s, store).values() for l in g}


def test_words_not_set_up_become_an_item_or_mean_an_existing_one(conn, client):
    entries.add(conn, "Spreadable stuff", "manual")
    entries.add(conn, "Can of drink", "manual")
    page = client.get("/shop/coles").get_data(as_text=True)
    assert 'href="/item/Can%20of%20drink?back=' in page and 'class="unset"' in page and "Not set up yet: tap the name" in page and "Not a supermarket thing" in page

    # "Can of drink" is Soft drink: suggested, and remembered for next time
    page = client.get("/item/Can%20of%20drink?back=/shop/coles").get_data(as_text=True)
    assert "not set up yet" in page and "Same as Soft drink" in page
    r = client.post("/item/Can of drink/same-as", data={"item": "Soft drink", "back": "/shop/coles"})
    assert r.headers["Location"].startswith("/item/Soft%20drink")
    assert names_on(conn, "woolies")["Can of drink"] == ("Soft drink", "24")
    assert "“can of drink” ✕" in client.get("/item/Soft drink").get_data(as_text=True)

    # "Spreadable stuff" is new: adding a product makes it an item, with that product
    assert "Lurpak" in client.get("/item/Spreadable stuff?q=lurpak spreadable").get_data(as_text=True)
    client.post("/item/Spreadable stuff/product", data={"store": "coles", "id": "13", "do": "add"})
    assert names_on(conn, "coles")["Spreadable stuff"] == ("Spreadable stuff", "13")
    assert "Today's pick" in client.get("/item/Spreadable stuff").get_data(as_text=True)

    # kind can be changed, and survives a restart (a fresh connection)
    client.post("/item/Spreadable stuff/settings", data={"kind": "can-wait"})
    client.post("/item/Spreadable stuff/settings", data={"quantity": "3"})
    client.post("/item/Spreadable stuff/settings", data={"deadline_days": "30"})
    item = choices.find(conn, setup_file.load(), "spreadable stuff")
    assert (item.kind, item.quantity, item.deadline_days) == ("can-wait", 3, 30)
    assert client.post("/item/Spreadable stuff/settings", data={"quantity": "0"}).status_code == 400
    assert names_on(conn, "coles")["Spreadable stuff"][0] == "Spreadable stuff"
    line = next(l for g in lists.shopping(conn, choices.apply(conn, setup_file.load()), "coles").values()
                for l in g if l.entry["text"] == "Spreadable stuff")
    assert line.qty == 3
    assert choices.apply(conn, setup_file.load()).match("can of drink").name == "Soft drink"

    # and "same as" can be forgotten
    client.post("/item/Soft drink/forget", data={"alias": "can of drink"})
    assert names_on(conn, "coles")["Can of drink"] == (None, None)
    for path in ("/", "/shop/coles", "/shop/woolies", "/delivery", "/items", "/other"):
        assert client.get(path).status_code == 200, path


def test_an_item_made_here_can_be_merged_into_an_existing_one(conn, client):
    """Can of drink was made an item with Add, but it is Soft drink: merging takes Soft drink's quantity."""
    entries.add(conn, "Can of drink", "manual")
    client.post("/item/Can of drink/product", data={"store": "woolies", "id": "23", "do": "add"})
    client.post("/item/Soft drink/settings", data={"quantity": "3"})
    page = client.get("/item/Can of drink").get_data(as_text=True)
    assert "Made here from" in page
    r = client.post("/item/Can of drink/same-as", data={"item": "Soft drink"})
    assert r.headers["Location"].startswith("/item/Soft%20drink")
    line = next(l for l in lists.shopping(conn, choices.apply(conn, setup_file.load()), "woolies")["needed"]
                if l.entry["text"] == "Can of drink")
    assert (line.item.name, line.qty) == ("Soft drink", 3)
    opts, _ = choices.options(conn, choices.find(conn, setup_file.load(), "soft drink"))
    assert {o.product.id for o in opts} == {"24", "23"}                        # the added product moved over
    assert "Made here from" not in client.get("/item/Soft drink").get_data(as_text=True)
    assert "“can of drink” ✕" in client.get("/item/Soft drink").get_data(as_text=True)
