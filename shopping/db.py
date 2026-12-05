"""SQLite: the list itself, what came in from Keep, and the app's own copy of price history."""
import datetime as dt
import sqlite3

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS entries(
  id INTEGER PRIMARY KEY,
  text TEXT NOT NULL,           -- the item as said or typed, with any quantity removed
  raw TEXT NOT NULL,            -- exactly as it arrived
  quantity INTEGER,             -- a number said by voice; NULL means the usual quantity
  source TEXT NOT NULL,         -- keep | manual
  added_at TEXT NOT NULL,       -- ISO date-time, local
  done_at TEXT,                 -- set when ticked or ordered; the entry leaves the list
  done_how TEXT
);
-- Every Keep item ever read, so a retry after a failed Keep delete never duplicates it.
CREATE TABLE IF NOT EXISTS keep_ingested(
  keep_id TEXT PRIMARY KEY,
  entry_id INTEGER NOT NULL,
  at TEXT NOT NULL
);
-- One row per product per day: the app's own price history (hotprices can drop it).
CREATE TABLE IF NOT EXISTS prices(
  store TEXT NOT NULL,
  product_id TEXT NOT NULL,
  day TEXT NOT NULL,
  price REAL NOT NULL,
  PRIMARY KEY(store, product_id, day)
);
CREATE TABLE IF NOT EXISTS products(
  store TEXT NOT NULL,
  product_id TEXT NOT NULL,
  name TEXT NOT NULL,
  quantity REAL,
  unit TEXT,
  last_seen TEXT,               -- the hotprices date the product was last in the dump
  wayback_done INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(store, product_id)
);
-- "Not a supermarket thing": item names (normalised) moved to the Other shops page (other = 1), or moved
-- back to the supermarket pages (other = 0, which also overrides a `where:` in setup.yaml).
CREATE TABLE IF NOT EXISTS other_shops(
  name TEXT PRIMARY KEY,
  other INTEGER NOT NULL,
  at TEXT NOT NULL
);
-- Corrections made on an item's page, on top of setup.yaml (the app never writes that file). Keyed by the
-- item's name (normalised) and the brand or product, so they survive a re-draft of the file.
-- rule: never | ok | prefer | only (see choices.py)
CREATE TABLE IF NOT EXISTS brand_rules(
  item TEXT NOT NULL,
  brand TEXT NOT NULL,          -- catalogue.brand_key of the product names
  rule TEXT NOT NULL,
  at TEXT NOT NULL,
  PRIMARY KEY(item, brand)
);
CREATE TABLE IF NOT EXISTS product_rules(
  item TEXT NOT NULL,
  store TEXT NOT NULL,
  product_id TEXT NOT NULL,
  name TEXT NOT NULL,           -- the hotprices name, for an added product
  added INTEGER NOT NULL,       -- 1: added from the store's range (not in setup.yaml)
  never INTEGER NOT NULL,       -- 1: excluded on its own
  at TEXT NOT NULL,
  PRIMARY KEY(item, store, product_id)
);
-- Items made in the app for words setup.yaml doesn't know (created = 1), and per-item settings that win
-- over setup.yaml (kind). Keyed by the item's name, normalised.
CREATE TABLE IF NOT EXISTS item_settings(
  item TEXT PRIMARY KEY,
  name TEXT NOT NULL,           -- as shown
  created INTEGER NOT NULL,
  kind TEXT,                    -- buy-now | can-wait, or NULL for setup.yaml's
  at TEXT NOT NULL,
  quantity INTEGER,             -- usual quantity, or NULL for setup.yaml's
  deadline_days INTEGER         -- can-wait deadline, or NULL for setup.yaml's
);
-- "Same as": words (normalised) that mean an existing item, e.g. "can of drink" -> Soft drink.
CREATE TABLE IF NOT EXISTS aliases(
  alias TEXT PRIMARY KEY,
  item TEXT NOT NULL,           -- the item's name, normalised
  at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS status(key TEXT PRIMARY KEY, value TEXT, at TEXT);
"""


def connect(path=None):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path or config.DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(item_settings)")}
    for col in ("quantity", "deadline_days"):          # added after the table was first made
        if col not in cols:
            conn.execute(f"ALTER TABLE item_settings ADD COLUMN {col} INTEGER")
    return conn


def now():
    return dt.datetime.now(config.TZ).replace(microsecond=0)


def set_status(conn, key, value):
    with conn:
        conn.execute("INSERT OR REPLACE INTO status VALUES (?, ?, ?)", (key, value, now().isoformat()))


def get_status(conn, key):
    r = conn.execute("SELECT value, at FROM status WHERE key = ?", (key,)).fetchone()
    return (r["value"], r["at"]) if r else (None, None)
