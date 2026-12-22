"""Parse complete Apple App Store Downloads instances, without network or writes.

The caller must authenticate app/report/instance identity and finish pagination
before supplying the segment manifest. Parsing cannot prove Apple access, source
authenticity or the absence of withheld data. Bytes must already be decompressed.
"""

from __future__ import annotations

import calendar
import csv
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta

MAX_BYTES = 16 * 1024 * 1024
MAX_INSTANCE_BYTES = 64 * 1024 * 1024
MAX_ROWS = 100_000
MAX_SEGMENTS = 128
MAX_FIELD = 2048

STANDARD = {
    "Date",
    "App Name",
    "App Apple Identifier",
    "Download Type",
    "App Version",
    "Device",
    "Platform Version",
    "Source Type",
    "Page Type",
    "Pre-Order",
    "Territory",
    "Counts",
}
DETAILED = {"Source Info", "Campaign", "Page Title"}
DOWNLOAD_TYPES = {
    "first-time download": "first_time_download",
    "redownload": "redownload",
    "manual update": "manual_update",
    "auto-update": "auto_update",
    "restore": "restore",
}


class ReportError(ValueError):
    """Safe message that never echoes report cells or download URLs."""


@dataclass(frozen=True)
class DownloadRow:
    period_start: str
    period_end: str
    download_type: str
    app_version: str | None
    device: str | None
    platform_version: str | None
    source_type: str | None
    page_type: str | None
    pre_order: str | None
    territory: str | None
    source_info: str | None
    campaign: str | None
    page_title: str | None
    count: int | None


@dataclass(frozen=True)
class DownloadInstance:
    app_id: str
    instance_id: str
    processing_date: str
    variant: str
    granularity: str
    segment_ids: tuple[str, ...]
    content_sha256: str
    reported_periods: tuple[str, ...]
    privacy: str
    rows: tuple[DownloadRow, ...] = field(repr=False)
    metric: str = "app_store_download_events"
    date_basis: str = "event_period_start"
    completeness: str = "not_asserted"


def _date(value):
    try:
        if not isinstance(value, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value
        ):
            raise ValueError()
        return date.fromisoformat(value)
    except ValueError:
        raise ReportError("Invalid report date") from None


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", value
    ):
        raise ReportError("Invalid report resource identifier")


def _header(headers, variant):
    if (
        not headers
        or len(headers) > 64
        or len(headers) != len(set(headers))
        or any(not h or len(h) > MAX_FIELD for h in headers)
        or not STANDARD <= set(headers)
    ):
        return False
    if variant == "standard":
        return not set(headers) & DETAILED
    return DETAILED <= set(headers)


def _reader(data, variant):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeError:
        raise ReportError("Invalid report encoding") from None
    if "\x00" in text:
        raise ReportError("Invalid report encoding")
    # Select only an unambiguous, recognized header; never infer data types.
    candidates = []
    for delimiter in (",", "\t"):
        reader = csv.reader(
            io.StringIO(text, newline=""), delimiter=delimiter, strict=True
        )
        try:
            headers = next(reader, [])
            if _header(headers, variant):
                candidates.append((reader, headers))
        except csv.Error:
            continue
    if len(candidates) != 1:
        raise ReportError("Unsupported or ambiguous report columns")
    return candidates[0]


def _period(value, granularity, processing):
    start = _date(value)
    end = start
    if granularity == "WEEKLY":
        if start.weekday() != 0:
            raise ReportError("Weekly report date must start on Monday")
        try:
            end = start + timedelta(days=6)
        except OverflowError:
            raise ReportError("Invalid report period") from None
    elif granularity == "MONTHLY":
        if start.day != 1:
            raise ReportError("Monthly report date must start on the first day")
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    if end > processing:
        raise ReportError("Report period is after its processing date")
    return start.isoformat(), end.isoformat()


def _count(value, variant):
    if value == "":
        return None
    if not re.fullmatch(r"-?[0-9]{1,19}", value):
        raise ReportError("Invalid reported download count")
    result = int(value)
    minimum = -(2**63) if variant == "detailed" else 0
    if not minimum <= result < 2**63:
        raise ReportError("Invalid reported download count")
    # Detailed counts are provider-noised: do not clamp, denoise or backfill.
    return result


