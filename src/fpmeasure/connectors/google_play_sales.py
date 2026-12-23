"""Daily sales of one app from a Play estimated sales report, without network or writes.

The report covers every app of the developer account and has one line per order,
with order numbers and the buyer's country and sometimes city and postcode. Only
sums per day and currency for the selected app leave this module.

Amounts are prices without tax, before Google's fee, in the buyer's currency. The
report does not say when a buyer installed the app.
"""

from __future__ import annotations

import codecs
import csv
import io
import re
import zipfile
import zlib
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from fpmeasure.connectors.google_play import MAX_FIELD, ReportError, check_selection

MAX_ARCHIVE = 64 * 1024 * 1024
MAX_UNPACKED = 256 * 1024 * 1024
MAX_ROWS = 1_000_000

APP_COLUMNS = {"Package ID", "Product ID"}
REQUIRED = {"Order Charged Date", "Financial Status", "Currency of Sale", "Item Price"}
REFUNDS = {"refund", "refunded", "partial refund", "partially refunded"}
AMOUNT = re.compile(r"-?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,15})(?:\.[0-9]{1,6})?")


@dataclass(frozen=True)
class SalesRow:
    day: str
    currency: str
    orders: int
    refunds: int
    unknown: int  # orders with a status we do not know; their amounts are in no sum
    sales: Decimal
    refunded: Decimal


@dataclass(frozen=True)
class SalesReport:
    package_name: str
    month: str
    rows: tuple[SalesRow, ...]


class _Limited(io.RawIOBase):
    """Stops an archive that unpacks to more than it may."""

    def __init__(self, stream):
        self.stream, self.left = stream, MAX_UNPACKED

    def readable(self):
        return True

    def readinto(self, buffer):
        data = self.stream.read(len(buffer))
        self.left -= len(data)
        if self.left < 0:
            raise ReportError("Report is too large")
        buffer[:len(data)] = data
        return len(data)


def _columns(headers):
    present = set(headers)
    app = present & APP_COLUMNS
    if len(present) != len(headers) or len(headers) > 128 or not REQUIRED <= present or len(app) != 1:
        raise ReportError("Unsupported or duplicate report columns")
    fields = REQUIRED | (present & {"Charged Amount", "Taxes Collected"})
    return {name: headers.index(name) for name in fields} | {"app": headers.index(app.pop())}


def _money(value):
    if not AMOUNT.fullmatch(value):
        raise ReportError("Invalid amount or currency")
    return Decimal(value.replace(",", ""))


def _day(value, month):
    try:
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError()
        date.fromisoformat(value)
    except ValueError:
        raise ReportError("Invalid order date") from None
    if value[:7] > month:
        raise ReportError("Order date is after the report month")
    return value


def _rows(text, package_name, month):
    reader = csv.reader(text, strict=True)
    headers = next(reader, [])
    at = _columns(headers)
    sums = {}
    for count, values in enumerate(reader, 1):
        if count > MAX_ROWS:
            raise ReportError("Too many report rows")
        if not values:
            continue
        if len(values) != len(headers) or any(len(value) > MAX_FIELD for value in values):
            raise ReportError("Row columns differ from report header")
        if values[at["app"]] != package_name:
            continue
        day, currency, amount = _day(values[at["Order Charged Date"]], month), values[at["Currency of Sale"]], values[at["Item Price"]]
        if not re.fullmatch(r"[A-Z]{3}", currency):
            raise ReportError("Invalid amount or currency")
        total = sums.setdefault((day, currency), [0, 0, 0, Decimal(0), Decimal(0)])
        status = " ".join(values[at["Financial Status"]].replace("_", " ").split()).lower()
        if status != "charged" and status not in REFUNDS:
            total[2] += 1
            continue
        amount = _money(amount)
        if status.startswith("partial"):
            # Play repeats the original item price even when only part was refunded.
            if "Charged Amount" not in at:
                raise ReportError("Missing partial refund amount")
            gross = _money(values[at["Charged Amount"]])
            tax = _money(values[at["Taxes Collected"]] or "0") if "Taxes Collected" in at else Decimal(0)
            if abs(tax) > abs(gross) or gross * tax < 0:
                raise ReportError("Invalid partial refund tax")
            amount = gross - tax
        if status == "charged" and amount < 0:
            raise ReportError("Invalid amount or currency")
        refund = status != "charged"
        total[refund] += 1
        total[3 + refund] += abs(amount)  # Google does not document the sign of a refund
    return tuple(SalesRow(*key, *sums[key]) for key in sorted(sums))


def parse_sales(data: bytes, *, package_name: str, month: str) -> SalesReport:
    """Read one monthly archive; return no partial result on failure."""
    check_selection(package_name, month)
    if not isinstance(data, bytes) or not data or len(data) > MAX_ARCHIVE:
        raise ReportError("Invalid report size or payload type")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            files = archive.infolist()
            if len(files) != 1 or not files[0].filename.endswith(".csv") or files[0].flag_bits & 1:
                raise ReportError("Archive is not one sales report")
            with archive.open(files[0]) as start:
                wide = start.read(2) in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
            with archive.open(files[0]) as stream:
                text = io.TextIOWrapper(io.BufferedReader(_Limited(stream)), encoding="utf-16" if wide else "utf-8-sig", newline="")
                rows = _rows(text, package_name, month)
    except (zipfile.BadZipFile, zlib.error, csv.Error, UnicodeError, EOFError, OSError, NotImplementedError, RuntimeError):
        raise ReportError("Invalid report archive") from None
    return SalesReport(package_name, month, rows)
