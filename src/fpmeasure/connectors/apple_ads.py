"""Apple Ads spend from the local Apple Ads autopilot store (`aaa.sqlite`).

The autopilot ingests the Apple Ads Campaign Management API read-only into
`daily_metrics`, in the account time zone. This reads campaign-level DAILY
rows; `tap_new_downloads` is Apple's own tap-through install count.
"""

import sqlite3
from datetime import date
from pathlib import Path

from fpmeasure.model import SpendRow


def load_campaign_days(
    db_path: str | Path,
    *,
    since: date,
    until: date,
    label_prefix: str | None = None,
    include_redownloads: bool = False,
) -> list[SpendRow]:
    """`include_redownloads` counts tap-through redownloads as installs too,
    matching a first-party "new customer", who may be a reinstall."""
    installs = (
        "tap_new_downloads + tap_redownloads" if include_redownloads else "tap_new_downloads"
    )
    query = (
        f"select date, label, spend, impressions, taps, {installs}"
        " from daily_metrics where level = 'campaign' and granularity = 'DAILY'"
        " and date between ? and ?"
    )
    params: list = [since.isoformat(), until.isoformat()]
    if label_prefix:
        query += " and label like ?"
        params.append(f"{label_prefix}%")
    query += " order by date, label"

    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as con:
        rows = con.execute(query, params).fetchall()

    return [
        SpendRow(
            day=date.fromisoformat(day),
            channel="apple_ads",
            campaign=label,
            ad=None,
            spend=float(spend),
            impressions=int(impressions),
            clicks=int(taps),
            platform_installs=int(installs),
        )
        for day, label, spend, impressions, taps, installs in rows
        if spend or impressions or taps or installs
    ]
