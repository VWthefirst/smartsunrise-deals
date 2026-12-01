#!/usr/bin/env python3
"""Update price-history-de.json and Preiswecker summary fields in deals-de.json.

Intended to run after the daily deals feed write. For each lamp (same ids as
deals-de.json) and each marketplace source, append today's cheapest 1-pack
price including shipping. If the lamp has no 1-pack from any source, fall
back to the unit price of the smallest pack (and store packSize). Sources
without a 1-pack are skipped when the lamp has a 1-pack elsewhere, so a
standing 2-pack unit price cannot become the "occasional low". Keep 365
days, recompute low365 / suggestedAlarmPrice.

Rounding: suggestedAlarmPrice = low365 * 1.05, kaufmännisch auf 0,10 €
(0,05 wird aufgerundet).
"""

from __future__ import annotations

import argparse
import json
import sys
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
RETENTION_DAYS = 365
MARKUP = Decimal("1.05")
HISTORY_SCHEMA_VERSION = 1
CENT10 = Decimal("0.1")  # exponent -1; Decimal("0.10") would quantize to 2 places
CENT = Decimal("0.01")

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEALS = "deals-de.json"
DEFAULT_HISTORY = "price-history-de.json"


def money(value: Decimal) -> float:
    quantized = value.quantize(CENT, rounding=ROUND_HALF_UP)
    return float(quantized)


def to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        d = Decimal(str(value))
    except Exception:
        return None
    if not d.is_finite() or d <= 0:
        return None
    return d


def round_to_10_cents(value: Decimal) -> Decimal:
    return value.quantize(CENT10, rounding=ROUND_HALF_UP)


def suggested_alarm_price(low365: Decimal) -> Decimal:
    return round_to_10_cents(low365 * MARKUP)


def parse_iso_date(value: str) -> date:
    return date.fromisoformat(value[:10])


def date_from_updated_at(updated_at: str | None, fallback: date) -> date:
    if not updated_at:
        return fallback
    try:
        text = updated_at.replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=BERLIN)
        return dt.astimezone(BERLIN).date()
    except Exception:
        try:
            return parse_iso_date(updated_at)
        except Exception:
            return fallback


def today_berlin() -> date:
    return datetime.now(BERLIN).date()


def iter_items(deals: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for section in ("recommended", "moreOffers"):
        for item in deals.get(section) or []:
            if isinstance(item, dict) and item.get("id"):
                items.append(item)
    return items


def variant_total_price(variant: dict[str, Any]) -> Decimal | None:
    return to_decimal(variant.get("priceEurApprox"))


def variant_unit_price(variant: dict[str, Any]) -> Decimal | None:
    unit = to_decimal(variant.get("unitPriceEur"))
    if unit is not None:
        return unit
    total = variant_total_price(variant)
    pack = int(variant.get("packSize") or 1)
    if total is None or pack < 1:
        return None
    return total / pack


def daily_offer_for_source(
    variants: list[dict[str, Any]],
    source: str,
    *,
    require_one_pack: bool = False,
) -> dict[str, Any] | None:
    """Cheapest 1-pack total (incl. shipping); else unit price of smallest pack."""
    of_source = [v for v in variants if (v.get("marketplace") or "") == source]
    if not of_source:
        return None

    ones = [v for v in of_source if int(v.get("packSize") or 0) == 1]
    if require_one_pack and not ones:
        return None

    if ones:
        priced = [(variant_total_price(v), v) for v in ones]
        priced = [(p, v) for p, v in priced if p is not None]
        if not priced:
            return None
        price, variant = min(priced, key=lambda x: x[0])
        return {"price": price, "packSize": 1, "source": source}

    with_pack = []
    for v in of_source:
        pack = int(v.get("packSize") or 0)
        unit = variant_unit_price(v)
        if pack >= 1 and unit is not None:
            with_pack.append((pack, unit, v))
    if with_pack:
        smallest = min(p for p, _, _ in with_pack)
        candidates = [(unit, v) for p, unit, v in with_pack if p == smallest]
        unit, variant = min(candidates, key=lambda x: x[0])
        return {"price": unit, "packSize": smallest, "source": source}

    priced = [(variant_total_price(v), v) for v in of_source]
    priced = [(p, v) for p, v in priced if p is not None]
    if not priced:
        return None
    price, variant = min(priced, key=lambda x: x[0])
    return {"price": price, "packSize": int(variant.get("packSize") or 1), "source": source}


def collect_today_offers(item: dict[str, Any]) -> list[dict[str, Any]]:
    variants = [v for v in (item.get("variants") or []) if isinstance(v, dict)]
    sources = []
    seen = set()
    for v in variants:
        src = v.get("marketplace")
        if src and src not in seen:
            seen.add(src)
            sources.append(src)
    has_any_one_pack = any(int(v.get("packSize") or 0) == 1 for v in variants)
    offers = []
    for source in sources:
        offer = daily_offer_for_source(
            variants, source, require_one_pack=has_any_one_pack
        )
        if offer is not None:
            offers.append(offer)
    return offers


def entry_dict(day: date, offer: dict[str, Any]) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "date": day.isoformat(),
        "source": offer["source"],
        "price": money(offer["price"]),
    }
    pack = int(offer.get("packSize") or 1)
    if pack != 1:
        entry["packSize"] = pack
    return entry


