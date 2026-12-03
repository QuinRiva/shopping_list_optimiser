"""The one mobile page (a few views of it). Home network only, no login."""
import datetime as dt

from flask import Flask, abort, g, jsonify, redirect, render_template, request

from . import config, db, entries, lists, setup_file

app = Flask(__name__)


@app.context_processor
def helpers():
    return {"stores_labels": lambda: list(config.STORES.items()), "stores": config.STORES}


def conn():
    if "db" not in g:
        g.db = db.connect()
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    c = g.pop("db", None)
    if c is not None:
        c.close()


@app.template_filter("money")
def money(v):
    return "" if v is None else f"${v:,.2f}"


@app.template_filter("day")
def day_text(d):
    if not d:
        return "never"
    d = dt.date.fromisoformat(d) if isinstance(d, str) else d
    return d.strftime("%a %-d %b")


def page_status(c):
    keep, keep_at = db.get_status(c, "keep")
    prices_note, prices_at = db.get_status(c, "prices")
    asof = lists.asof_dates(c)
    return {"keep": keep or "not started yet", "keep_at": (keep_at or "")[11:16],
            "prices": prices_note, "asof": asof, "setup_error": setup_file.load().error}


@app.get("/")
def home():
    c = conn()
    setup = setup_file.load()
    rows = [(e, setup.match(e["text"])) for e in entries.open_entries(c)]
    return render_template("home.html", rows=rows, done=entries.recently_done(c), st=page_status(c),
                           stores=config.STORES)


@app.get("/shop/<store>")
def shop(store):
    if store not in config.STORES:
        abort(404)
    c = conn()
    groups = lists.shopping(c, setup_file.load(), store)
    return render_template("shop.html", store=store, label=config.STORES[store], groups=groups,
                           names=lists.GROUPS, st=page_status(c))


@app.get("/items")
def items():
    """Every item in setup.yaml with today's price of each acceptable product: a check on the setup."""
    c = conn()
    setup = setup_file.load()
    asof = lists.asof_dates(c)
    rows = [(i, [lists.offer(c, p, asof.get(p.store)) for p in i.products]) for i in setup.items]
    return render_template("items.html", rows=rows, st=page_status(c))


@app.get("/delivery")
def delivery():
    c = conn()
    today = db.now().date()
    try:
        day = dt.date.fromisoformat(request.args.get("date", ""))
    except ValueError:
        day = today + dt.timedelta(days=1)
    store = request.args.get("store")
    store = store if store in config.STORES else None
    basket = lists.delivery(c, setup_file.load(), day, store)
    return render_template("delivery.html", day=day, today=today, b=basket, stores=config.STORES,
                           chosen=store, st=page_status(c))


@app.post("/add")
def add():
    text = request.form.get("text", "").strip()
    if text:
        entries.add(conn(), text, "manual")
    return redirect(request.form.get("back") or "/", 303)


@app.post("/tick")
def tick():
    entries.finish(conn(), [request.form["id"]], request.form.get("how", "ticked"))
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    return redirect(request.form.get("back") or "/", 303)


@app.post("/undo")
def undo():
    entries.undo(conn(), request.form["id"])
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    return redirect(request.form.get("back") or "/", 303)


@app.post("/ordered")
def ordered():
    store = request.form.get("store", "")
    ids = request.form.getlist("id")
    entries.finish(conn(), ids, f"ordered from {config.STORES.get(store, store)} for {request.form.get('date', '')}")
    return redirect("/", 303)
