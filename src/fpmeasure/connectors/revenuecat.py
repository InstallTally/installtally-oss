"""RevenueCat charts → daily first-party outcomes per attribution segment.

The chart JSON is the same from the REST API (`GET /v2/projects/{id}/charts/
{chart}`) and from the RevenueCat MCP, so one parser serves both. Use
`customers_new` (new customers only) or `conversion_to_paying` (new customers
plus paying customers within the conversion window), segmented by the
attribution dimension that identifies the channel or ad.
"""

import contextlib
import http.client
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from fpmeasure.model import OutcomeRow

NEW_CUSTOMERS = "New Customers"
PAYING_PREFIX = "Paying Customers"


def parse_chart(chart: dict, *, channel: str) -> list[OutcomeRow]:
    segments = [s["display_name"] for s in chart.get("segments", [])]
    totals = {i for i, s in enumerate(chart.get("segments", [])) if s.get("is_total")}
    measures = [m["display_name"] for m in chart.get("measures", [])]
    new_index = measures.index(NEW_CUSTOMERS) if NEW_CUSTOMERS in measures else 0
    paying_index = next(
        (i for i, m in enumerate(measures) if m.startswith(PAYING_PREFIX)), None
    )

    cells: dict[tuple[date, int], dict] = defaultdict(
        lambda: {"new": 0, "paying": 0, "incomplete": False}
    )
    for value in chart.get("values", []):
        segment = value.get("segment", 0)
        if segment in totals:
            continue
        day = datetime.fromtimestamp(value["cohort"], UTC).date()
        cell = cells[(day, segment)]
        if value.get("measure", 0) == new_index:
            cell["new"] = int(value["value"])
        elif paying_index is not None and value["measure"] == paying_index:
            cell["paying"] = int(value["value"])
            cell["incomplete"] = cell["incomplete"] or bool(value.get("incomplete"))

    return [
        OutcomeRow(
            day=day,
            channel=channel,
            segment=segments[segment] if segment < len(segments) else str(segment),
            new_customers=cell["new"],
            paying_customers=cell["paying"],
            incomplete=cell["incomplete"],
        )
        for (day, segment), cell in sorted(cells.items())
    ]


def load_chart_file(path: str | Path, *, channel: str) -> list[OutcomeRow]:
    return parse_chart(json.loads(Path(path).read_text()), channel=channel)


