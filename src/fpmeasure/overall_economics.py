"""Overall cost per install and return on ad spend, per store, without links or an SDK.

On the days with ad spend that a store has completely reported, the spend for a
platform is divided by everything the store counted. That includes people who
came without an ad. For the ads alone, the cost per install is therefore higher
and the return lower, so these numbers are limits and must never be shown as
campaign results.

The average of the days before the ads is a comparison only. Not every ad is
known here (ads without an InstallTally link, other networks), so an increase
is never turned into a number of installs from ads.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from statistics import mean

DAYS_BEFORE, MIN_DAYS_BEFORE = 14, 7
# With a higher daily average, a day without any install is far less likely than a missing row.
BUSY_APP = 5
SETTLED_SALES_DAYS = 8
META = {"meta", "facebook", "instagram", "fb", "ig"}


def _shift(day, days):
    return date.fromordinal(max(1, date.fromisoformat(day).toordinal() + days)).isoformat()


def _days(first, last):
    return [date.fromordinal(n).isoformat() for n in range(date.fromisoformat(first).toordinal(), date.fromisoformat(last).toordinal() + 1)]


def _imports_totals(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='app_store_totals'").fetchone() is not None


def _unfinished_days(db, product_id, family):
    """Days whose final numbers never arrived.

    An Apple report has the two days before its processing date: the earlier one
    is final, the later one has only its first rows until the next report.
    """
    if not _imports_totals(db):
        return set()
    processed = dict(db.execute(
        "SELECT day, processing_date FROM app_store_total_days WHERE product_id=? AND family=?", (product_id, family)).fetchall())
    unread = [_shift(r[0], -2) for r in db.execute(
        "SELECT processing_date FROM app_store_commerce_instances WHERE product_id=? AND family=? AND status='failed' AND processing_date>''", (product_id, family))]
    return {day for day, at in processed.items() if at < _shift(day, 2)} | {day for day in unread if processed.get(day, "") < _shift(day, 2)}


def _purchases_covered(db, product_id):
    """First and last day of Apple's whole-app purchases with final numbers, or None without that report."""
    if not _imports_totals(db):
        return None
    oldest, newest = db.execute(
        "SELECT MIN(processing_date), MAX(processing_date) FROM app_store_commerce_instances "
        "WHERE product_id=? AND family='purchases_total' AND status='imported' AND processing_date>''", (product_id,),
    ).fetchone()
    if oldest is None:
        return None
    first = db.execute(
        "SELECT MIN(day) FROM app_store_totals WHERE product_id=? AND family='purchases_total'", (product_id,),
    ).fetchone()[0]
    return min(first or oldest, _shift(oldest, -2)), _shift(newest, -2)


def _purchases_incomplete(db, product_id, first, last):
    return any(first <= day <= last for day in _unfinished_days(db, product_id, "purchases_total"))


def app_store_revenue(db, product_id, start, end):
    """All App Store proceeds on the selected days, from new and older customers."""
    covered = _purchases_covered(db, product_id)
    if covered is None or covered[1] < start or covered[0] > end:
        return None
    first, last = max(start, covered[0]), min(end, covered[1])
    count, proceeds, without_amount = db.execute(
        "SELECT SUM(count), SUM(proceeds_usd), SUM(proceeds_usd IS NULL) FROM app_store_totals "
        "WHERE product_id=? AND family='purchases_total' AND day BETWEEN ? AND ?", (product_id, first, last),
    ).fetchone()
    return {"proceeds_usd": round(proceeds or 0, 2), "purchases": count or 0, "first_day": first, "report_through": last,
            "incomplete": bool(without_amount) or _purchases_incomplete(db, product_id, first, last)}


def final_sales_day(built_at):
    """Google posts an order within seven days, so a file it built then can still miss orders of the days after this one."""
    return None if built_at is None else (datetime.fromtimestamp(built_at, UTC).date() - timedelta(days=SETTLED_SALES_DAYS)).isoformat()


