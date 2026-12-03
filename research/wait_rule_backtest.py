"""Backtest the decision the owner described: on a basket day, the item is not on sale and is needed within
WINDOW days. Should we leave it off the basket because a deep sale is predicted before then?

For each product and each weekly basket day (Wednesdays, when specials change) that is not a deep-sale day,
using only history before that day:
  base   = share of earlier basket days (not on sale) on which a deep sale started within WINDOW days
  timing = empirical hazard from earlier sale-to-sale intervals: P(next start in (age, age+WINDOW] | interval > age),
           age = days since the last sale started (the "last sale + typical interval" idea, made probabilistic)
  naive  = 1 if last start + median earlier interval falls in (d, d+WINDOW], else 0
Outcome: did a deep sale actually start in (d, d+WINDOW]?
Reports Brier scores and the precision/frequency of a "wait" decision under each rule, plus the saving
from "defer to the deadline, buy in the first sale week if one comes" (needs no prediction at all).
"""
import sys, statistics as st, datetime as dt, collections
from hp_load import load, segments, daily
from sale_cycles import pct, DEPTH, MERGE_GAP, SAMPLE

WINDOW = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 21


def product_days(cur_item, old_item):
    out = []
    for seg in segments(cur_item, old_item):
        dp = daily(seg); days = sorted(dp); prices = [dp[d] for d in days]
        ref = [pct(prices[max(0, i - 91):i + 92], 0.9) for i in range(len(days))]
        on = [prices[i] <= (1 - DEPTH) * ref[i] for i in range(len(days))]
        starts = []; last_on = None
        for i, d in enumerate(days):
            if on[i]:
                if last_on is None or (d - last_on).days > MERGE_GAP + 1:
                    starts.append(d)
                last_on = d
        out.append((days, prices, ref, on, starts))
    return out


def backtest(cur_item, old_item, acc):
    for days, prices, ref, on, starts in product_days(cur_item, old_item):
        if len(starts) < 4:
            continue
        idx = {d: i for i, d in enumerate(days)}
        past_basket = []  # (day, outcome)
        for i, d in enumerate(days):
            if d.weekday() != 2 or (days[-1] - d).days < WINDOW:
                continue
            if on[i]:
                continue
            y = any(0 < (s - d).days <= WINDOW for s in starts)
            prior = [s for s in starts if s <= d]
            ivs = [(b - a).days for a, b in zip(prior, prior[1:])]
            # outcomes known by day d only for earlier basket days whose window has closed
            known = [o for (pd, o) in past_basket if (d - pd).days >= WINDOW]
            past_basket.append((d, y))
            if len(ivs) < 3 or len(known) < 8:
                continue
            base = sum(known) / len(known)
            age = (d - prior[-1]).days
            surv = [v for v in ivs if v > age]
            timing = sum(age < v <= age + WINDOW for v in surv) / len(surv) if surv else base
            naive_start = prior[-1] + dt.timedelta(days=st.median(ivs))
            naive = 1.0 if d < naive_start <= d + dt.timedelta(days=WINDOW) else 0.0
            # money: buy now at today's price vs defer (buy in first sale week before deadline, else at deadline)
            j_end = min(len(days) - 1, i + WINDOW)
            defer_price = prices[j_end]
            for j in range(i + 1, j_end + 1):
                if on[j]:
                    defer_price = prices[j]; break
            acc["n"] += 1; acc["y"] += y
            for name, p in (("base", base), ("timing", timing), ("naive", naive)):
                acc[f"brier_{name}"] += (p - y) ** 2
                if p >= 0.5:
                    acc[f"wait_{name}"] += 1; acc[f"waitok_{name}"] += y
            acc["save_defer"] += (prices[i] - defer_price) / prices[i]


def report(acc, label):
    n = acc["n"]
    if not n:
        return f"{label}: no evaluable basket days"
    lines = [f"{label}: {n} basket days (product x Wednesday, item not on deep sale), "
             f"deep sale started within {WINDOW}d on {acc['y']/n:.0%}"]
    for name in ("base", "timing", "naive"):
        w = acc[f"wait_{name}"]
        lines.append(f"  {name:6} Brier {acc[f'brier_{name}']/n:.3f}; says wait on {w/n:.0%} of days; "
                     f"right when it says wait {acc[f'waitok_{name}']/w if w else 0:.0%}; "
                     f"catches {acc[f'waitok_{name}']/acc['y'] if acc['y'] else 0:.0%} of the sales")
    lines.append(f"  deferring to the deadline (no prediction) saves {acc['save_defer']/n:.1%} of the price on average")
    return "\n".join(lines)


def main():
    stores = {s: load(s) for s in ("coles", "woolies")}
    if "--all" in sys.argv:
        accs = {k: collections.Counter() for k in ("all", "interval<28d", "interval>=28d")}
        for s, (cur, old) in stores.items():
            for iid in set(cur) | set(old):
                x = cur.get(iid) or old.get(iid)
                if x.get("isWeighted"):
                    continue
                a = collections.Counter()
                backtest(cur.get(iid), old.get(iid), a)
                if not a["n"]:
                    continue
                accs["all"].update(a)
                # classify by overall median interval
                pdays = product_days(cur.get(iid), old.get(iid))
                ivs = [(b - c).days for *_, st_ in pdays for c, b in zip(st_, st_[1:])]
                accs["interval<28d" if st.median(ivs) < 28 else "interval>=28d"].update(a)
        txt = "\n".join(report(a, k) for k, a in accs.items())
        open(f"wait_rule_backtest_all_{WINDOW}d.txt", "w").write(txt + "\n")
    else:
        acc = collections.Counter()
        for s, iid, *_ in SAMPLE:
            cur, old = stores[s]
            backtest(cur.get(iid), old.get(iid), acc)
        txt = report(acc, "curated sample")
    print(txt)


if __name__ == "__main__":
    main()
