"""Run everything in one process: the web page, the Keep poller and the daily price refresh."""
import logging
import threading
import time

from waitress import serve

from . import choices, config, db, keep, prices, setup_file
from .web import app

log = logging.getLogger("shopping")


def keep_loop():
    inbox = keep.Inbox()
    while True:
        c = db.connect()
        try:
            n = inbox.poll(c)
            if n:
                log.info("%s %d new item(s) from Keep", "moved" if config.KEEP_CLEAR else "copied", n)
        finally:
            c.close()
        time.sleep(config.KEEP_POLL_SECONDS)


def prices_loop():
    """Refresh once a day after PRICE_REFRESH_HOUR, and whenever the setup file names new products."""
    done_day, done_products = None, None
    while True:
        wait = 5 * 60
        c = db.connect()
        try:
            wanted = choices.wanted(c, setup_file.load())
            now = db.now()
            due_today = now.hour >= config.PRICE_REFRESH_HOUR and done_day != now.date()
            # never-seen products get their history straight away, from the cached dump if there is one
            if due_today or wanted != done_products:
                prices.refresh(c, wanted, max_age_hours=6 if due_today else 24)
                done_products = wanted
                if due_today:
                    done_day = now.date()
                log.info("prices refreshed: %s", db.get_status(c, "prices")[0])
        except Exception as e:  # noqa: BLE001 - retried in 30 minutes, shown on the page
            log.exception("price refresh failed")
            db.set_status(c, "prices", f"refresh failed ({e}); showing the last prices")
            wait = 30 * 60
        finally:
            c.close()
        time.sleep(wait)


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db.connect().close()
    threading.Thread(target=keep_loop, daemon=True, name="keep").start()
    threading.Thread(target=prices_loop, daemon=True, name="prices").start()
    log.info("serving on port %d", config.PORT)
    serve(app, host="0.0.0.0", port=config.PORT, threads=8)


if __name__ == "__main__":
    main()
