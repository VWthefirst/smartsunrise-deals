# SmartSunrise Deals Feed (DE)

Public JSON for the SmartSunrise Android app **Deals** tab.

- File: [`deals-de.json`](./deals-de.json)
- Raw URL: `https://raw.githubusercontent.com/VWthefirst/smartsunrise-deals/main/deals-de.json`
- Amazon Partner tag: `freiwerk0b-21` (amazon.de only for now)
- `schemaVersion`: **2** — product tiles with `imageUrl`, `brand`, `model`, `ratingApprox`, and `variants` (1 Stück + Bundle buttons). Unknown optional fields are ignored by older app builds.
- Price history: [`price-history-de.json`](./price-history-de.json) — daily 1-pack prices (incl. shipping) per lamp id and source, last 365 days. Precomputed per lamp: `low365`, `low365Date`, `suggestedAlarmPrice` (= low365 × 1.05, rounded to the nearest 0.10 €, 0.05 up), `daysOfData`. The same summary fields are copied onto each item in `deals-de.json` for the Preiswecker. If a lamp has no 1-pack at all, the unit price of the smallest pack is stored (with `packSize`).
- Update script: `python3 scripts/update_price_history.py` — run after writing `deals-de.json`. Idempotent for the same day. `python3 scripts/update_price_history.py --self-test` runs built-in checks.

Sections:
- `recommended`: only brands the app can control today (**Philips WiZ**, **Philips Hue**)
- `moreOffers`: other established bulbs (not yet controllable in-app)

Updated by the daily routine (~09:00 Europe/Berlin). After each feed write, run `scripts/update_price_history.py`, then commit both JSON files. Prices are snapshots, not live.

## Banners

- [`banners-de.json`](./banners-de.json) — remote in-app banners (update/donate/generic). Empty `banners` = nothing shown. `defaultRemindIntervalMinutes` / per-banner interval control re-show cadence.
- Raw: `https://raw.githubusercontent.com/VWthefirst/smartsunrise-deals/main/banners-de.json`
