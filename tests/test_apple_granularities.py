"""Daily, weekly and monthly App Store reports describe the same downloads.

Apple withholds small rows, so a campaign hidden in daily rows can appear in the
weekly or monthly report. Per link, each day is counted once, from the longest
reported period that fits the date range. Product totals stay on daily reports.
"""

import json

import pytest

from fpmeasure.app_store_reports import AppStoreReports
from fpmeasure.service import Service
from fpmeasure.store_reports import StoreReports
from test_store_results import WS, product


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path / "service.sqlite", "https://links.example.com")
    StoreReports(service)
    AppStoreReports(service)
    return service


def period(service, pid, source, granularity, start, end, rows, variant="detailed"):
    with service.db() as db:
        db.execute(
            "INSERT OR IGNORE INTO app_store_sources VALUES (?,?,?,?,?,?,?,?,?,?)",
            (pid, source, "123456789", "req", "rep", variant, granularity, 1, 1, 1),
        )
        instance = f"inst-{source}-{start}"
        db.execute(
            "INSERT INTO app_store_instances VALUES (?,?,?,?,?,?,?,?,?)",
            (pid, source, instance, end, "sha", "[]", "[]", 1, 1),
        )
        db.execute(
            "INSERT INTO app_store_periods VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, source, start, end, end, instance, 1, "sha", 1, 1, len(rows)),
        )
        for position, (kind, campaign, count) in enumerate(rows):
            db.execute(
                "INSERT INTO app_store_rows VALUES (?,?,?,?,?,?)",
                (pid, source, start, position,
                 json.dumps({"download_type": kind, "campaign": campaign, "territory": "PL",
                             "source_type": "App referrer"}), count),
            )


def link_result(service, pid, link, **dates):
    report = service.report(WS, pid, **dates)
    return next(r for r in report["link_results"] if r["link_id"] == link["id"]), report


def test_a_campaign_hidden_in_daily_rows_is_read_from_the_monthly_report(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token = link["campaign_token"]
    for day in range(1, 31):
        period(service, pid, "daily", "DAILY", f"2026-11-{day:02d}", f"2026-11-{day:02d}",
               [("first_time_download", None, 20)])
    period(service, pid, "monthly", "MONTHLY", "2026-11-01", "2026-11-30",
           [("first_time_download", token, 71), ("redownload", token, 5), ("first_time_download", None, 600)])
    result, _ = link_result(service, pid, link)
    apple = result["app_store"]
    assert apple["status"] == "reported"
    assert apple["downloads"] == {"first_time_download": 71, "redownload": 5}
    assert apple["granularities"] == ["MONTHLY"]
    assert apple["lower_bound"] is True  # longer periods only recover part of what Apple withholds
    assert apple["report_through"] == "2026-11-30"


def test_each_day_is_counted_once_from_the_longest_period_that_fits(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token = link["campaign_token"]
    # November by month, the first December week by week, the remaining days by day.
    period(service, pid, "monthly", "MONTHLY", "2026-11-01", "2026-11-30", [("first_time_download", token, 40)])
    period(service, pid, "weekly", "WEEKLY", "2026-11-23", "2026-11-29", [("first_time_download", token, 12)])
    period(service, pid, "weekly", "WEEKLY", "2026-11-30", "2026-12-06", [("first_time_download", token, 9)])
    period(service, pid, "weekly", "WEEKLY", "2026-12-07", "2026-12-13", [("first_time_download", token, 15)])
    for day, count in (("2026-11-29", 3), ("2026-12-01", 2), ("2026-12-08", 6), ("2026-12-14", 7)):
        period(service, pid, "daily", "DAILY", day, day, [("first_time_download", token, count)])
    result, _ = link_result(service, pid, link)
    apple = result["app_store"]
    # 40 (November) + 15 (week of 7 Dec) + 2 (1 Dec, its week overlaps November) + 7 (14 Dec).
    assert apple["downloads"] == {"first_time_download": 64}
    assert apple["granularities"] == ["MONTHLY", "WEEKLY", "DAILY"]
    assert (apple["first_period"], apple["report_through"]) == ("2026-11-01", "2026-12-14")


def test_a_period_that_does_not_fit_the_date_range_is_not_used(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token = link["campaign_token"]
    period(service, pid, "monthly", "MONTHLY", "2026-11-01", "2026-11-30", [("first_time_download", token, 40)])
    period(service, pid, "weekly", "WEEKLY", "2026-11-09", "2026-11-15", [("first_time_download", token, 11)])
    period(service, pid, "daily", "DAILY", "2026-11-16", "2026-11-16", [("first_time_download", token, 6)])
    result, _ = link_result(service, pid, link, since="2026-11-09", until="2026-11-16")
    assert result["app_store"]["downloads"] == {"first_time_download": 17}
    result, _ = link_result(service, pid, link, since="2026-11-10", until="2026-11-16")
    assert result["app_store"]["downloads"] == {"first_time_download": 6}
    assert result["app_store"]["lower_bound"] is True  # a day leaves out every group below five, like longer periods


def test_product_totals_and_daily_bars_ignore_weekly_and_monthly_reports(service):
    pid = product(service)
    period(service, pid, "daily", "DAILY", "2026-11-29", "2026-11-29", [("first_time_download", None, 20)])
    period(service, pid, "daily", "DAILY", "2026-11-30", "2026-11-30", [("first_time_download", None, 22)])
    period(service, pid, "monthly", "MONTHLY", "2026-12-01", "2026-12-31", [("first_time_download", None, 900)])
    period(service, pid, "weekly", "WEEKLY", "2026-11-23", "2026-11-29", [("first_time_download", None, 150)])
    store = service.report(WS, pid)["store_results"]["app_store"]
    assert store["source_id"] == "daily"
    assert store["totals"]["first_time_download"] == 42
    assert [d["day"] for d in store["days"]] == ["2026-11-29", "2026-11-30"]


def test_cost_per_install_uses_the_recovered_count_as_a_lower_bound(service):
    pid = product(service)
    link = service.create_link(WS, pid, "ios", "meta", "PL", "h1")
    token = link["campaign_token"]
    period(service, pid, "weekly", "WEEKLY", "2026-12-07", "2026-12-13", [("first_time_download", token, 10)])
    period(service, pid, "daily", "DAILY", "2026-12-13", "2026-12-13", [("first_time_download", None, 20)])
    service.import_spend(WS, pid, [
        {"day": d, "channel": "meta", "campaign": token, "ad": "", "country": "PL", "currency": "PLN",
         "spend": s, "clicks": 1, "platform": "ios"}
        for d, s in (("2026-12-12", 16.0), ("2026-12-13", 28.0), ("2026-12-14", 23.0))
    ], "meta")
    ios = link_result(service, pid, link)[0]["economics"]["ios"]
    assert ios["installs"] == 10 and ios["installs_lower_bound"] is True
    assert ios["cpi_through"] == "2026-12-13" and ios["cpi_spend"] == 44.0
    assert ios["cpi"] == pytest.approx(4.4) and ios["cpi_status"] == "at_most"
