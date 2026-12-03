"""Cross-check hotprices' current price and our sale detector against Woolworths' live product API (IsOnSpecial/WasPrice)."""
import json, subprocess, sys
from hp_load import load, segments, daily, TODAY
from sale_cycles import SAMPLE, pct, DEPTH
ids = [str(i) for s, i, *_ in SAMPLE if s == "woolies"]
subprocess.run("curl -s -A Mozilla/5.0 -c /tmp/hp/wcj https://www.woolworths.com.au/ -o /dev/null", shell=True)
api = json.loads(subprocess.check_output(
    f"curl -s -A Mozilla/5.0 -b /tmp/hp/wcj https://www.woolworths.com.au/apis/ui/products/{','.join(ids)}", shell=True))
cur, old = load("woolies")
agree = 0
for p in api:
    iid = p["Stockcode"]; seg = segments(cur.get(iid), old.get(iid))[-1]
    dp = daily(seg); days = sorted(dp)[-92:]
    ref = pct([dp[d] for d in days], 0.9)
    detected = dp[days[-1]] <= (1 - DEPTH) * ref
    off = 1 - p["Price"] / p["WasPrice"] if p["WasPrice"] else 0
    api_deep = p["IsOnSpecial"] and off >= DEPTH - 1e-9
    agree += detected == api_deep
    print(f"{iid:>7} {p['Name'][:40]:40} api {p['Price']:>6} was {p['WasPrice']:>6} special={p['IsOnSpecial']!s:5} "
          f"off={off:.0%} | hotprices {cur[iid]['price']:>6} ref {ref:>6} detected_deep={detected}")
print(f"detector agrees with API (deep special >=30%) on {agree}/{len(api)}")
