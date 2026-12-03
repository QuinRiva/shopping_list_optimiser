"""Run with: python -m pytest tests   (no network; Keep is a fake object)"""
import datetime as dt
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
