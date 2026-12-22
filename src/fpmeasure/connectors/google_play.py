"""Parse aggregate Play Store Performance CSV exports, without network or writes.

This is the legacy acquisition export, not the current console's install-click
report. A source binding must separately prove bucket access and product ownership.
Country and traffic-source snapshots overlap and must never be added together.
"""

from __future__ import annotations

import codecs
import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

MAX_BYTES = 16 * 1024 * 1024
MAX_ROWS = 100_000
MAX_FIELD = 2048

BASE = {"Date", "Package name"}
METRICS = {
    "Store listing acquisitions",
    "Store listing visitors",
    "Store listing conversion rate",
}
TRAFFIC = {"Traffic source", "Search term", "UTM source", "UTM campaign"}
COUNTRY = {"Country", "Country/region", "Country / region"}


class ReportError(ValueError):
    """Safe error message without provider cell contents or source credentials."""


@dataclass(frozen=True)
class StorePerformanceRow:
    day: str
    country: str | None
    traffic_source: str | None
    search_term: str | None
    utm_source: str | None
    utm_campaign: str | None
    acquisitions: int | None
    visitors: int | None
    conversion_rate: Decimal | None


@dataclass(frozen=True)
class StorePerformanceReport:
    package_name: str
    month: str
    breakdown: str
    rows: tuple[StorePerformanceRow, ...]
    metric: str = "store_listing_acquisitions"
    date_basis: str = "store_listing_visit_date"


def _count(value):
    if value == "":
        return None
    if not re.fullmatch(r"[0-9]{1,19}", value) or int(value) >= 2**63:
        raise ReportError("Invalid acquisition or visitor count")
    return int(value)


def _rate(value):
    if value == "":
        return None
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value):
        raise ReportError("Invalid conversion rate")
    result = Decimal(value)
    if not 0 <= result <= 1:
        raise ReportError("Invalid conversion rate")
    return result


def _headers(headers, breakdown):
    if any(len(value) > MAX_FIELD for value in headers):
        raise ReportError("Report field exceeds length limit")
    if (
        not headers
        or len(headers) > 64
        or len(headers) != len(set(headers))
        or not all(headers)
        or not BASE | METRICS <= set(headers)
    ):
        raise ReportError("Unsupported or duplicate report columns")
    present = set(headers)
    if breakdown == "country":
        if len(present & COUNTRY) != 1 or present & TRAFFIC:
            raise ReportError("Invalid country report columns")
    elif not TRAFFIC <= present or present & COUNTRY:
        raise ReportError("Invalid traffic-source report columns")


def check_selection(package_name, month):
    if (
        not isinstance(package_name, str)
        or len(package_name) > 255
        or not re.fullmatch(
            r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+", package_name
        )
    ):
        raise ReportError("Invalid bound Android package")
    try:
        if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            raise ValueError()
        date.fromisoformat(month + "-01")
    except ValueError:
        raise ReportError("Invalid report month") from None


def parse_store_performance(
    data: bytes, *, package_name: str, month: str, breakdown: str
) -> StorePerformanceReport:
    """Validate one full monthly snapshot; return no partial result on failure.

    Blank numeric cells remain unknown, not zero. Unknown suppression markers
    fail until a real documented representation is supported. `Other` remains
    the provider's dimension bucket. Unknown columns are ignored, never exposed.
    Provider dates are listing-visit dates; no timezone or install-date conversion.
    """
    check_selection(package_name, month)
    if breakdown not in ("country", "traffic_source"):
        raise ReportError("Unsupported report breakdown")
    if not isinstance(data, bytes) or not data or len(data) > MAX_BYTES:
        raise ReportError("Invalid report size or payload type")
    try:
        encoding = (
            "utf-16"
            if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
            else "utf-8-sig"
        )
        text = data.decode(encoding)
    except UnicodeError:
        raise ReportError("Invalid report encoding") from None
    if "\x00" in text:
        raise ReportError("Invalid report encoding")

    rows = []
    seen = set()
    try:
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        headers = next(reader, [])
        _headers(headers, breakdown)
        for values in reader:
            if len(rows) >= MAX_ROWS:
                raise ReportError("Too many report rows")
            if len(values) != len(headers):
                raise ReportError("Row columns differ from report header")
            if any(len(value) > MAX_FIELD for value in values):
                raise ReportError("Report field exceeds length limit")
            row = dict(zip(headers, values, strict=True))
            if row["Package name"] != package_name:
                raise ReportError("Report does not match the bound Android package")
            day = row["Date"]
            try:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", day):
                    raise ValueError()
                date.fromisoformat(day)
                if day[:7] != month:
                    raise ValueError()
            except ValueError:
                raise ReportError("Invalid date or date outside report month") from None

            dimensions = tuple(
                row.get(name) or None
                for name in (
                    next((name for name in COUNTRY if name in row), "Country"),
                    "Traffic source",
                    "Search term",
                    "UTM source",
                    "UTM campaign",
                )
            )
            key = (day, *dimensions)
            if key in seen:
                raise ReportError("Duplicate report dimensions for the same date")
            seen.add(key)
            rows.append(
                StorePerformanceRow(
                    day,
                    *dimensions,
                    _count(row["Store listing acquisitions"]),
                    _count(row["Store listing visitors"]),
                    _rate(row["Store listing conversion rate"]),
                )
            )
    except csv.Error:
        raise ReportError("Invalid report CSV") from None
    return StorePerformanceReport(package_name, month, breakdown, tuple(rows))
