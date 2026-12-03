"""Measure deep-sale cycles for stock-up products from hotprices.org history.

Usage: python3 sale_cycles.py            -> curated sample, writes sale_cycles_sample.csv
       python3 sale_cycles.py --all      -> every product with >=365 observed days, writes sale_cycles_all_summary.txt

Definitions (see README.md):
  reference ("usual") price on day t = 90th percentile of daily prices in [t-91, t+91] (observed days only)
  deep-sale day = price <= (1-DEPTH) * reference, DEPTH = 0.30
  sale episode = run of deep-sale days (runs separated by <= 3 days are merged)
  interval = days between consecutive episode starts inside one observed segment
  naive prediction for episode k = start(k-1) + median(all earlier intervals), needs >= 2 earlier intervals
"""
import csv, sys, statistics as st, datetime as dt, collections
from hp_load import load, segments, daily, TODAY

DEPTH = 0.30
MERGE_GAP = 3
HIT_DAYS = 7
WINDOW = 21          # "need it within three weeks"

SAMPLE = [
    # store, id, category, brand_type
    ("coles", 6875280, "cordial", "brand"),
    ("woolies", 362446, "cordial", "brand"),
    ("coles", 9693915, "coffee", "brand"),
    ("coles", 2125460, "coffee", "brand"),
    ("woolies", 800325, "coffee", "brand"),
    ("woolies", 341166, "coffee", "brand"),
    ("woolies", 94147, "coffee", "brand"),
    ("woolies", 17950, "coffee", "home"),
    ("coles", 304752, "tea", "brand"),
    ("woolies", 72618, "tea", "brand"),
    ("woolies", 587911, "tea", "brand"),
    ("woolies", 617101, "tea", "home"),
    ("woolies", 237418, "olive oil", "brand"),
    ("coles", 5607376, "olive oil", "home"),
    ("woolies", 903638, "olive oil", "home"),
    ("coles", 206196, "pasta", "brand"),
    ("woolies", 43974, "pasta", "brand"),
    ("coles", 3328972, "pasta", "home"),
    ("woolies", 44571, "pasta", "home"),
    ("coles", 3774606, "laundry", "brand"),
    ("coles", 7035604, "laundry", "brand"),
    ("coles", 5004891, "laundry", "brand"),
    ("woolies", 682037, "laundry", "brand"),
    ("woolies", 386082, "laundry", "brand"),
    ("woolies", 618643, "dishwasher", "brand"),
    ("coles", 3967188, "dishwasher", "home"),
    ("coles", 3055202, "toilet paper", "brand"),
    ("woolies", 851925, "toilet paper", "brand"),
    ("coles", 8494505, "cereal", "brand"),
    ("coles", 4951398, "cereal", "brand"),
    ("woolies", 793114, "cereal", "brand"),
    ("woolies", 224366, "cereal", "brand"),
    ("woolies", 37562, "cereal", "brand"),
    ("coles", 2351709, "chocolate", "brand"),
    ("woolies", 814479, "chocolate", "brand"),
    ("coles", 7152550, "chocolate", "brand"),
    ("coles", 329607, "biscuits", "brand"),
    ("coles", 2349503, "canned tomatoes", "brand"),
    ("woolies", 795297, "canned tomatoes", "brand"),
    ("coles", 4558967, "canned tomatoes", "brand"),
    ("woolies", 517500, "canned tomatoes", "brand"),
    ("coles", 5548754, "canned tomatoes", "home"),
    ("coles", 9636070, "nappies", "brand"),
    ("woolies", 724633, "nappies", "brand"),
    ("woolies", 740039, "nappies", "brand"),
    ("coles", 6894579, "wipes", "brand"),
    ("woolies", 640827, "wipes", "brand"),
    ("coles", 5558736, "tuna", "brand"),
    ("woolies", 340411, "tuna", "brand"),
    ("coles", 5398753, "spreads", "brand"),
    ("coles", 3980175, "toiletries", "brand"),
    ("coles", 3401074, "toiletries", "brand"),
    ("coles", 5048219, "paper towel", "brand"),
    ("woolies", 30756, "kitchen wrap", "brand"),
]


def pct(vals, q):
    vals = sorted(vals)
    k = (len(vals) - 1) * q
    f = int(k); c = min(f + 1, len(vals) - 1)
    return vals[f] + (vals[c] - vals[f]) * (k - f)


