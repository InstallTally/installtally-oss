"""Average exchange rates to PLN published by Narodowy Bank Polski."""

import json
import re
import urllib.request
from datetime import date

URL = "https://api.nbp.pl/api/exchangerates/rates/a/usd/{since}/{until}/?format=json"
TABLES = "https://api.nbp.pl/api/exchangerates/tables/{table}/{since}/{until}/?format=json"


def fetch_usd_pln(since: date, until: date, *, opener=urllib.request.urlopen):
    """Rates for working days in the range (at most 93 days, an NBP limit)."""
    if since > until or (until - since).days > 93:
        raise ValueError("Invalid exchange rate range")
    with opener(URL.format(since=since.isoformat(), until=until.isoformat()), timeout=15) as response:
        payload = json.loads(response.read(256 * 1024))
    rows = []
    for item in payload["rates"]:
        day, rate = date.fromisoformat(item["effectiveDate"]).isoformat(), float(item["mid"])
        if not 0.5 < rate < 50:
            raise ValueError("Implausible exchange rate")
        rows.append({"day": day, "base": "USD", "quote": "PLN", "rate": rate})
    return rows


def fetch_pln_rates(since: date, until: date, *, opener=urllib.request.urlopen):
    """Every published currency: the common ones on working days (table A), the others once a week (table B)."""
    if since > until or (until - since).days > 93:
        raise ValueError("Invalid exchange rate range")
    rows = []
    for table in "ab":
        url = TABLES.format(table=table, since=since.isoformat(), until=until.isoformat())
        with opener(url, timeout=15) as response:
            days = json.loads(response.read(4 * 1024 * 1024))
        for item in days:
            day = date.fromisoformat(item["effectiveDate"]).isoformat()
            for entry in item["rates"]:
                code, rate = entry["code"], float(entry["mid"])
                if not re.fullmatch(r"[A-Z]{3}", code) or not 0 < rate < 100:
                    raise ValueError("Implausible exchange rate")
                rows.append({"day": day, "base": code, "quote": "PLN", "rate": rate})
    return rows
