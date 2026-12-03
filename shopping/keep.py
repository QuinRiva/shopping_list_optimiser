"""Google Keep is the voice inbox: read the shared shopping list as the bot account, move items into the app.

Order matters so that nothing is lost: each item is committed to SQLite (with its Keep id) before it
is deleted from Keep. If the delete never reaches Google, the next poll sees the item again, finds
its Keep id already recorded and simply deletes it again. Ticked (checked) Keep items are history
and are left alone.
"""
import json

from . import config, entries
from .db import set_status


def load_secrets(path=None):
    path = path or config.KEEP_SECRETS
    try:
        s = json.loads(path.read_text())
    except FileNotFoundError:
        return None
    return s if s.get("email") and s.get("master_token") else None


def find_list(keep, title):
    lists = [n for n in keep.all() if type(n).__name__ == "List" and not n.trashed and not n.deleted]
    want = title.strip().lower()
    for n in lists:
        if (n.title or "").strip().lower() == want:
            return n
    for n in lists:
        if "shopping" in (n.title or "").lower():
            return n
    return None


class Inbox:
    def __init__(self, keep_factory=None, secrets_path=None):
        self.keep_factory = keep_factory
        self.secrets_path = secrets_path
        self.keep = None

    def _connect(self, secrets):
        if self.keep_factory is None:
            import gkeepapi
            self.keep_factory = gkeepapi.Keep
        keep = self.keep_factory()
        keep.authenticate(secrets["email"], secrets["master_token"], device_id=secrets.get("device_id"))
        return keep

    def poll(self, conn):
        """Read the Keep list once. Returns the number of items moved into the app."""
        secrets = load_secrets(self.secrets_path)
        if not secrets:
            self.keep = None
            set_status(conn, "keep", "waiting for the Keep token (see README: Getting the Keep token)")
            return 0
        try:
            if self.keep is None:
                self.keep = self._connect(secrets)   # authenticate also syncs
            else:
                self.keep.sync()
            lst = find_list(self.keep, config.KEEP_LIST_TITLE)
            if lst is None:
                set_status(conn, "keep", f"error: no Keep list called '{config.KEEP_LIST_TITLE}' is shared with {secrets['email']}")
                return 0
            moved = 0
            for item in list(lst.unchecked):
                text = (item.text or "").strip()
                if not text:
                    continue
                entries.add(conn, text, "keep", keep_id=item.id)  # committed before Keep is touched
                item.delete()
                moved += 1
            if moved:
                self.keep.sync()
            set_status(conn, "keep", f"ok: reading '{lst.title}'" + (f", moved {moved} item(s) in" if moved else ""))
            return moved
        except Exception as e:  # noqa: BLE001 - shown on the page, retried next poll
            self.keep = None
            msg = str(e) or type(e).__name__
            if "BadAuthentication" in msg or type(e).__name__ == "LoginException":
                msg = f"the Keep token was rejected ({msg}); get a new one (README)"
            set_status(conn, "keep", f"error: {msg}")
            return 0