def analyse(cur_item, old_item):
    segs = segments(cur_item, old_item)
    observed_days = 0
    episodes = []      # (start, end_inclusive, min_ratio, seg_index)
    sale_days = 0
    nonsale_days_eval = 0
    nonsale_days_with_sale_soon = 0
    all_days = {}
    for si, seg in enumerate(segs):
        dp = daily(seg)
        days = sorted(dp)
        observed_days += len(days)
        prices = [dp[d] for d in days]
        ref = []
        # rolling 90th percentile, +-91 days
        for i, d in enumerate(days):
            lo, hi = max(0, i - 91), min(len(days), i + 92)
            ref.append(pct(prices[lo:hi], 0.9))
        on = [prices[i] <= (1 - DEPTH) * ref[i] for i in range(len(days))]
        sale_days += sum(on)
        # episodes
        run = None
        seg_eps = []
        for i, d in enumerate(days):
            if on[i]:
                r = prices[i] / ref[i]
                if run and (d - run[1]).days <= MERGE_GAP + 1:
                    run[1] = d; run[2] = min(run[2], r)
                else:
                    if run: seg_eps.append(tuple(run) + (si,))
                    run = [d, d, r]
        if run: seg_eps.append(tuple(run) + (si,))
        episodes += seg_eps
        # base rate: on non-sale days, does a sale start within WINDOW days (inside segment)?
        starts = [e[0] for e in seg_eps]
        for i, d in enumerate(days):
            if on[i] or (days[-1] - d).days < WINDOW:
                continue
            nonsale_days_eval += 1
            if any(0 < (s - d).days <= WINDOW for s in starts):
                nonsale_days_with_sale_soon += 1
        for i, d in enumerate(days):
            all_days[d] = (prices[i], ref[i], on[i])

    res = dict(observed_days=observed_days, segments=len(segs), n_sales=len(episodes),
               sale_day_share=round(sale_days / observed_days, 3) if observed_days else None)
    years = observed_days / 365.25
    res["sales_per_year"] = round(len(episodes) / years, 1) if years else None
    durs = [(e[1] - e[0]).days + 1 for e in episodes]
    res["median_sale_days"] = st.median(durs) if durs else None
    res["median_depth_pct"] = round(100 * (1 - st.median([e[2] for e in episodes])), 0) if episodes else None
    ivs = []
    for a, b in zip(episodes, episodes[1:]):
        if a[3] == b[3]:
            ivs.append((b[0] - a[0]).days)
    res["n_intervals"] = len(ivs)
    if ivs:
        res["median_interval"] = st.median(ivs)
        res["iqr_interval"] = f"{pct(ivs, .25):.0f}-{pct(ivs, .75):.0f}"
        res["min_max_interval"] = f"{min(ivs)}-{max(ivs)}"
        res["cv_interval"] = round(st.pstdev(ivs) / st.mean(ivs), 2) if len(ivs) > 1 else None
    # naive prediction backtest
    errs = []
    for k in range(len(episodes)):
        prior = [(episodes[j + 1][0] - episodes[j][0]).days for j in range(k - 1)
                 if episodes[j][3] == episodes[j + 1][3]]
        if len(prior) < 2 or episodes[k - 1][3] != episodes[k][3]:
            continue
        pred = episodes[k - 1][0] + dt.timedelta(days=st.median(prior))
        errs.append((episodes[k][0] - pred).days)
    res["n_predictions"] = len(errs)
    if errs:
        res["pred_hit7_all"] = round(sum(abs(e) <= HIT_DAYS for e in errs) / len(errs), 2)
        res["pred_hit_same_week"] = round(sum(abs(e) <= 3 for e in errs) / len(errs), 2)
        # chance of hitting the right specials week by guessing a random week
        res["chance_same_week"] = round(min(1.0, res["sales_per_year"] / 52.18), 2)
        res["pred_mae_days_all"] = round(st.mean(abs(e) for e in errs), 1)
        last = errs[-4:]
        res["last_errors_days"] = " ".join(f"{e:+d}" for e in last)
        res["pred_hit7_last4"] = round(sum(abs(e) <= HIT_DAYS for e in last) / len(last), 2)
    res["p_sale_within_21d_if_not_on_sale"] = (round(nonsale_days_with_sale_soon / nonsale_days_eval, 2)
                                                 if nonsale_days_eval else None)
    res["start_weekdays"] = "".join(sorted(set("MTWRFSU"[e[0].weekday()] for e in episodes)))
    res["last_sale_start"] = episodes[-1][0].isoformat() if episodes else None
    return res


def classify(r):
    if r["n_sales"] == 0 or (r["sales_per_year"] or 0) < 1:
        return "rarely/never deep-discounted"
    if r.get("n_predictions", 0) < 3:
        return "too little history"
    h = r.get("pred_hit7_all", 0)
    if h >= 0.6:
        return "predictable (>=60% within 7d)"
    if h >= 0.35:
        return "loosely periodic"
    return "irregular"


