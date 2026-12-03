"""Turn the oauth_token cookie from accounts.google.com/EmbeddedSetup into a Keep master token.

Run inside the container (see README, "Getting the Keep token"):
    docker compose exec shopping python scripts/keep_token.py
It asks for the cookie, exchanges it with gpsoauth, checks the token can read Keep, and writes
secrets/keep.json (outside git, readable only by its owner). The app picks it up within a few minutes.
"""
import getpass
import json
import os
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import gpsoauth  # noqa: E402

from shopping import config  # noqa: E402

EMAIL = os.environ["KEEP_EMAIL"]


def main():
    print(f"Account: {EMAIL}")
    cookie = getpass.getpass("Paste the oauth_token cookie value (starts oauth2_4/), then Enter: ").strip()
    if not cookie:
        sys.exit("No cookie given.")
    device_id = secrets.token_hex(8)
    res = gpsoauth.exchange_token(EMAIL, cookie, device_id)
    token = res.get("Token")
    if not token:
        sys.exit(f"Google did not return a master token: {res}. The cookie lasts only a few minutes; try a fresh one.")

    import gkeepapi
    keep = gkeepapi.Keep()
    keep.authenticate(EMAIL, token, device_id=device_id)
    lists = [n.title for n in keep.all() if type(n).__name__ == "List"]
    print(f"Keep works. Lists visible to {EMAIL}: {lists or 'none'}")

    path = config.KEEP_SECRETS
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"email": EMAIL, "master_token": token, "device_id": device_id}, f)
    print(f"Saved to {path}. The app starts reading Keep within {config.KEEP_POLL_SECONDS // 60} minutes.")


if __name__ == "__main__":
    main()
