"""Parse Apple App Store Downloads, Purchases, Subscription Event and Engagement segments.

No network or writes. Rows are summed per period, campaign, territory and item
(product name or event name); other dimensions are dropped. Detailed reports are
thresholded and noised by Apple, so the sums are lower bounds, never exact.

Standard reports have no campaign and describe the whole app; `parse_totals`
sums them per day.
"""

from __future__ import annotations

import csv
import io
import re

from fpmeasure.connectors.app_store import (
    DOWNLOAD_TYPES, MAX_BYTES, MAX_FIELD, MAX_ROWS, ReportError, _date, _period,
)

FAMILIES = {
    "purchases": dict(
        date="Date", item="Content Name", count="Purchases",
        money=("Proceeds in USD", "Sales in USD"), users="Paying Users",
        required={"Date", "App Apple Identifier", "Content Name", "Campaign", "Territory",
                  "Purchases", "Proceeds in USD", "Sales in USD", "Paying Users"},
    ),
    "downloads": dict(
        date="Date", item="Download Type", items=DOWNLOAD_TYPES, count="Counts", money=(), users=None,
        required={"Date", "App Apple Identifier", "Download Type", "Campaign", "Territory", "Counts"},
    ),
    "subscription_events": dict(
        date="Event Date", item="Event Name", count="Counts", money=(), users=None,
        required={"Event Date", "App Apple Identifier", "Event Name", "Campaign", "Territory", "Counts"},
    ),
    # Impressions, page views and taps in the App Store. Never a download.
    "engagement": dict(
        date="Date", item="Event", count="Counts", money=(), users=None,
        required={"Date", "App Apple Identifier", "Event", "Campaign", "Territory", "Counts"},
    ),
}

# Apple fills App Download Date only when the download was in the previous 30 days.
TOTALS = {
    "downloads_total": dict(
        item="Download Type", count="Counts", money=None,
        required={"Date", "App Apple Identifier", "Download Type", "Source Type", "Counts"},
    ),
    "purchases_total": dict(
        item="App Download Date", count="Purchases", money="Proceeds in USD",
        required={"Date", "App Apple Identifier", "App Download Date", "Source Type", "Purchases", "Proceeds in USD"},
    ),
}


def _integer(value):
    if value == "":
        return None
    if not re.fullmatch(r"-?[0-9]{1,18}", value):
        raise ReportError("Invalid reported count")
    return int(value)


def _money(value):
    if value == "":
        return None
    if not re.fullmatch(r"-?[0-9]{1,15}(\.[0-9]{1,6})?", value):
        raise ReportError("Invalid reported amount")
    return float(value)


def _rows(data, spec):
    if not isinstance(data, bytes) or not data or len(data) > MAX_BYTES:
        raise ReportError("Invalid report segment size or payload type")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise ReportError("Invalid report encoding") from None
    if "\x00" in text:
        raise ReportError("Invalid report encoding")
    candidates = []
    for delimiter in ("\t", ","):
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        try:
            headers = next(reader, [])
        except csv.Error:
            continue
        if len(headers) <= 96 and len(headers) == len(set(headers)) and spec["required"] <= set(headers):
            candidates.append((reader, headers))
    if len(candidates) != 1:
        raise ReportError("Unsupported or ambiguous report columns")
    return candidates[0]


def _records(segments, spec, app_id):
    """Yield every row of one report instance as a dict, checked against the bound app."""
    if not isinstance(app_id, str) or not re.fullmatch(r"[1-9][0-9]{4,19}", app_id):
        raise ReportError("Invalid bound App Store identifier")
    if isinstance(segments, bytes):
        segments = [segments]
    seen = 0
    for data in segments:
        reader, headers = _rows(data, spec)
        try:
            for values in reader:
                seen += 1
                if seen > MAX_ROWS:
                    raise ReportError("Too many report rows")
                if len(values) != len(headers) or any(len(v) > MAX_FIELD for v in values):
                    raise ReportError("Row columns differ from report header")
                row = dict(zip(headers, values, strict=True))
                if row["App Apple Identifier"] != app_id:
                    raise ReportError("Report does not match the bound App Store app")
                yield row
        except csv.Error:
            raise ReportError("Invalid report CSV") from None


def _item(value, items):
    item = items.get(value.casefold())
    if item is None:
        raise ReportError("Unsupported report item")
    return item


def _add(total, found):
    for name, value in found.items():
        if value is not None:
            total[name] = (total[name] or 0) + value


def parse_totals(segments, *, family, app_id, processing_date):
    """Sum one daily Standard report per day, item and source type."""
    spec = TOTALS.get(family)
    if spec is None:
        raise ReportError("Unsupported report family or granularity")
    processing, sums = _date(processing_date), {}
    for data in [segments] if isinstance(segments, bytes) else segments:
        if "Campaign" in _rows(data, spec)[1]:
            raise ReportError("Whole-app totals need a Standard report")
    for row in _records(segments, spec, app_id):
        day, _ = _period(row["Date"], "DAILY", processing)
        item = row[spec["item"]]
        if family == "downloads_total":
            item = _item(item, DOWNLOAD_TYPES)
        elif item:
            item = _date(item).isoformat()
            if item > day:
                item = ""  # an impossible order of days: the download day is unknown
        total = sums.setdefault((day, item, row["Source Type"]), {"count": None, "proceeds_usd": None})
        _add(total, {"count": _integer(row[spec["count"]]),
                     "proceeds_usd": _money(row[spec["money"]]) if spec["money"] else None})
    return [
        {"day": day, "item": item, "source_type": source, "count": total["count"],
         "proceeds_usd": None if total["proceeds_usd"] is None else round(total["proceeds_usd"], 4)}
        for (day, item, source), total in sorted(sums.items())
    ]


def parse_commerce(segments, *, family, app_id, granularity, processing_date):
    """Return summed rows for one report instance, or fail without partial output."""
    spec = FAMILIES.get(family)
    if spec is None or granularity not in ("DAILY", "WEEKLY", "MONTHLY"):
        raise ReportError("Unsupported report family or granularity")
    processing, sums = _date(processing_date), {}
    for row in _records(segments, spec, app_id):
        start, end = _period(row[spec["date"]], granularity, processing)
        item = row[spec["item"]]
        if "items" in spec:
            item = _item(item, spec["items"])
        key = (start, row["Campaign"], row["Territory"], item)
        total = sums.setdefault(key, {"period_end": end, "count": None, "proceeds_usd": None,
                                      "sales_usd": None, "paying_users": None})
        found = {"count": _integer(row[spec["count"]])}
        for name, column in zip(("proceeds_usd", "sales_usd"), spec["money"]):
            found[name] = _money(row[column])
        if spec["users"]:
            found["paying_users"] = _integer(row[spec["users"]])
        _add(total, found)
    return [
        {"period_start": start, "period_end": total["period_end"], "campaign": campaign, "territory": territory,
         "item": item, "count": total["count"],
         "proceeds_usd": None if total["proceeds_usd"] is None else round(total["proceeds_usd"], 4),
         "sales_usd": None if total["sales_usd"] is None else round(total["sales_usd"], 4),
         "paying_users": total["paying_users"]}
        for (start, campaign, territory, item), total in sorted(sums.items())
    ]