def parse_download_instance(
    segments: dict[str, bytes],
    *,
    app_id: str,
    instance_id: str,
    expected_segment_ids: list[str] | tuple[str, ...],
    processing_date: str,
    variant: str = "standard",
    granularity: str = "DAILY",
) -> DownloadInstance:
    """Validate every segment and return the complete instance or fail atomically.

    Default is the daily standard report. Campaign data requires explicit detailed
    selection. Multiple dates within an instance are expected, including old
    corrections. A future store must replace each represented period according
    to processingDate; it must not add daily/weekly/monthly or standard/detailed
    reports together. Header-only input does not identify a period to erase.
    """
    if not isinstance(app_id, str) or not re.fullmatch(r"[1-9][0-9]{4,19}", app_id):
        raise ReportError("Invalid bound App Store identifier")
    _identifier(instance_id)
    processing = _date(processing_date)
    if (
        variant not in ("standard", "detailed")
        or granularity not in ("DAILY", "WEEKLY", "MONTHLY")
        or (variant == "standard" and granularity != "DAILY")
    ):
        raise ReportError("Unsupported report variant or granularity")
    if not isinstance(expected_segment_ids, (list, tuple)) or not (
        1 <= len(expected_segment_ids) <= MAX_SEGMENTS
    ):
        raise ReportError("Invalid report segment manifest")
    for identifier in expected_segment_ids:
        _identifier(identifier)
    if (
        not isinstance(segments, dict)
        or len(set(expected_segment_ids)) != len(expected_segment_ids)
        or set(segments) != set(expected_segment_ids)
    ):
        raise ReportError("Report segments do not match the complete manifest")
    if any(
        not isinstance(data, bytes) or not data or len(data) > MAX_BYTES
        for data in segments.values()
    ):
        raise ReportError("Invalid report segment size or payload type")
    if sum(map(len, segments.values())) > MAX_INSTANCE_BYTES:
        raise ReportError("Report instance exceeds size limit")

    segment_ids = tuple(sorted(segments))
    fingerprint = hashlib.sha256()
    fingerprint.update(
        json.dumps(
            [app_id, instance_id, processing_date, variant, granularity],
            separators=(",", ":"),
        ).encode()
    )
    rows, seen = [], set()
    for segment_id in segment_ids:
        data = segments[segment_id]
        label = segment_id.encode()
        fingerprint.update(len(label).to_bytes(4, "big") + label)
        fingerprint.update(len(data).to_bytes(8, "big") + data)
        reader, headers = _reader(data, variant)
        try:
            for values in reader:
                if len(rows) >= MAX_ROWS:
                    raise ReportError("Too many report rows")
                if len(values) != len(headers):
                    raise ReportError("Row columns differ from report header")
                if any(len(value) > MAX_FIELD for value in values):
                    raise ReportError("Report field exceeds length limit")
                row = dict(zip(headers, values, strict=True))
                if row["App Apple Identifier"] != app_id:
                    raise ReportError("Report does not match the bound App Store app")
                start, end = _period(row["Date"], granularity, processing)
                kind = DOWNLOAD_TYPES.get(row["Download Type"].casefold())
                if kind is None:
                    raise ReportError("Unsupported download event type")
                dimensions = tuple(
                    row.get(name) or None
                    for name in (
                        "App Version",
                        "Device",
                        "Platform Version",
                        "Source Type",
                        "Page Type",
                        "Pre-Order",
                        "Territory",
                        "Source Info",
                        "Campaign",
                        "Page Title",
                    )
                )
                key = (start, kind, *(x.casefold() if x else None for x in dimensions))
                if key in seen:
                    raise ReportError("Duplicate report dimensions for the same period")
                seen.add(key)
                rows.append(
                    DownloadRow(
                        start, end, kind, *dimensions, _count(row["Counts"], variant)
                    )
                )
        except csv.Error:
            raise ReportError("Invalid report CSV") from None
    return DownloadInstance(
        app_id,
        instance_id,
        processing_date,
        variant,
        granularity,
        segment_ids,
        fingerprint.hexdigest(),
        tuple(sorted({r.period_start for r in rows})),
        "standard_aggregate" if variant == "standard" else "thresholded_and_noised",
        tuple(rows),
    )
