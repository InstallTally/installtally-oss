"""Whole campaign totals from the file App Store Connect exports.

Apple's reports leave small campaigns out. The Campaigns page (Analytics >
Acquisition > Campaigns) shows every campaign with at least five first-time
downloads, and its download button exports the same table. Each file holds one
total per campaign for the chosen dates, so files are never added together.
"""

from __future__ import annotations

import csv
import io
import re
import time
from datetime import date

from fpmeasure.service import ServiceError

MAX_BYTES, MAX_ROWS = 500_000, 5_000
COLUMNS = {"Impressions": "impressions", "Total Downloads": "downloads", "Proceeds": "proceeds_usd", "Sessions": "sessions"}
WRONG_FILE = "This is not the campaigns file from App Store Connect."
FILTERED = "This file has a filter. Remove all filters on the Campaigns page and download it again."
BROKEN = "The campaigns file has a value that cannot be read."


def _day(text):
    """App Store Connect writes 9/16/26 for 16 September 2026."""
    found = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2})", text.strip())
    try:
        return date(2000 + int(found[3]), int(found[1]), int(found[2]))
    except (TypeError, ValueError):
        raise ServiceError("The dates in this file cannot be read. Set App Store Connect to English (U.S.) and download it again.") from None


def _number(text, whole):
    """The page shows a dash where the file has 0.0: hidden or none, so it is unknown."""
    if not re.fullmatch(r"\d{1,12}(\.\d{1,6})?", text.strip()):
        raise ServiceError(BROKEN)
    value = float(text)
    if whole and value != int(value):
        raise ServiceError(BROKEN)
    return (int(value) if whole else value) or None


def parse_campaigns(text):
    """Read one exported file, or refuse it without repeating its contents."""
    if not isinstance(text, str) or len(text.encode("utf-8", "replace")) > MAX_BYTES:
        raise ServiceError("The campaigns file is too large.")
    try:
        rows = [row for row in csv.reader(io.StringIO(text.removeprefix("﻿"), newline=""), strict=True) if any(row)]
    except csv.Error:
        raise ServiceError(WRONG_FILE) from None
    at = next((n for n, row in enumerate(rows) if row[0] == "Campaign"), None)
    if at is None or "Total Downloads" not in rows[at] or len(set(rows[at])) != len(rows[at]):
        raise ServiceError(WRONG_FILE)
    about = {row[0]: row[1] for row in rows[:at] if len(row) == 2}
    if not {"Name", "Start Date", "End Date"} <= set(about):
        raise ServiceError(WRONG_FILE)
    if at != 3:  # any further line above the table narrows the numbers down
        raise ServiceError(FILTERED)
    start, end = _day(about["Start Date"]), _day(about["End Date"])
    if start > end:
        raise ServiceError(BROKEN)
    header, campaigns = rows[at], []
    if len(rows) - at - 1 > MAX_ROWS or any(len(row) != len(header) for row in rows[at + 1:]):
        raise ServiceError(BROKEN)
    for row in rows[at + 1:]:
        cells = dict(zip(header, row, strict=True))
        campaigns.append({"campaign": cells["Campaign"]} | {
            name: _number(cells[column], name != "proceeds_usd") if column in cells else None
            for column, name in COLUMNS.items()})
    if len({c["campaign"] for c in campaigns}) != len(campaigns):
        raise ServiceError(BROKEN)
    return {"app_name": about["Name"], "start_day": start.isoformat(), "end_day": end.isoformat(), "campaigns": campaigns}


class AppStoreCampaigns:
    def __init__(self, service, *, clock=time.time):
        self.service, self.clock = service, clock
        with service.db() as db:
            db.execute("""
            CREATE TABLE IF NOT EXISTS app_store_campaign_totals (
              product_id TEXT NOT NULL REFERENCES products(id), campaign TEXT NOT NULL,
              start_day TEXT NOT NULL, end_day TEXT NOT NULL, impressions INTEGER, downloads INTEGER,
              proceeds_usd REAL, sessions INTEGER, imported_at INTEGER NOT NULL,
              PRIMARY KEY(product_id,campaign,start_day,end_day))
            """)

    def save(self, workspace, product_id, text):
        """Keep the totals of this app's own campaign links."""
        found = parse_campaigns(text)
        start, end = found["start_day"], found["end_day"]
        with self.service.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self.service._product(db, workspace, product_id)
            tokens = {r[0] for r in db.execute("SELECT campaign_token FROM links WHERE product_id=?", (product_id,))}
            ours = [c for c in found["campaigns"] if c["campaign"] in tokens]
            if not ours:
                raise ServiceError("This file does not name any of this app's campaign links.")
            for c in ours:
                # A total only grows with its dates. The page can also filter to one
                # download day, and that count must not pass for the whole period.
                known = db.execute(
                    "SELECT MAX(downloads) FROM app_store_campaign_totals WHERE product_id=? AND campaign=? "
                    "AND start_day>=? AND end_day<=?", (product_id, c["campaign"], start, end),
                ).fetchone()[0]
                if known and (c["downloads"] or 0) < known * 0.9:  # Apple may correct a count slightly
                    raise ServiceError(
                        "This file shows fewer downloads than one you added before for the same dates. "
                        "Remove all filters on the Campaigns page and download it again.")
            db.executemany(
                "INSERT OR REPLACE INTO app_store_campaign_totals VALUES (?,?,?,?,?,?,?,?,?)",
                [(product_id, c["campaign"], start, end, c["impressions"], c["downloads"], c["proceeds_usd"],
                  c["sessions"], int(self.clock())) for c in ours])
            self.service._audit(db, workspace, product_id, "import_app_store_campaigns")
        return {"start_day": start, "end_day": end, "matched": len(ours),
                "without_downloads": sum(c["downloads"] is None for c in ours),
                "not_matched": len(found["campaigns"]) - len(ours)}