def prune_and_sort_entries(entries: list[dict[str, Any]], today: date) -> list[dict[str, Any]]:
    cutoff = today - timedelta(days=RETENTION_DAYS - 1)
    # Keep dates in [cutoff, today], i.e. the last 365 calendar days including today.
    kept: list[dict[str, Any]] = []
    for entry in entries:
        try:
            d = parse_iso_date(str(entry.get("date", "")))
        except Exception:
            continue
        if cutoff <= d <= today and to_decimal(entry.get("price")) is not None and entry.get("source"):
            kept.append(entry)
    kept.sort(key=lambda e: (e["date"], e["source"], int(e.get("packSize") or 1)))
    return kept


def compute_summary(entries: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not entries:
        return None
    best: tuple[Decimal, str, str] | None = None
    dates: set[str] = set()
    for entry in entries:
        price = to_decimal(entry.get("price"))
        day = str(entry.get("date") or "")
        source = str(entry.get("source") or "")
        if price is None or not day:
            continue
        dates.add(day)
        # Prefer the most recent date (and a stable source name) on a tie.
        candidate = (price, day, source)
        if best is None or price < best[0] or (price == best[0] and day > best[1]):
            best = (price, day, source)
    if best is None:
        return None
    low, low_date, low_source = best
    return {
        "low365": money(low),
        "low365Date": low_date,
        "low365Source": low_source,
        "suggestedAlarmPrice": money(suggested_alarm_price(low)),
        "daysOfData": len(dates),
        "historyPartial": len(dates) < RETENTION_DAYS,
    }


def empty_history(updated_at: str) -> dict[str, Any]:
    return {
        "schemaVersion": HISTORY_SCHEMA_VERSION,
        "marketplace": "de",
        "updatedAt": updated_at,
        "retentionDays": RETENTION_DAYS,
        "markup": float(MARKUP),
        "rounding": "nearest_0.10_half_up",
        "lamps": {},
    }


def apply_summary_to_item(item: dict[str, Any], summary: dict[str, Any] | None) -> None:
    fields = ("low365", "low365Date", "suggestedAlarmPrice", "daysOfData")
    for key in fields:
        item.pop(key, None)
    if not summary:
        return
    item["low365"] = summary["low365"]
    item["low365Date"] = summary["low365Date"]
    item["suggestedAlarmPrice"] = summary["suggestedAlarmPrice"]
    item["daysOfData"] = summary["daysOfData"]


def update_history(
    deals: dict[str, Any],
    history: dict[str, Any] | None,
    day: date,
    updated_at: str,
) -> dict[str, Any]:
    hist = deepcopy(history) if history else empty_history(updated_at)
    hist["schemaVersion"] = HISTORY_SCHEMA_VERSION
    hist["marketplace"] = hist.get("marketplace") or deals.get("marketplace") or "de"
    hist["updatedAt"] = updated_at
    hist["retentionDays"] = RETENTION_DAYS
    hist["markup"] = float(MARKUP)
    hist["rounding"] = "nearest_0.10_half_up"
    lamps: dict[str, Any] = hist.get("lamps") or {}
    if not isinstance(lamps, dict):
        lamps = {}

    items = iter_items(deals)
    seen_ids: list[str] = []
    for item in items:
        lamp_id = str(item["id"])
        seen_ids.append(lamp_id)
        lamp = lamps.get(lamp_id) or {}
        if not isinstance(lamp, dict):
            lamp = {}
        entries = [e for e in (lamp.get("entries") or []) if isinstance(e, dict)]
        # Today's feed is the source of truth for today: drop same-day rows, then append.
        entries = [e for e in entries if e.get("date") != day.isoformat()]
        for offer in collect_today_offers(item):
            entries.append(entry_dict(day, offer))
        entries = prune_and_sort_entries(entries, day)
        summary = compute_summary(entries) or {}
        lamp_out = {
            "id": lamp_id,
            "brand": item.get("brand") or lamp.get("brand"),
            "model": item.get("model") or lamp.get("model"),
            "low365": summary.get("low365"),
            "low365Date": summary.get("low365Date"),
            "low365Source": summary.get("low365Source"),
            "suggestedAlarmPrice": summary.get("suggestedAlarmPrice"),
            "daysOfData": summary.get("daysOfData", 0),
            "historyPartial": summary.get("historyPartial", True) if summary else True,
            "entries": entries,
        }
        lamps[lamp_id] = lamp_out
        apply_summary_to_item(item, summary or None)

    # Lamps no longer in the feed: keep history, prune, recompute; do not add today.
    for lamp_id, lamp in list(lamps.items()):
        if lamp_id in seen_ids or not isinstance(lamp, dict):
            continue
        entries = prune_and_sort_entries(
            [e for e in (lamp.get("entries") or []) if isinstance(e, dict)],
            day,
        )
        summary = compute_summary(entries) or {}
        lamp["entries"] = entries
        lamp["id"] = lamp_id
        lamp["low365"] = summary.get("low365")
        lamp["low365Date"] = summary.get("low365Date")
        lamp["low365Source"] = summary.get("low365Source")
        lamp["suggestedAlarmPrice"] = summary.get("suggestedAlarmPrice")
        lamp["daysOfData"] = summary.get("daysOfData", 0)
        lamp["historyPartial"] = summary.get("historyPartial", True) if summary else True
        if not entries:
            # Keep an empty record so a returning lamp can continue later, but drop noise.
            lamps[lamp_id] = lamp

    # Stable order: current feed order, then any retired lamps alphabetically.
    ordered: dict[str, Any] = {}
    for lamp_id in seen_ids:
        ordered[lamp_id] = lamps[lamp_id]
    for lamp_id in sorted(k for k in lamps if k not in ordered):
        ordered[lamp_id] = lamps[lamp_id]
    hist["lamps"] = ordered
    return hist


def load_json(path: Path) -> dict[str, Any]:
    with path.open(encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path} is not a JSON object")
    return data


def dump_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run(deals_path: Path, history_path: Path, day: date | None) -> dict[str, Any]:
    deals = load_json(deals_path)
    history = load_json(history_path) if history_path.exists() else None
    now = datetime.now(BERLIN)
    fallback_day = today_berlin()
    resolved_day = day or date_from_updated_at(deals.get("updatedAt"), fallback_day)
    updated_at = now.isoformat(timespec="seconds")
    new_history = update_history(deals, history, resolved_day, updated_at)
    dump_json(history_path, new_history)
    dump_json(deals_path, deals)
    return {
        "day": resolved_day.isoformat(),
        "lamps": len(new_history.get("lamps") or {}),
        "deals": str(deals_path),
        "history": str(history_path),
    }


def self_test() -> None:
    assert suggested_alarm_price(Decimal("9.90")) == Decimal("10.40")
    assert suggested_alarm_price(Decimal("19.99")) == Decimal("21.00")
    assert suggested_alarm_price(Decimal("22.90")) == Decimal("24.00")
    assert suggested_alarm_price(Decimal("10.00")) == Decimal("10.50")
    assert suggested_alarm_price(Decimal("29.99")) == Decimal("31.50")
    # 0,05 boundary: 2.00 * 1.05 = 2.10 already on a 10-cent step.
    assert suggested_alarm_price(Decimal("1.00")) == Decimal("1.10")  # 1.05 -> 1.10
    assert round_to_10_cents(Decimal("1.05")) == Decimal("1.10")
    assert round_to_10_cents(Decimal("1.04")) == Decimal("1.00")

    deals = {
        "updatedAt": "2026-12-01T11:05:00+01:00",
        "marketplace": "de",
        "recommended": [
            {
                "id": "wiz-colors-e27",
                "brand": "Philips WiZ",
                "model": "Colors A60 E27",
                "variants": [
                    {"marketplace": "amazon", "packSize": 1, "priceEurApprox": 9.9, "unitPriceEur": 9.9},
                    {"marketplace": "ebay", "packSize": 1, "priceEurApprox": 10.98, "unitPriceEur": 10.98},
                    {"marketplace": "ebay", "packSize": 3, "priceEurApprox": 18.71, "unitPriceEur": 6.24},
                ],
            },
            {
                "id": "govee-h6008-e27",
                "brand": "Govee",
                "model": "H6008 E27 2er",
                "variants": [
                    {"marketplace": "amazon", "packSize": 2, "priceEurApprox": 19.99, "unitPriceEur": 10.0},
                ],
            },
        ],
        "moreOffers": [],
    }

    day1 = date(2026, 12, 1)
    hist = update_history(deals, None, day1, "2026-12-01T12:00:00+01:00")
    wiz = hist["lamps"]["wiz-colors-e27"]
    assert [e["source"] for e in wiz["entries"]] == ["amazon", "ebay"]
    assert wiz["entries"][0]["price"] == 9.9
    assert wiz["entries"][1]["price"] == 10.98
    assert "packSize" not in wiz["entries"][0]
    # Multi-pack unit prices must not become the daily price when a 1-pack exists.
    assert all(e["price"] != 6.24 for e in wiz["entries"])
    assert wiz["low365"] == 9.9
    assert wiz["low365Date"] == "2026-12-01"
    assert wiz["low365Source"] == "amazon"
    assert wiz["suggestedAlarmPrice"] == 10.4
    assert wiz["daysOfData"] == 1
    assert wiz["historyPartial"] is True
    govee = hist["lamps"]["govee-h6008-e27"]
    assert govee["entries"][0]["price"] == 10.0
    assert govee["entries"][0]["packSize"] == 2
    assert govee["suggestedAlarmPrice"] == 10.5
    assert deals["recommended"][0]["suggestedAlarmPrice"] == 10.4
    assert deals["recommended"][0]["daysOfData"] == 1

    # If a 1-pack exists, ignore another source's multi-pack unit price.
    mixed = {
        "recommended": [
            {
                "id": "hue-mr16",
                "brand": "Philips Hue",
                "model": "MR16",
                "variants": [
                    {"marketplace": "amazon", "packSize": 1, "priceEurApprox": 54.6, "unitPriceEur": 54.6},
                    {"marketplace": "amazon", "packSize": 2, "priceEurApprox": 83.9, "unitPriceEur": 41.95},
                    {"marketplace": "ebay", "packSize": 2, "priceEurApprox": 87.89, "unitPriceEur": 43.95},
                ],
            }
        ],
        "moreOffers": [],
    }
    mixed_hist = update_history(mixed, None, day1, "2026-12-01T12:00:00+01:00")
    mr = mixed_hist["lamps"]["hue-mr16"]
    assert [e["source"] for e in mr["entries"]] == ["amazon"]
    assert mr["low365"] == 54.6
    assert mr["suggestedAlarmPrice"] == 57.3  # 54.6 * 1.05 = 57.33 -> 57.30

    # Idempotent same-day rerun (price correction).
    deals["recommended"][0]["variants"][0]["priceEurApprox"] = 9.5
    deals["recommended"][0]["variants"][0]["unitPriceEur"] = 9.5
    hist2 = update_history(deals, hist, day1, "2026-12-01T18:00:00+01:00")
    wiz2 = hist2["lamps"]["wiz-colors-e27"]
    assert len(wiz2["entries"]) == 2
    assert wiz2["low365"] == 9.5
    assert wiz2["suggestedAlarmPrice"] == 10.0  # 9.5 * 1.05 = 9.975 -> 10.00

    # Second day with a new low; retired lamp history is kept.
    deals["recommended"] = [deals["recommended"][0]]  # govee dropped from feed
    deals["recommended"][0]["variants"][0]["priceEurApprox"] = 8.0
    deals["recommended"][0]["variants"][0]["unitPriceEur"] = 8.0
    day2 = date(2026, 12, 2)
    hist3 = update_history(deals, hist2, day2, "2026-12-02T09:00:00+01:00")
    wiz3 = hist3["lamps"]["wiz-colors-e27"]
    assert wiz3["daysOfData"] == 2
    assert wiz3["low365"] == 8.0
    assert wiz3["low365Date"] == "2026-12-02"
    assert wiz3["suggestedAlarmPrice"] == 8.4
    assert "govee-h6008-e27" in hist3["lamps"]
    assert hist3["lamps"]["govee-h6008-e27"]["daysOfData"] == 1

    # Prune entries older than the 365-day window (window includes today).
    old_day = (day2 - timedelta(days=365)).isoformat()  # just outside the window
    hist3["lamps"]["wiz-colors-e27"]["entries"].append(
        {"date": old_day, "source": "amazon", "price": 1.0}
    )
    edge_day = (day2 - timedelta(days=364)).isoformat()  # still inside
    hist3["lamps"]["wiz-colors-e27"]["entries"].append(
        {"date": edge_day, "source": "amazon", "price": 7.5}
    )
    hist4 = update_history(deals, hist3, day2, "2026-12-02T09:10:00+01:00")
    dates = {e["date"] for e in hist4["lamps"]["wiz-colors-e27"]["entries"]}
    assert old_day not in dates
    assert edge_day in dates
    # low is the in-window 7.50, not the pruned 1.00, and not 8.00
    assert hist4["lamps"]["wiz-colors-e27"]["low365"] == 7.5
    assert hist4["lamps"]["wiz-colors-e27"]["suggestedAlarmPrice"] == 7.9  # 7.875 -> 7.90
    print("self-test ok")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deals", default=DEFAULT_DEALS, help="Path to deals-de.json")
    parser.add_argument("--history", default=DEFAULT_HISTORY, help="Path to price-history-de.json")
    parser.add_argument(
        "--date",
        help="YYYY-MM-DD to record (default: date of deals-de.json updatedAt in Europe/Berlin)",
    )
    parser.add_argument("--repo-root", default=str(REPO_ROOT), help="Repo root for relative paths")
    parser.add_argument("--self-test", action="store_true", help="Run built-in tests and exit")
    args = parser.parse_args(argv)
    if args.self_test:
        self_test()
        return 0
    root = Path(args.repo_root)
    deals_path = Path(args.deals)
    history_path = Path(args.history)
    if not deals_path.is_absolute():
        deals_path = root / deals_path
    if not history_path.is_absolute():
        history_path = root / history_path
    day = parse_iso_date(args.date) if args.date else None
    result = run(deals_path, history_path, day)
    print(
        f"price history updated for {result['day']}: "
        f"{result['lamps']} lamps → {result['history']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
