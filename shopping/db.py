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
CREATE TABLE IF NOT EXISTS status(key TEXT PRIMARY KEY, value TEXT, at TEXT);
"""


def connect(path=None):
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path or config.DB_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    return conn


def now():
    return dt.datetime.now(config.TZ).replace(microsecond=0)


def set_status(conn, key, value):
    with conn:
        conn.execute("INSERT OR REPLACE INTO status VALUES (?, ?, ?)", (key, value, now().isoformat()))


def get_status(conn, key):
    r = conn.execute("SELECT value, at FROM status WHERE key = ?", (key,)).fetchone()
    return (r["value"], r["at"]) if r else (None, None)
