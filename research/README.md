# Sale-cycle research (2026-12-03)

The question: can the optimiser leave an item out of a basket because a deep discount is likely before the household runs out?

## Data

- hotprices.org dumps: `latest-canonical.{coles,woolies}.compressed.json.gz`, fetched 2026-12-03.
- The Wayback Machine copy of the same files from 2025-04-06 (`web.archive.org/web/20250406024153id_/https://hotprices.org/data/...`).
- `hp_load.py` merges the two. It expects the dumps in `/tmp/hp/` (`HP_DIR` overrides this) as `coles.json.gz`, `woolies.json.gz`, `wb-coles-20250406.json.gz` and `wb-woolies-20250406.json.gz`.

### Limits of the data

- **There is one price per chain per day and no specials flag.** A sale is inferred from price drops. The data has no multibuy offers ("2 for $X"), no Everyday Rewards or Flybuys boosts and no store-level prices.
- **hotprices throws away a product's whole history when the product misses a single daily scrape.** See `merge_price_history` in `Javex/hotprices-au`. In the current dump, about 13k of 21k Coles products have history only from Oct/Nov 2026. The Wayback snapshot restores Sep 2023 to Apr 2025. The time between that snapshot and the restart of a product's history is treated as missing.
- **Some days were never scraped.** The scraper was largely down in Jan 2025 (8 change-days that month) and partly down in Feb 2026. A sale that started and ended inside an outage is invisible.
- **The data was checked against the live Woolworths API.** `validate_woolworths_api.py` compared 27 Woolworths sample items with `/apis/ui/products`. Today's hotprices price matched the API price on all 27. The detector's "deep sale today" verdict matched the API's IsOnSpecial plus WasPrice (≥30% off) on 27/27.

## Definitions

- **Usual price on day t:** the 90th percentile of daily prices in the window t±91 days.
- **Deep-sale day:** a day when the price is at least 30% below the usual price.
- **Sale:** a run of deep-sale days. Runs separated by 3 days or fewer count as one sale.

## Scripts and outputs

| Script | What it measures | Output |
|---|---|---|
| `sale_cycles.py` | Per product: sales per year, sale length, depth, interval between sales, and a backtest of "next sale = last start + median interval" | `sale_cycles_sample.csv` (54 curated products); `--all` writes `sale_cycles_all_summary.txt` |
| `window_probability.py` | **the owner's framing.** P(a deep sale starts within X days), X = 14/21/30/45, measured on the non-sale days in each product's history. The share from the first half of the history is used as the forecast for the second half. | `window_probability_sample.csv` and `.txt`; `--all` writes `window_probability_all.txt` |
| `wait_rule_backtest.py` | Weekly basket-day backtest of the wait decision. Compares a past-share forecast, an interval-hazard forecast, the naive date rule, and "defer to deadline". | `wait_rule_backtest_all_{14,21}d.txt` |
| `validate_woolworths_api.py` | Cross-checks hotprices and the detector against the live Woolworths API | `validate_woolworths_api.out` |
| `find2.py` | Helper that searches the merged dumps by regex | — |