def google_play_sales(db, product_id, start, end, exchange_rate):
    """All Google Play sales on the selected days that are final, or None without any.

    Prices without tax and before Google's fee, from new and older customers. Google does not
    say when a buyer installed the app, so this is never compared with the spend on ads.
    """
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='google_play_sales_connections'").fetchone() is None:
        return None
    row = db.execute("SELECT * FROM google_play_sales_connections WHERE product_id=? AND connected=1", (product_id,)).fetchone()
    if row is None or row["built_at"] is None:
        return None
    first, last = max(start, row["first_day"]), min(end, final_sales_day(row["built_at"]))
    if first > last:
        return None
    orders = refunds = unknown = 0
    total, without_rate = Decimal(0), set()
    for sale in db.execute(
        "SELECT day,currency,orders,refunds,unknown,sales,refunded FROM google_play_sales WHERE product_id=? AND day BETWEEN ? AND ?",
        (product_id, first, last),
    ):
        orders, refunds, unknown = orders + sale["orders"], refunds + sale["refunds"], unknown + sale["unknown"]
        if not sale["orders"] and not sale["refunds"]:
            continue
        rate = 1.0
        if sale["currency"] != "USD":
            zloty = 1.0 if sale["currency"] == "PLN" else exchange_rate(db, sale["currency"], "PLN", sale["day"])
            dollar = exchange_rate(db, "USD", "PLN", sale["day"])
            rate = zloty / dollar if zloty and dollar else None
        if rate is None:
            without_rate.add(sale["currency"])
        else:
            total += (Decimal(sale["sales"]) - Decimal(sale["refunded"])) * Decimal(rate)
    return {"sales_usd": round(float(total), 2), "orders": orders, "refunds": refunds, "first_day": first, "report_through": last,
            "incomplete": bool(unknown or without_rate), "currencies_without_rate": sorted(without_rate), "unknown_orders": unknown}


def _store_days(db, product_id, stores, platform):
    """First and last day the store covers, per final day its installs and whether they are a minimum, and the days without final numbers."""
    if platform == "android":
        store = stores["google_play"]
        return (store["first_day"], store["report_through"], {
            d["day"]: (d["acquisitions"] or 0, d["incomplete"]) for d in store["days"]}, set()) if store else None
    store = stores["app_store"]
    if not store:
        return None
    reported = {d["day"]: (d["first_time_download"], d["lower_bound"]) for d in store["days"] if d["complete"]}
    unfinished = {d["day"] for d in store["days"]} | _unfinished_days(db, product_id, "downloads_total")
    return store["first_period"], store["report_through"], reported, unfinished - reported.keys()


def _counts(days, reported, unfinished):
    """Installs for the days the store describes.

    Stores leave out days without installs. For a busy app, a day without a row
    is a missing report instead, and the day is left out.
    """
    known = [reported[day][0] for day in days if day in reported] or [count for count, _ in reported.values()]
    busy = bool(known) and mean(known) > BUSY_APP
    empty = (0, any(partial for _, partial in reported.values()))
    return {day: reported.get(day, empty) for day in days if day in reported or not (busy or day in unfinished)}


def _counted_twice(rows, tokens):
    """Two sources for one network, or for one campaign link, on one day: most likely the same money."""
    def network(row):
        channel = row["channel"].casefold()
        return "meta" if channel in META else channel

    def link(row):
        return row["campaign"] if row["campaign"] in tokens else None

    for identity in (network, link):
        seen = {}
        for row in rows:
            if identity(row) is not None and seen.setdefault((row["day"], identity(row)), row["source"]) != row["source"]:
                return True
    return False


def _ios_return(db, product_id, item, days, spent, exchange_rate):
    """Purchases by people who downloaded the app on the days with ads, whenever they paid."""
    covered = _purchases_covered(db, product_id)
    if covered is None:
        return
    item["revenue_from"], through = covered
    if item["revenue_from"] > item["first_day"]:
        item["revenue_status"] = "starts_later"
        return
    if through < item["last_day"]:
        item["revenue_status"] = "not_reported_yet"
        return
    usd, without_amount = db.execute(
        "SELECT SUM(proceeds_usd), SUM(proceeds_usd IS NULL) FROM app_store_totals WHERE product_id=? AND family='purchases_total' "
        "AND item IN (SELECT value FROM json_each(?)) AND day BETWEEN ? AND ?",
        (product_id, json.dumps(days), item["first_day"], through),
    ).fetchone()
    if without_amount or _purchases_incomplete(db, product_id, item["first_day"], through):
        item["revenue_status"] = "incomplete_report"
        return
    item["revenue_usd"], item["revenue_through"] = round(usd or 0, 2), through
    rate = 1.0 if item["currency"] == "USD" else exchange_rate(db, "USD", item["currency"], item["last_day"])
    if rate is None:
        item["revenue_status"] = "exchange_rate_unknown"
        return
    item["revenue_status"] = "ok"
    item["exchange_rate"] = None if item["currency"] == "USD" else rate
    item["revenue"] = round(item["revenue_usd"] * rate, 2)
    item["roas"] = round(item["revenue"] / spent, 4)