def fetch_chart(
    *,
    api_key: str,
    project_id: str,
    chart: str,
    start: date,
    end: date,
    segment: str,
    filters: list[dict],
    channel: str,
) -> list[OutcomeRow]:
    """Fetch a chart with a RevenueCat v2 secret key (charts read permission)."""
    query = urllib.parse.urlencode(
        {
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "resolution": "0",
            "segment": segment,
            "filters": json.dumps(filters),
        }
    )
    request = urllib.request.Request(
        f"https://api.revenuecat.com/v2/projects/{project_id}/charts/{chart}?{query}",
        headers={"Authorization": f"Bearer {api_key}"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return parse_chart(json.load(response), channel=channel)


API = "https://api.revenuecat.com/v2/projects/"
PROJECT_ID = re.compile(r"proj_?[0-9A-Za-z]{4,40}")
# A month per request keeps an answer small; RevenueCat allows 25 chart requests a minute.
CHUNK_DAYS = 31
PAUSE_SECONDS = 2.5


class RevenueCatError(ValueError):
    """Safe failure: a code, never the key or a response body."""

    def __init__(self, code="invalid"):
        super().__init__("RevenueCat request failed: " + code)
        self.code = code


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would forward the Authorization header to the redirect target."""

    def redirect_request(self, *args, **kwargs):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _open(request, timeout):
    return _OPENER.open(request, timeout=timeout)


def _error_code(status, body=None):
    if status == 400 and isinstance(body, dict) and body.get("param") == "currency":
        return "currency"
    if status in (401, 403):
        return "auth"
    if status == 404:
        return "not_found"
    if status == 429:
        return "rate_limited"
    return "transport" if status >= 500 else "invalid"


def fetch_proceeds(project_id, api_key, since, until, currency, *, opener=_open, pause=time.sleep, store="play_store"):
    """Single-store proceeds per day and attribution campaign, after store fees and taxes.

    The key needs only the charts read permission. Segments that are a total or
    RevenueCat's "Other" are left out; the caller keeps the campaigns it knows.
    A month in which "Other" holds money is listed in ``partial`` with the
    campaigns RevenueCat did name, because any other campaign may be inside it.
    """
    if store not in ("play_store", "app_store") or not PROJECT_ID.fullmatch(project_id) or not re.fullmatch("[A-Z]{3}", currency):
        raise RevenueCatError("invalid")
    found = {"currency": None, "rows": [], "partial": []}
    first = since
    while first <= until:
        last = min(until, first + timedelta(days=CHUNK_DAYS - 1))
        if first != since:
            pause(PAUSE_SECONDS)
        part = _read(project_id, api_key, first, last, currency, opener, store)
        if found["currency"] not in (None, part["currency"]):
            raise RevenueCatError("invalid")
        found["currency"] = part["currency"]
        found["rows"] += part["rows"]
        if part["other"]:
            found["partial"].append({"since": first.isoformat(), "until": last.isoformat(), "campaigns": part["campaigns"]})
        first = last + timedelta(days=1)
    found["currency"] = found["currency"] or currency
    return found


def _read(project_id, api_key, since, until, currency, opener, store):
    query = urllib.parse.urlencode({
        "start_date": since.isoformat(), "end_date": until.isoformat(), "resolution": "0",
        "segment": "attribution_campaign", "limit_num_segments": "1000", "currency": currency,
        "filters": json.dumps([{"name": "store", "values": [store]}]),
        "selectors": json.dumps({"revenue_type": "proceeds"}),
    })
    request = urllib.request.Request(f"{API}{project_id}/charts/revenue?{query}",
                                     headers={"Authorization": "Bearer " + api_key})
    try:
        with opener(request, timeout=60) as response:
            data = json.loads(response.read(16 * 1024 * 1024))
    except urllib.error.HTTPError as error:
        body = None
        with contextlib.suppress(Exception):  # only the name of a refused parameter is read, never kept
            body = json.loads(error.read(64 * 1024))
        raise RevenueCatError(_error_code(error.code, body)) from None
    except (OSError, TimeoutError, http.client.HTTPException):
        raise RevenueCatError("transport") from None
    except ValueError:
        raise RevenueCatError("invalid") from None
    try:
        return _proceeds(data)
    except (LookupError, TypeError, ValueError, AttributeError, OverflowError, OSError):
        raise RevenueCatError("invalid") from None


def _proceeds(data):
    currency = data["yaxis_currency"]
    if not isinstance(currency, str) or not re.fullmatch("[A-Z]{3}", currency):
        raise ValueError("currency")
    ignored = data.get("unsupported_params")
    if ignored and (ignored.get("filters") or ignored.get("segment")):
        raise ValueError("RevenueCat ignored a filter")  # it could be the Google Play one
    measure = [m["display_name"] for m in data["measures"]].index("Proceeds")
    segments = data["segments"]
    found, other = defaultdict(float), False
    named = {s["display_name"] for s in segments if not s.get("is_total") and not s.get("is_other")}
    if not all(isinstance(name, str) for name in named):
        raise ValueError("segment")
    for value in data["values"]:
        if value["measure"] != measure:
            continue
        index = value["segment"]
        if type(index) is not int or not 0 <= index < len(segments):
            raise ValueError("segment")
        segment = segments[index]
        amount = value["value"]
        if amount is None or segment.get("is_total"):
            continue  # no value for that day, or the sum of all
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount):
            raise ValueError("amount")
        if segment.get("is_other"):
            other = other or bool(amount)
            continue
        name = segment["display_name"]
        day = datetime.fromtimestamp(value["cohort"], UTC).date().isoformat()
        found[(name, day)] += amount
    return {"currency": currency, "other": other, "campaigns": sorted(named), "rows": [
        {"campaign": name, "day": day, "proceeds": round(amount, 2)} for (name, day), amount in sorted(found.items())]}
