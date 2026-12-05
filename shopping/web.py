"""The one mobile page (a few views of it). Home network only, no login."""
import datetime as dt
from urllib.parse import quote, urlencode

from flask import Flask, abort, g, jsonify, redirect, render_template, request

from . import catalogue, choices, config, db, entries, lists, setup_file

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


def current_setup(c):
    """setup.yaml with the corrections made on item pages applied."""
    return choices.apply(c, setup_file.load())


def page_status(c):
    keep, keep_at = db.get_status(c, "keep")
    prices_note, prices_at = db.get_status(c, "prices")
    asof = lists.asof_dates(c)
    return {"keep": keep or "not started yet", "keep_at": (keep_at or "")[11:16],
            "prices": prices_note, "asof": asof, "setup_error": setup_file.load().error}


@app.get("/")
def home():
    c = conn()
    setup = current_setup(c)
    rows = [(e, setup.match(e["text"])) for e in entries.open_entries(c)]
    return render_template("home.html", rows=rows, done=entries.recently_done(c), st=page_status(c),
                           stores=config.STORES)


@app.get("/shop/<store>")
def shop(store):
    if store not in config.STORES:
        abort(404)
    c = conn()
    groups = lists.shopping(c, current_setup(c), store)
    return render_template("shop.html", store=store, label=config.STORES[store], groups=groups,
                           unset=any(l.item is None for ls in groups.values() for l in ls),
                           names=lists.GROUPS, st=page_status(c))


@app.get("/other")
def other():
    c = conn()
    setup = current_setup(c)
    groups = lists.other_shops(c, setup)
    return render_template("other.html", groups=sorted(groups.items()), name=lambda e: lists.item_name(setup, e),
                           st=page_status(c))


@app.post("/other-shops")
def move_other_shops():
    """Move an entry's item to the Other shops page (other=1) or back to the supermarkets (other=0)."""
    c = conn()
    e = c.execute("SELECT * FROM entries WHERE id = ?", (int(request.form["id"]),)).fetchone()
    if e is None:
        abort(404)
    entries.set_other_shops(c, lists.item_name(current_setup(c), e), request.form.get("other") == "1")
    return redirect(request.form.get("back") or "/", 303)


@app.get("/items")
def items():
    """Every item in setup.yaml with today's price of each acceptable product: a check on the setup."""
    c = conn()
    setup = current_setup(c)
    asof = lists.asof_dates(c)
    rows = [(i, [lists.offer(c, p, asof.get(p.store)) for p in i.products]) for i in setup.items]
    picks = {(i.name, s): lists.best_offer([o for o in offers if o.store == s], i.upgrade_margin)
             for i, offers in rows for s in config.STORES}
    m = setup.defaults["upgrade_margin"]
    return render_template("items.html", rows=rows, picks=picks, default_margin=m, margin=f"{m:.0%}",
                           st=page_status(c))


def find_item(name, create=False):
    """The item a name means. Words no item knows are 404, or (create=True) become an item of their own."""
    c = conn()
    item = choices.find(c, setup_file.load(), name)
    if item is None and create and name.strip():
        item = choices.find(c, setup_file.load(), choices.create(c, name))
    if item is None:
        abort(404)
    return item


def suggestions(setup, words, n=2):
    """Items whose name or aliases share a word with `words` ("can of drink" -> Soft drink)."""
    stop = {"a", "an", "of", "the", "for", "and", "some", "more"}
    def ws(t):
        return {w.rstrip("s") for w in entries.normalise(t).split()} - stop
    mine = ws(words)
    scored = [(max(len(mine & ws(a)) for a in [i.name, *i.aliases]), i.name) for i in setup.items]
    return [name for score, name in sorted(scored, key=lambda x: (-x[0], x[1])) if score][:n]


def safe_back(v):
    return v if v and v.startswith("/") and not v.startswith("//") else "/items"


