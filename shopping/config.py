"""Paths and settings, all overridable by environment variables (see compose.yaml)."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("DATA_DIR", ROOT / "data"))
SETUP_FILE = Path(os.environ.get("SETUP_FILE", ROOT / "setup.yaml"))
KEEP_SECRETS = Path(os.environ.get("KEEP_SECRETS", ROOT / "secrets" / "keep.json"))
DB_FILE = DATA_DIR / "shopping.sqlite"
HOTPRICES_DIR = DATA_DIR / "hotprices"

TZ = ZoneInfo(os.environ.get("TZ_NAME", "Australia/Sydney"))
PORT = int(os.environ.get("PORT", "8788"))

# Which Keep list is the inbox (case-insensitive title match).
KEEP_LIST_TITLE = os.environ.get("KEEP_LIST_TITLE", "Shopping list")
# Off (the default): Keep is only read, never changed; an item ticked or removed in Keep closes it here.
# On: items are moved out of Keep into the app (Keep becomes an empty inbox).
KEEP_CLEAR = os.environ.get("KEEP_CLEAR", "0") == "1"
KEEP_POLL_SECONDS = int(os.environ.get("KEEP_POLL_SECONDS", "180"))

# hotprices publishes about 23:45 UTC (10:45 Sydney summer time); refresh after this local hour.
PRICE_REFRESH_HOUR = int(os.environ.get("PRICE_REFRESH_HOUR", "12"))

STORES = {"coles": "Coles", "woolies": "Woolworths"}
