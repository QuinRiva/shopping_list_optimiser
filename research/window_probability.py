"""the owner's framing: not "on what date will it be discounted" but "is it likely to be discounted within the next X days".

For X in 14, 21, 30, 45 and for every non-sale day of a product's history:
  outcome = a deep sale (>=30% below usual) starts within (d, d+X]
Split each product's observed days at the midpoint:
  predicted = share of non-sale days in the FIRST half whose X-day window contained a sale start
  actual    = the same share in the SECOND half
Reports the overall rate, calibration by predicted-probability bin (pooled over product-days),
mean absolute error per product, and Brier score vs a constant guess.
Usage: python3 window_probability.py [--all]
"""
import sys, collections, csv
from hp_load import load
from wait_rule_backtest import product_days
from sale_cycles import SAMPLE

XS = (14, 21, 30, 45)
BINS = [(0, .1), (.1, .3), (.3, .5), (.5, .7), (.7, .9), (.9, 1.01)]


def shares(cur_item, old_item):
    """Return {X: (pred, actual, n_second_half_days, overall_share)} or None."""
    rows = []  # (day, on, starts) flattened per segment with a mid split on total days
    segs = product_days(cur_item, old_item)
    days_all = [d for days, *_ in segs for d in days]
    if len(days_all) < 365:
        return None
    mid = sorted(days_all)[len(days_all) // 2]
    out = {}
    for X in XS:
        cnt = {0: [0, 0], 1: [0, 0]}
        for days, prices, ref, on, starts in segs:
            si = 0
            for i, d in enumerate(days):
                if on[i] or (days[-1] - d).days < X:
                    continue
                while si < len(starts) and starts[si] <= d:
                    si += 1
                y = si < len(starts) and (starts[si] - d).days <= X
                h = int(d >= mid)
                cnt[h][0] += 1; cnt[h][1] += y
        if cnt[0][0] < 60 or cnt[1][0] < 60:
            return None
        out[X] = (cnt[0][1] / cnt[0][0], cnt[1][1] / cnt[1][0], cnt[1][0],
                  (cnt[0][1] + cnt[1][1]) / (cnt[0][0] + cnt[1][0]))
    return out


def summarise(results, label):
    lines = [f"{label}: {len(results)} products with >=365 observed days"]
    for X in XS:
        r = [v[X] for v in results]
        overall = sum(a * n for _, a, n, _ in r) / sum(n for *_, n, _ in r)
        cal = collections.defaultdict(lambda: [0, 0.0, 0.0])
        brier = brier0 = 0.0; N = 0
        base = sum(p for p, *_ in r) / len(r)
        for p, a, n, _ in r:
            b = next(b for b in BINS if b[0] <= p < b[1])
            cal[b][0] += n; cal[b][1] += p * n; cal[b][2] += a * n
            # Brier on day-level outcomes: mean over days of (p - y)^2 = a(1-p)^2 + (1-a)p^2
            brier += n * (a * (1 - p) ** 2 + (1 - a) * p ** 2)
            brier0 += n * (a * (1 - base) ** 2 + (1 - a) * base ** 2); N += n
        mae = sum(abs(p - a) for p, a, *_ in r) / len(r)
        within10 = sum(abs(p - a) <= .10 for p, a, *_ in r) / len(r)
        hi = [(p, a) for p, a, *_ in r if p >= .7]
        lines.append(f"  X={X}d: sale starts within X days on {overall:.0%} of non-sale days (later half); "
                     f"per-product |pred-actual| mean {mae:.2f}, within 0.10 for {within10:.0%}; "
                     f"Brier {brier/N:.3f} vs {brier0/N:.3f} for one constant; "
                     f"products predicted >=70%: {len(hi)/len(r):.0%}, their actual mean {sum(a for _, a in hi)/len(hi) if hi else 0:.0%}")
        lines.append("      calibration (predicted bin: days, mean predicted -> actual): " + "; ".join(
            f"{b[0]:.1f}-{min(b[1],1):.1f}: {c[0]} d, {c[1]/c[0]:.2f}->{c[2]/c[0]:.2f}"
            for b, c in sorted(cal.items()) if c[0]))
    return "\n".join(lines)


def main():
    stores = {s: load(s) for s in ("coles", "woolies")}
    if "--all" in sys.argv:
        res = []
        for s, (cur, old) in stores.items():
            for iid in set(cur) | set(old):
                x = cur.get(iid) or old.get(iid)
                if x.get("isWeighted"):
                    continue
                v = shares(cur.get(iid), old.get(iid))
                if v:
                    res.append(v)
        txt = summarise(res, "all products")
        disc = [v for v in res if v[45][3] > 0]
        txt += "\n" + summarise(disc, "products with at least one deep sale")
        open("window_probability_all.txt", "w").write(txt + "\n")
        print(txt)
        return
    res = []; rows = []
    for s, iid, cat, bt in SAMPLE:
        cur, old = stores[s]
        x = cur.get(iid) or old.get(iid)
        v = shares(cur.get(iid), old.get(iid))
        row = dict(store=s, id=iid, name=x["name"], category=cat, brand_type=bt)
        if v:
            res.append(v)
            for X in XS:
                row[f"p{X}_overall"] = round(v[X][3], 2)
                row[f"p{X}_first_half"] = round(v[X][0], 2)
                row[f"p{X}_second_half"] = round(v[X][1], 2)
        rows.append(row)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open("window_probability_sample.csv", "w", newline="") as f:
        w = csv.DictWriter(f, keys); w.writeheader(); w.writerows(rows)
    txt = summarise(res, "curated sample")
    open("window_probability_sample.txt", "w").write(txt + "\n")
    print(txt)
    for r in rows:
        if "p45_overall" in r:
            print(f"  {r['store'][:1]} {r['name'][:40]:40} " + " ".join(
                f"{X}d {r[f'p{X}_first_half']:.2f}->{r[f'p{X}_second_half']:.2f}" for X in XS))
        else:
            print(f"  {r['store'][:1]} {r['name'][:40]:40} (under a year of history)")


if __name__ == "__main__":
    main()