def main():
    stores = {s: load(s) for s in ("coles", "woolies")}
    if "--all" in sys.argv:
        out = collections.Counter(); per_store = collections.defaultdict(collections.Counter)
        hits = []; wk = []; n = 0; spy = []; p21 = []
        for s, (cur, old) in stores.items():
            for iid in set(cur) | set(old):
                x = cur.get(iid) or old.get(iid)
                if x.get("isWeighted"):
                    continue
                segs = segments(cur.get(iid), old.get(iid))
                if sum((g[1] - g[0]).days for g in segs) < 365:
                    continue
                r = analyse(cur.get(iid), old.get(iid))
                c = classify(r); out[c] += 1; per_store[s][c] += 1; n += 1
                spy.append(r["sales_per_year"])
                if r.get("p_sale_within_21d_if_not_on_sale") is not None and r["n_sales"] >= 3:
                    p21.append(r["p_sale_within_21d_if_not_on_sale"])
                if r.get("n_predictions", 0) >= 3:
                    hits.append(r["pred_hit7_all"]); wk.append((r["pred_hit_same_week"], r["chance_same_week"], r["median_interval"]))
        lines = [f"products analysed (>=365 observed days, not weighted): {n}"]
        for c, k in out.most_common():
            lines.append(f"  {c}: {k} ({100*k/n:.0f}%)")
        for s, cnt in per_store.items():
            t = sum(cnt.values())
            lines.append(f"  {s}: " + ", ".join(f"{c} {100*k/t:.0f}%" for c, k in cnt.most_common()))
        lines.append(f"deep sales per year: median {st.median(spy)}, share with >=4/yr {sum(v>=4 for v in spy)/n:.0%}")
        lines.append(f"naive-rule hit rate within 7d (products with >=3 predictions, n={len(hits)}): "
                     f"median {st.median(hits):.2f}, p25 {pct(hits,.25):.2f}, p75 {pct(hits,.75):.2f}")
        lo = [w for w in wk if w[2] >= 28]
        lines.append(f"products with >=3 predictions and median interval >= 28d: {len(lo)}; same-week hit median "
                     f"{st.median([w[0] for w in lo]):.2f} vs chance {st.median([w[1] for w in lo]):.2f}; "
                     f"share with same-week hit >= 0.5: {sum(w[0]>=0.5 for w in lo)/len(lo):.0%}")
        hi = [w for w in wk if w[2] < 28]
        lines.append(f"products with median interval < 28d: {len(hi)}; same-week hit median {st.median([w[0] for w in hi]):.2f} vs chance {st.median([w[1] for w in hi]):.2f}")
        lines.append(f"P(deep sale starts within 21d | not on sale now), products with >=3 sales (n={len(p21)}): "
                     f"median {st.median(p21):.2f}, p25 {pct(p21,.25):.2f}, p75 {pct(p21,.75):.2f}")
        txt = "\n".join(lines); print(txt)
        open("sale_cycles_all_summary.txt", "w").write(txt + "\n")
        return
    rows = []
    for s, iid, cat, bt in SAMPLE:
        cur, old = stores[s]
        x = cur.get(iid) or old.get(iid)
        r = analyse(cur.get(iid), old.get(iid))
        row = dict(store=s, id=iid, name=x["name"], size=f"{x['quantity']:g}{x['unit']}", category=cat,
                   brand_type=bt, current_price=x["price"], **r)
        row["verdict"] = classify(r)
        rows.append(row)
    keys = list(dict.fromkeys(k for r in rows for k in r))
    with open("sale_cycles_sample.csv", "w", newline="") as f:
        w = csv.DictWriter(f, keys); w.writeheader(); w.writerows(rows)
    for r in rows:
        print(f"{r['store'][:1]} {r['name'][:38]:38} {r['observed_days']:5} sales/yr={r['sales_per_year']!s:4} "
              f"dur={r['median_sale_days']!s:4} depth={r['median_depth_pct']!s:4} int={r.get('median_interval','-')!s:5} "
              f"iqr={r.get('iqr_interval','-'):8} cv={r.get('cv_interval','-')!s:5} hit7={r.get('pred_hit7_all','-')!s:4} "
              f"wk={r.get('pred_hit_same_week','-')!s:4}/{r.get('chance_same_week','-')!s:4} share={r['sale_day_share']} last={r.get('last_errors_days','-'):18} p21={r['p_sale_within_21d_if_not_on_sale']} | {r['verdict']}")
    print(collections.Counter(r["verdict"] for r in rows))


if __name__ == "__main__":
    main()
