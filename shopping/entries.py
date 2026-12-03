"""Adding, ticking and ordering list entries."""
import re

from .db import now

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10, "a dozen": 12, "dozen": 12}
_NUM = r"(?P<n>\d{1,2}|" + "|".join(WORDS) + r")"
_LEAD = re.compile(rf"^\s*{_NUM}\s*(?:x\s+|\s)\s*(?P<rest>.+)$", re.I)
_TRAIL = re.compile(rf"^(?P<rest>.+?)\s+(?:x\s*)?{_NUM}\s*$", re.I)


def parse(raw):
    """'2 milk' / 'milk x2' / 'two milk' -> ('milk', 2); 'milk' -> ('milk', None); '2l milk' is left alone."""
    text = " ".join(raw.split())
    for rx in (_LEAD, _TRAIL):
        m = rx.match(text)
        if m:
            n = m.group("n").lower()
            qty = int(n) if n.isdigit() else WORDS[n]
            if 0 < qty < 100:
                return m.group("rest").strip(" ,.-"), qty
    return text.strip(" ,.-"), None


def normalise(text):
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", text.lower()).split())


def add(conn, raw, source, keep_id=None):
    """Add an item to the list in one transaction. Returns the entry id.

    An item already open on the list (same words) is not added twice. With a keep_id, the Keep
    item is recorded too, so it is never ingested again even if deleting it from Keep fails.
    """
    text, qty = parse(raw)
    if not text:
        return None
    with conn:
        if keep_id is not None:
            r = conn.execute("SELECT entry_id FROM keep_ingested WHERE keep_id = ?", (keep_id,)).fetchone()
            if r:
                return r["entry_id"]
        same = [r for r in conn.execute("SELECT id, text FROM entries WHERE done_at IS NULL")
                if normalise(r["text"]) == normalise(text)]
        if same:
            entry_id = same[0]["id"]
            if qty:
                conn.execute("UPDATE entries SET quantity = ? WHERE id = ?", (qty, entry_id))
        else:
            entry_id = conn.execute(
                "INSERT INTO entries(text, raw, quantity, source, added_at) VALUES (?, ?, ?, ?, ?)",
                (text, raw, qty, source, now().isoformat())).lastrowid
        if keep_id is not None:
            conn.execute("INSERT INTO keep_ingested VALUES (?, ?, ?)", (keep_id, entry_id, now().isoformat()))
    return entry_id


def open_entries(conn):
    return conn.execute("SELECT * FROM entries WHERE done_at IS NULL ORDER BY added_at, id").fetchall()


def finish(conn, entry_ids, how):
    with conn:
        conn.executemany("UPDATE entries SET done_at = ?, done_how = ? WHERE id = ? AND done_at IS NULL",
                         [(now().isoformat(), how, int(i)) for i in entry_ids])


def undo(conn, entry_id):
    with conn:
        conn.execute("UPDATE entries SET done_at = NULL, done_how = NULL WHERE id = ?", (int(entry_id),))


def recently_done(conn, limit=8):
    return conn.execute("SELECT * FROM entries WHERE done_at IS NOT NULL ORDER BY done_at DESC, id DESC LIMIT ?",
                        (limit,)).fetchall()


def set_other_shops(conn, name, other):
    """Remember that an item name is (or is not) bought outside the supermarkets."""
    with conn:
        conn.execute("INSERT OR REPLACE INTO other_shops VALUES (?, ?, ?)", (normalise(name), int(other), now().isoformat()))


def other_shops_names(conn):
    return {r["name"]: bool(r["other"]) for r in conn.execute("SELECT name, other FROM other_shops")}
