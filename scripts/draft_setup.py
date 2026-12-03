"""Draft setup.yaml entries by matching item names against the hotprices.org product lists.

    python scripts/draft_setup.py "dishwasher tablets" "peanut butter"     # names as arguments
    python scripts/draft_setup.py --file names.txt                          # one name per line
    python scripts/draft_setup.py --open                                     # items on the list not matched yet

Prints YAML to paste into setup.yaml. For each store the best guess is listed, and the next few are
left as comments to swap in. The cheaper of the two best guesses (per unit) is marked preferred.
Every entry is a draft: check the products, the kind (buy-now / can-wait) and the quantity.
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from shopping import config, db, entries, prices, setup_file  # noqa: E402
from shopping.lists import size_text  # noqa: E402


def words(text):
    return re.findall(r"[a-z0-9]+", text.lower())


def stem(w):
    return w[:-2] if w.endswith("es") and len(w) > 4 else w[:-1] if w.endswith("s") and len(w) > 3 else w


def unit_price(x):
    q = x.get("quantity") or 1
    return x["price"] / q if q else x["price"]


def candidates(name, dump, n=4):
    """Products whose name has every word of `name`. Ranked: the name ends with the item's last word
    ("Coles Skim Milk", not "Milk Duds"), the store's own brand first, fewest extra words, cheapest per unit."""
    want_list = [stem(w) for w in words(name)]
    want = set(want_list)
    scored = []
    for x in dump.values():
        have_list = [stem(w) for w in words(x["name"])]
        have = set(have_list)
        if want and want <= have:
            own = have_list[0] in ("cole", "woolworth")
            scored.append((have_list[-1] != want_list[-1], not own, len(have - want), unit_price(x), x))
    scored.sort(key=lambda s: s[:4])
    return [s[-1] for s in scored[:n]]


def yaml_str(s):
    return '"' + s.replace('"', "'") + '"'


def draft(name, dumps):
    picks = {s: candidates(name, d) for s, d in dumps.items()}
    tops = [(s, p[0]) for s, p in picks.items() if p]
    preferred = min(tops, key=lambda t: unit_price(t[1]))[0] if tops else None
    out = [f"  - name: {yaml_str(name)}", f"    aliases: [{yaml_str(name.lower())}]",
           "    kind: can-wait        # or buy-now", "    quantity: 1", "    products:"]
    if not tops:
        out[-1] = "    products: []        # no match in hotprices; stays a plain list entry"
    for s, p in picks.items():
        for i, x in enumerate(p):
            label = f"{x['name']} {size_text(x.get('quantity'), x.get('unit'))}".strip()
            line = (f"{'' if i == 0 else '# '}- {{store: {s}, id: {x['id']}, name: {yaml_str(label)}"
                    f"{', preferred: true' if i == 0 and s == preferred else ''}}}  # ${x['price']:.2f}")
            out.append("      " + line)
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("names", nargs="*")
    ap.add_argument("--file")
    ap.add_argument("--open", action="store_true", help="draft the open list items that are not matched yet")
    a = ap.parse_args()
    names = list(a.names)
    if a.file:
        names += [l.strip() for l in open(a.file) if l.strip()]
    if a.open:
        setup = setup_file.load()
        names += [e["text"] for e in entries.open_entries(db.connect()) if not setup.match(e["text"])]
    if not names:
        ap.error("give some names, --file or --open")
    dumps = {s: prices.load_dump(prices.fetch_dump(s, max_age_hours=24)) for s in config.STORES}
    print("items:")
    for n in dict.fromkeys(names):
        print(draft(n, dumps))


if __name__ == "__main__":
    main()