@app.get("/item/<path:name>")
def item_page(name):
    """One item's products grouped by brand, with Never / OK / Prefer / Only per brand, and a search of both
    stores' ranges to add the right product."""
    c = conn()
    item = choices.find(c, setup_file.load(), name)
    new = item is None
    if new:   # words no item knows yet ("corn flakes"): picking a product makes it an item
        name = " ".join(name.split())
        item = setup_file.Item(name[:1].upper() + name[1:], [], "buy-now", 0, 1)
    opts, brand_rules = choices.options(c, item)
    asof = lists.asof_dates(c)
    offers = [lists.offer(c, o.product, asof.get(o.product.store)) for o in opts]
    rows = list(zip(opts, offers))
    picks = {s: lists.best_offer([of for o, of in rows if o.product.store == s and not o.excluded],
                                 item.upgrade_margin) for s in config.STORES}
    brands = {}
    for o, of in rows:
        brands.setdefault(o.brand_key, []).append((o, of))
    def order(kv):
        key, rs = kv
        return (not any(of is picks[of.store] for _, of in rs), all(o.excluded for o, _ in rs), key)
    brands = [(key, rs[0][0].brand, choices.brand_state(key, opts, brand_rules),
               sorted(rs, key=lambda r: (r[0].product.store, r[1].unit_price or 1e9)))
              for key, rs in sorted(brands.items(), key=order)]
    q = request.args.get("q", "").strip() or (name if new else "")
    results = None
    if q:
        listed = {(o.product.store, o.product.id): o for o in opts}
        results = {}
        for s, (ps, total) in catalogue.search(q).items():
            results[s] = ([(lists.Offer(s, p["id"], p["name"], lists.size_text(p["quantity"], p["unit"]), p["price"],
                                        None, None, False, False, p["quantity"], p["unit"]), listed.get((s, p["id"])))
                           for p in ps], total)
    current = current_setup(c)
    return render_template("item.html", item=item, new=new, picks=picks, brands=brands, q=q, results=results,
                           made_here=choices.made_in_app(c, item),
                           suggest=suggestions(current, item.name) if new else [],
                           all_items=sorted(i.name for i in current.items if i.name != item.name),
                           said_as=choices.app_aliases(c, item),
                           back=safe_back(request.args.get("back")), back_label=back_label(request.args.get("back")),
                           margin=f"{item.upgrade_margin:.0%}",
                           st=page_status(c))


def back_label(back):
    path = safe_back(back).split("?")[0]
    if path.startswith("/shop/") and path[6:] in config.STORES:
        return config.STORES[path[6:]]
    return {"/items": "Items", "/delivery": "Delivery"}.get(path, "List")


def back_to_item(item, anchor=""):
    args = {k: v for k, v in (("back", request.form.get("back")), ("q", request.form.get("q"))) if v}
    return redirect(f"/item/{quote(item.name)}" + (f"?{urlencode(args)}" if args else "") + anchor, 303)


@app.post("/item/<path:name>/brand")
def item_brand(name):
    item = find_item(name)
    rule = request.form.get("rule")
    if rule not in choices.RULES:
        abort(400)
    choices.set_brand(conn(), item, request.form["brand"], rule)
    return back_to_item(item, f"#brand-{request.form['brand'].replace(' ', '-')}")


@app.post("/item/<path:name>/product")
def item_product(name):
    c, item = conn(), find_item(name, create=request.form.get("do") in ("add", "only"))
    store, pid, do = request.form["store"], request.form["id"], request.form.get("do")
    if store not in config.STORES:
        abort(400)
    try:
        if do in ("never", "allow"):
            choices.set_never(c, item, store, pid, do == "never")
        elif do == "add":
            choices.add(c, item, store, pid)
        elif do == "only":
            choices.use_only(c, item, store, pid)
        elif do == "remove":
            choices.remove(c, item, store, pid)
        else:
            abort(400)
    except KeyError:
        abort(404)
    return back_to_item(item, "" if do in ("add", "only") else f"#p-{store}-{pid}")


@app.post("/item/<path:name>/same-as")
def item_same_as(name):
    """Words no item knows mean an existing item from now on."""
    c = conn()
    target = find_item(request.form["item"])
    choices.same_as(c, name, target)
    return redirect(f"/item/{quote(target.name)}?back={quote(safe_back(request.form.get('back')))}", 303)


@app.post("/item/<path:name>/forget")
def item_forget(name):
    item = find_item(name)
    choices.forget_alias(conn(), request.form["alias"])
    return back_to_item(item)


@app.post("/item/<path:name>/settings")
def item_settings(name):
    """Buy now / can wait, usual quantity and deadline."""
    item = find_item(name)
    values = {k: request.form[k] for k in ("kind", "quantity", "deadline_days") if request.form.get(k)}
    try:
        choices.set_settings(conn(), item, **values)
    except ValueError:
        abort(400)
    return back_to_item(item)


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
    basket = lists.delivery(c, current_setup(c), day, store)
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
