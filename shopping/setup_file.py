"""The setup file (setup.yaml): what each list item is, and which products are acceptable.

It is re-read whenever it changes on disk, so edits take effect without a restart.
"""
from dataclasses import dataclass, field

import yaml

from . import config
from .entries import normalise

DEFAULTS = {"deadline_days": 45, "due_soon_days": 7, "hold_if_sale_chance": 0.5, "upgrade_margin": 0.20}


@dataclass
class Product:
    store: str
    id: str
    name: str
    upgrade: bool = False    # bought instead of the cheapest when its unit price is within the item's margin


@dataclass
class Item:
    name: str
    aliases: list
    kind: str            # buy-now | can-wait
    deadline_days: int
    quantity: int
    products: list = field(default_factory=list)
    where: str = None    # list-only items bought elsewhere: "pharmacy", "vet", "pet store"
    upgrade_margin: float = DEFAULTS["upgrade_margin"]

    def at(self, store):
        return [p for p in self.products if p.store == store]


@dataclass
class Setup:
    defaults: dict
    items: list
    index: dict          # normalised alias -> Item
    error: str = None

    def match(self, text):
        n = normalise(text)
        for key in (n, n[:-1] if n.endswith("s") else None, n[:-2] if n.endswith("es") else None):
            if key and key in self.index:
                return self.index[key]
        return None

    def products(self):
        return {(p.store, p.id) for i in self.items for p in i.products}


def parse(data):
    data = data or {}
    defaults = {**DEFAULTS, **(data.get("defaults") or {})}
    items, index = [], {}
    for raw in data.get("items") or []:
        name = str(raw["name"])
        kind = str(raw.get("kind", "buy-now")).lower()
        if kind not in ("buy-now", "can-wait"):
            raise ValueError(f"{name}: kind must be buy-now or can-wait, not {kind!r}")
        products = []
        for p in raw.get("products") or []:
            if p["store"] not in config.STORES:
                raise ValueError(f"{name}: store must be one of {', '.join(config.STORES)}, not {p['store']!r}")
            if "preferred" in p:
                raise ValueError(f"{name}: 'preferred' is gone; mark the dearer product 'upgrade: true' instead")
            products.append(Product(p["store"], str(p["id"]), str(p.get("name", "")), bool(p.get("upgrade"))))
        item = Item(name, [str(a) for a in raw.get("aliases") or []], kind,
                    int(raw.get("deadline_days", defaults["deadline_days"])), int(raw.get("quantity", 1)), products,
                    str(raw["where"]) if raw.get("where") else None,
                    float(raw.get("upgrade_margin", defaults["upgrade_margin"])))
        items.append(item)
        for alias in [name, *item.aliases]:
            for key in {normalise(alias), normalise(alias).rstrip("s")}:
                index.setdefault(key, item)
    return Setup(defaults, items, index)


_cache = {"mtime": None, "setup": None}


def load():
    """The current setup. A broken file keeps the last good version and reports the error."""
    try:
        mtime = config.SETUP_FILE.stat().st_mtime
    except FileNotFoundError:
        return Setup(dict(DEFAULTS), [], {}, error=f"{config.SETUP_FILE} not found")
    if mtime != _cache["mtime"]:
        _cache["mtime"] = mtime
        try:
            _cache["setup"] = parse(yaml.safe_load(config.SETUP_FILE.read_text()))
        except Exception as e:  # noqa: BLE001 - shown on the page
            old = _cache["setup"] or Setup(dict(DEFAULTS), [], {})
            _cache["setup"] = Setup(old.defaults, old.items, old.index, error=f"setup.yaml not loaded: {e}")
    return _cache["setup"]