def _platform(db, product_id, platform, spend, tokens, start, end, store_results, exchange_rate):
    item = {
        "status": "no_platform_spend", "spend": None, "currency": None, "spend_sources": [], "ad_days": None,
        "first_day": None, "last_day": None, "matched_spend": None, "installs": None, "installs_lower_bound": False,
        "cost_per_install": None, "installs_per_day": None, "installs_per_day_before": None, "days_before": None,
        "revenue_status": "no_revenue_report", "revenue_from": None, "revenue_usd": None, "revenue": None,
        "exchange_rate": None, "revenue_through": None, "roas": None,
    }
    rows = [r for r in spend if r["platform"] == platform and r["day"] >= start]
    if not rows:
        return item
    item["spend_sources"] = sorted({r["source"] for r in rows})
    if len({r["currency"] for r in rows}) > 1:
        return item | {"status": "mixed_currencies"}
    item["spend"], item["currency"] = round(sum(r["spend"] for r in rows), 2), rows[0]["currency"]
    if _counted_twice(rows, tokens):
        return item | {"status": "overlapping_spend_sources"}
    store = _store_days(db, product_id, store_results(_shift(min(r["day"] for r in rows), -DAYS_BEFORE), end), platform)
    if store is None:
        return item | {"status": "not_reported_yet"}
    covered_from, covered_to, reported, unfinished = store
    with_ads = _counts(sorted({r["day"] for r in rows if covered_from <= r["day"] <= covered_to}), reported, unfinished)
    if not with_ads:
        return item | {"status": "not_reported_yet"}
    first, last = min(with_ads), max(with_ads)
    spent = sum(r["spend"] for r in rows if r["day"] in with_ads)
    installs, partial = sum(count for count, _ in with_ads.values()), any(partial for _, partial in with_ads.values())
    item |= {"ad_days": len(with_ads), "first_day": first, "last_day": last, "matched_spend": round(spent, 2),
             "installs_lower_bound": partial}
    if installs <= 0:  # Apple's noise can make a small sum negative
        return item | ({"status": "hidden_counts"} if partial else {"status": "no_installs", "installs": 0})
    item |= {"status": "ok", "installs": installs, "cost_per_install": round(spent / installs, 4),
             "installs_per_day": round(installs / len(with_ads), 1)}
    earlier = [r["day"] for r in spend if r["platform"] in (platform, "") and r["day"] < first]
    quiet = _days(max([_shift(first, -DAYS_BEFORE), covered_from] + [_shift(day, 1) for day in earlier]), _shift(first, -1))
    before = _counts(quiet, reported, unfinished)
    if len(quiet) >= MIN_DAYS_BEFORE and len(before) == len(quiet) and not partial and not any(p for _, p in before.values()):
        item["installs_per_day_before"], item["days_before"] = round(mean(count for count, _ in before.values()), 1), len(quiet)
    if platform == "ios":
        _ios_return(db, product_id, item, sorted(with_ads), spent, exchange_rate)
    return item


def overall_economics(db, product_id, start, end, *, store_results, exchange_rate):
    """`store_results(start, end)` gives the stores' daily counts."""
    spend = [dict(r) for r in db.execute(
        "SELECT day, channel, campaign, platform, currency, source, SUM(spend) spend FROM spend WHERE product_id=? "
        "AND spend>0 AND day<=? GROUP BY day, channel, campaign, platform, currency, source", (product_id, end),
    )]
    tokens = {r[0] for r in db.execute("SELECT campaign_token FROM links WHERE product_id=?", (product_id,))}
    unassigned = {}
    for row in spend:
        if not row["platform"] and row["day"] >= start:
            unassigned[row["currency"]] = unassigned.get(row["currency"], 0.0) + row["spend"]
    return {"unassigned_spend": [{"currency": c, "spend": round(v, 2)} for c, v in sorted(unassigned.items())]} | {
        platform: _platform(db, product_id, platform, spend, tokens, start, end, store_results, exchange_rate)
        for platform in ("android", "ios")
    }
